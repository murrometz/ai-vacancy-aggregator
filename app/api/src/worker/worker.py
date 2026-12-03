# src/worker/worker.py
# Воркер: Telegram-каналы → вакансии → скоринг. Цикл раз в POLL_INTERVAL.
#
# Наблюдаемость (этапы 1–2 ТЗ):
#  - setup_telemetry() — OTel TracerProvider + OTLP-экспортёр в Tempo +
#    инструментация httpx/SQLAlchemy (п. 4.3) — до первого исходящего запроса;
#  - sentry_sdk.init в main(): DSN и traces_sample_rate=0.2 через env,
#    asyncio-интеграция для корректных стектрейсов в async-коде (п. 4.2);
#  - start_cycle() — теперь контекстный менеджер: открывает span
#    "scoring_cycle" на весь проход; httpx-вызовы GigaChat внутри становятся
#    его дочерними спанами (вложенность для приёмки этапа 2);
#  - structlog JSON: configure_logging(settings.log_level) — весь процесс;
#  - событие scoring_cycle_started в начале прохода (source="telegram");
#  - cycle_summary в finally — ровно один раз за цикл, при любом исходе;
#  - метрик-сервер (GET /metrics) поднимается в main() на settings.metrics_port;
#  - все логи — структурные события structlog (snake_case, первое поле — суть).
import asyncio
import os
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from telethon import TelegramClient
from telethon.errors import FloodWaitError
from telethon.sessions import StringSession

from src.config import settings
from src.db import get_db_session
from src.models import Match, Resume, SearchQuery, Vacancy
from src.observability import metrics
from src.observability.events import log_event
from src.observability.logging import configure_logging, get_logger
from src.observability.telemetry import setup_telemetry, shutdown_telemetry
from src.observability.trace import start_cycle
from src.services.channel_ranker import MAX_CHANNELS_PER_RUN, SKIP_THRESHOLD, rank_channels
from src.services.hh_service import content_hash
from src.services.llm_service import llm_client, build_profile_text
from src.services.scoring_quota import SCORE_DAILY_LIMIT, quota_left
from src.services.vacancy_scoring import (
    SCORE_OK,
    SCORE_QUOTA,
    score_matches_batch,
)

configure_logging(settings.log_level)
log = get_logger(__name__)

POLL_INTERVAL = 120
RANK_TTL = 6 * 3600      # обновляем ранжирование каналов раз в 6 часов, не чаще
RESUME_CHARS = 8000      # резюме обрезается один раз на цикл, до всяких LLM:
                         # 37k-символьное резюме выталкивало промпт за контекст
                         # GigaChat-2 (~8k токенов) — модель отвечала пустым
                         # content при HTTP 200, и каскад фолбэков горел впустую
FETCH_LIMIT = 100        # столько последних сообщений забираем из канала
SCORE_BATCH_LIMIT = 20   # максимум сообщений, скоримых за один цикл (страховка от всплеска расходов)
CHANNEL_DELAY = 1.5      # пауза между запросами get_messages к разным каналам
FLOOD_WAIT_CAP = 300     # если Telegram просит ждать дольше — ждём не более 5 минут

# --- Сбор HH (пока отключён) ---
# HH_INTERVAL = 15 * 60            # дёргать HH API не чаще, чем раз в 15 минут
# _hh_last_run: dict[uuid.UUID, float] = {}  # search_query.id -> время последнего сбора

_rank_cache: dict[uuid.UUID, tuple[float, list[str]]] = {}


def sessions_path() -> str:
    os.makedirs(settings.telegram_sessions_dir, exist_ok=True)
    return os.path.join(settings.telegram_sessions_dir, settings.telegram_session_name)


async def build_resume_text(sq: SearchQuery, resume: Resume | None) -> str:
    """Текст резюме для LLM-промптов. Обрезаем один раз здесь, до батчей и
    фолбэков в llm_service: до этого 37k-символьное резюме на каждую вакансию
    жгло 3 холостых вызова, прежде чем доходило до усечённого. Скор по
    усечённому тексту подтверждён логами (llm_truncated_start -> успех)."""
    if not resume:
        return "резюме не задано"
    if len(resume.content) > RESUME_CHARS:
        log.info("resume_truncated", search_id=str(sq.id),
                 original_len=len(resume.content), truncated_to=RESUME_CHARS)
        return resume.content[:RESUME_CHARS]
    return resume.content


def _needs_ranking(sq: SearchQuery) -> bool:
    """Ранжирование нужно, если каналы ещё не пиннили (первый запуск,
    сброс через refresh-channels) или пиннили дольше RANK_TTL назад."""
    if sq.channels_ranked_at is None:
        return True
    return (datetime.now(timezone.utc) - sq.channels_ranked_at).total_seconds() >= RANK_TTL


async def select_channels(db: AsyncSession, sq: SearchQuery, resume_text: str) -> list[str]:
    """Ручные каналы + пиннутые каналы из базы. LLM зовётся на первом запуске поиска
    и далее не чаще RANK_TTL. «Пиннуто» определяется по channels_ranked_at, а не по
    непустому ranked_channels: пустой результат — тоже валидное ранжирование
    (LLM не нашла каналов под этот запрос), перезапускать его каждые 2 минуты нельзя."""
    manual = [c.strip() for c in (sq.telegram_channels or "").split(",") if c.strip()]
    # страховка: валидация на фронте и в SearchIn ограничивает 10 каналами,
    # но если что-то просочилось мимо (правка в БД руками) — режем здесь
    if len(manual) > MAX_CHANNELS_PER_RUN:
        log.warning("manual_channels_truncated", search_id=str(sq.id),
                    count=len(manual), max=MAX_CHANNELS_PER_RUN)
        manual = manual[:MAX_CHANNELS_PER_RUN]

    if not _needs_ranking(sq):
        ranked = [c.strip() for c in (sq.ranked_channels or "").split(",") if c.strip()]
    else:
        # первый запуск (или RANK_TTL истёк): отбираем каналы и пинним их в базу
        profile = await build_profile_text(sq, resume_text)
        ranked_pairs = await rank_channels(llm_client, profile)
        ranked = [
            c.username if c.username.startswith("@") else f"@{c.username}"
            for c, priority in ranked_pairs
            if priority <= SKIP_THRESHOLD
        ][:MAX_CHANNELS_PER_RUN]
        sq.ranked_channels = ", ".join(ranked)
        sq.channels_ranked_at = datetime.now(timezone.utc)
        await db.commit()  # зафиксировать до любых чтений каналов
        log.info("channels_pinned", search_id=str(sq.id), channels=ranked)

    seen: set[str] = set()
    ordered: list[str] = []
    for ch in [*manual, *ranked]:
        if ch not in seen:
            seen.add(ch)
            ordered.append(ch)
    return ordered


async def insert_vacancy(db: AsyncSession, text: str, channel: str, msg) -> uuid.UUID | None:
    """Глобальная вставка вакансии. Возвращает id вакансии независимо от того,
    вставилась строка сейчас или уже существует (чужой запрос успел раньше)."""
    source_id = f"{channel}:{msg.id}"

    # отправитель: username автора поста (HR/рекрутер), если это не сам канал
    sender_username = None
    sender = getattr(msg, "sender", None)
    if sender is not None:
        sender_username = getattr(sender, "username", None)

    stmt = (
        pg_insert(Vacancy)
        .values(
            title=(text.split("\n")[0] or "без заголовка")[:200],
            vacancy_url=f"https://t.me/{channel.lstrip('@')}/{msg.id}",
            source="telegram",
            source_id=source_id,
            raw_text=text,
            # стабильный хеш: без ответа LLM, иначе хеш «плавает» между прогонами
            content_hash=content_hash(text.split("\n")[0], None, source_id),
            # контакт того, кто отправил сообщение, а не того, что вытащил regex из текста
            sender_contact=f"@{sender_username}" if sender_username else None,
            date_posted=msg.date,
        )
        .returning(Vacancy.id)
        .on_conflict_do_nothing()  # покрывает оба уникальных ограничения
    )
    result = await db.execute(stmt)
    if result.rowcount:  # только что вставили — id из RETURNING
        return result.scalar_one()
    # вакансия уже есть (вставил другой запрос) — достаём id по source_id
    return await db.scalar(
        select(Vacancy.id).where(Vacancy.source == "telegram", Vacancy.source_id == source_id)
    )


async def attach_match(db: AsyncSession, vacancy_id: uuid.UUID, sq: SearchQuery) -> bool:
    """Создаёт Match «запрос × вакансия», если пары ещё нет. Вакансия может быть
    старой — Match нужен всегда, иначе запрос никогда не увидит эту вакансию."""
    stmt = (
        pg_insert(Match)
        .values(
            vacancy_id=vacancy_id,
            search_query_id=sq.id,
            match_category="pending",  # скор ещё не посчитан
        )
        .on_conflict_do_nothing(
            index_elements=["search_query_id", "vacancy_id"],
            index_where=Match.search_query_id.is_not(None),  # частичный индекс
        )
    )
    result = await db.execute(stmt)
    return bool(result.rowcount)


async def process_channels_once() -> None:
    """Обёртка для span цикла: span "scoring_cycle" живёт на весь проход
    (включая finally с cycle_summary), все httpx- и БД-вызовы внутри —
    его дочерние спаны. Тело вынесено в _process_channels_once."""
    with start_cycle("scoring_cycle"):
        await _process_channels_once()


async def _process_channels_once() -> None:
    metrics.cycle_reset()
    metrics.record_cycle()
    db = await get_db_session()
    try:
        queries = (
            (await db.execute(select(SearchQuery).where(SearchQuery.is_active.is_(True))))
            .scalars()
            .all()
        )
        if not queries:
            return
        metrics.cycle_set_queries(len(queries))
        await log_event("scoring_cycle_started",
                        queries_count=len(queries), source="telegram")

        session_str = settings.telegram_string_session
        client = TelegramClient(
            StringSession(session_str) if session_str else sessions_path(),
            settings.telegram_api_id, settings.telegram_api_hash,
        )
        await client.connect()
        if not await client.is_user_authorized():
            log.error("tg_session_not_authorized", hint="run make tg-login")
            await client.disconnect()
            return

        # резюме считаем один раз на запрос, не на каждый канал.
        # Блок стоит ДО построения channel_queries: пиннинг каналов на первом
        # запуске поиска идёт в LLM-ранжирование с резюме, а не с пустой строкой
        resume_texts: dict[uuid.UUID, str] = {}
        filter_texts: dict[uuid.UUID, str] = {}
        for sq in queries:
            resume = await db.scalar(select(Resume).where(Resume.id == sq.resume_id)) if sq.resume_id else None
            resume_texts[sq.id] = await build_resume_text(sq, resume)
            filter_texts[sq.id] = (
                f"пожелания кандидата — формат: {sq.work_format or 'любой'}; "
                f"желаемая зарплата: {sq.salary_min or 'не указана'}"
            )

        # каналы, уже прочитанные в ЭТОМ проходе. Ключ — просто канал, без user_id:
        # вакансии теперь глобальные, дедуп на уровне БД, читать канал достаточно
        # один раз на проход. Матчи на каждый запрос вешаются отдельно.
        fetched_this_cycle: set[str] = set()
        # канал -> список запросов, которые на него смотрят
        channel_queries: dict[str, list[SearchQuery]] = {}
        for sq in queries:
            for channel in await select_channels(db, sq, resume_texts[sq.id]):
                channel_queries.setdefault(channel, []).append(sq)

        for channel, sqs in channel_queries.items():
            if channel in fetched_this_cycle:
                continue
            fetched_this_cycle.add(channel)

            try:
                msgs = await client.get_messages(channel, limit=FETCH_LIMIT)
            except FloodWaitError as e:
                # Telegram просит подождать — уважаем время, но не встаём намертво
                wait = min(e.seconds, FLOOD_WAIT_CAP)
                log.warning("tg_flood_wait", channel=channel,
                            wait_seconds=e.seconds, capped_seconds=wait)
                await asyncio.sleep(wait)
                continue
            except Exception as exc:
                log.warning("tg_channel_read_failed", channel=channel,
                            error=repr(exc))
                continue

            # --- Этап 1: сохраняем ВСЕ текстовые сообщения без скоринга (дёшево) ---
            new_count = 0   # новых вакансий
            match_count = 0  # созданных пар «запрос × вакансия»
            for msg in msgs:
                if not msg.text:
                    continue
                vacancy_id = await insert_vacancy(db, msg.text[:4000], channel, msg)
                if vacancy_id is None:
                    continue
                new_count += 1  # грубо: включает и уже существующие; логируем отдельно ниже
                for sq in sqs:
                    created = await attach_match(db, vacancy_id, sq)
                    if created:
                        match_count += 1
            await db.commit()  # фиксируем сырые сообщения ДО любых затрат на LLM
            if match_count:
                metrics.record_match("created", match_count)
            log.info("channel_processed", channel=channel,
                     messages=new_count, new_matches=match_count)

            await asyncio.sleep(CHANNEL_DELAY)  # пауза между каналами

        # --- Этап 2: скорим ВСЁ недоскоренное, по запросам (скоры живут в Match) ---
        # Берём все Match со skills_match IS NULL: если воркер упал между вставкой
        # и скорингом, на следующем цикле Match уже существует и попадёт в выборку.
        # SCORE_BATCH_LIMIT ограничивает цикл, но не сутки — квота режет до 200.
        for sq in queries:
            # квота теперь per-user и персистентная в БД: у каждого запроса своя,
            # поэтому исчерпание квоты одного пользователя не блокирует других
            left = await quota_left(db, sq.user_id)
            if left <= 0:
                log.info("quota_precheck_empty", search_id=str(sq.id),
                         user_id=str(sq.user_id), limit=SCORE_DAILY_LIMIT)
                continue

            to_score = (
                (await db.execute(
                    select(Match, Vacancy)
                    .join(Vacancy, Vacancy.id == Match.vacancy_id)
                    .where(
                        Match.search_query_id == sq.id,
                        Match.average_match.is_(None),
                        )
                    .order_by(Match.id)
                    .limit(min(SCORE_BATCH_LIMIT, left))
                ))
                .all()
            )
            resume_text = resume_texts[sq.id]
            prompt_query = f"{sq.query_text}. {filter_texts[sq.id]}"

            statuses = await score_matches_batch(
                db, sq.user_id, to_score, resume_text, prompt_query,
                prefer_existing=False,  # у telegram-вакансий паспортных данных нет
            )
            # пустой результат при НЕПУСТОМ to_score = квота исчерпана на предпроверке.
            # Пустой to_score — не ошибка: скорить нечего, идём к следующему запросу.
            if to_score and (not statuses or SCORE_QUOTA in statuses.values()):
                break  # квота кончилась — дальше в этом цикле нечего делать

        # --- итог по квоте за цикл: увидеть момент, когда 200 перестанет хватать ---
        for sq in queries:
            left = await quota_left(db, sq.user_id)
            log.info("quota_report", search_id=str(sq.id), user_id=str(sq.user_id),
                     spent=SCORE_DAILY_LIMIT - left, limit=SCORE_DAILY_LIMIT)

        await client.disconnect()
    finally:
        # сводка за цикл — ровно один раз, при любом исходе (исключение,
        # ранний return, исчерпание квоты). Замена «регэкспа из логов».
        log.info("cycle_summary", **metrics.cycle_summary(queries_count=metrics.CYCLE.queries))
        metrics.cycle_reset()
        await db.close()


def init_sentry() -> None:
    """Sentry для воркера (п. 4.2): DSN через env, sample rate 0.2,
    asyncio-интеграция. Без DSN — no-op: локальный запуск без облака
    не должен падать."""
    if not settings.sentry_dsn:
        log.info("sentry_disabled", hint="SENTRY_DSN не задан")
        return
    import sentry_sdk
    from sentry_sdk.integrations.asyncio import AsyncioIntegration
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        integrations=[AsyncioIntegration()],
        release=f"job-scoring@{settings.app_version}",
    )
    log.info("sentry_initialized", traces_sample_rate=settings.sentry_traces_sample_rate)


async def main() -> None:
    if not settings.telegram_api_id or not settings.telegram_api_hash:
        log.error("worker_config_missing", missing="TELEGRAM_API_ID / TELEGRAM_API_HASH")
        return
    init_sentry()
    # OTel: до первого исходящего запроса (httpx-инструментация патчит класс,
    # вызов после создания клиентов её бы не поймал)
    setup_telemetry()
    # HTTP /metrics для воркера: отдельный поток, не трогает asyncio-цикл
    from src.observability.metrics_server import start_metrics_server
    start_metrics_server(settings.metrics_port)
    try:
        while True:
            log.info("worker_cycle_start")
            try:
                await process_channels_once()
            except Exception:
                log.error("worker_cycle_failed", exc_info=True)
            await asyncio.sleep(POLL_INTERVAL)
    finally:
        # слить остаток буфера BatchSpanProcessor в Tempo на выходе
        shutdown_telemetry()


if __name__ == "__main__":
    asyncio.run(main())

# src/services/vacancy_scoring.py
# Единый конвейер скоринга пары «запрос × вакансия» — общий для worker.py
# (telegram) и collect.py (hh). С версии батч-скоринга здесь два входа:
# score_matches_batch (основной путь, пачки по 10 одним вызовом LLM) и
# score_match (одиночный, остался для совместимости и внутренних фолбэков).
#
# Каскад деградации на одну пачку:
#   1) батч — один вызов LLM на BATCH_SIZE вакансий, одна единица квоты;
#   2) вакансии без ответа из пачки — одиночные вызовы с ретраями.
# Отдельного «усечённого» уровня больше нет: резюме и вакансии усекаются
# ДО первого вызова (RESUME_CHARS / VACANCY_CHARS в llm_service), поэтому
# падать по длине стало нечему.
# Квота списывается только за фактически сделанные вызовы LLM и только при
# успешной записи результата.
#
# Наблюдаемость (этап 1 ТЗ):
#  - метрики: llm_calls_total / llm_call_seconds / batch_fallback_vacancies_total /
#    scores_total / quota_spent_total (+ счётчики текущего цикла для cycle_summary);
#  - события event_log: llm_batch_called, llm_batch_failed, llm_single_called,
#    quota_precheck_empty, quota_spent, score_status;
#  - все логи — структурные события structlog (snake_case, первое поле — суть),
#    полный текст вакансий/резюме не логируется — только id и длины.
import asyncio
import time

from src.observability import metrics
from src.observability.events import log_event, log_events
from src.observability.logging import get_logger

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import Match, Vacancy
from src.services.llm_service import (
    BATCH_SIZE,
    score_vacancy,
    score_vacancies_batch,
)
from src.services.scoring_quota import quota_left, spend_or_log
from src.services.vacancy_first_classifier import is_vacancy_ml
from src.observability.logging import get_logger

log = get_logger(__name__)

MATCH_THRESHOLD = 70  # ниже порога average_match вакансия не попадает в категорию match

LLM_RETRIES = 2  # доп. попытки после первой (итого до 3 вызовов)
LLM_RETRY_DELAY = 5.0  # базовая пауза между попытками; растёт: 5, 10 сек

# статусы score_match — то, что видит вызывающий код
SCORE_OK = "done"  # скор посчитан и записан, квота списана
SCORE_REJECTED = "rejected"  # мини-модель отсекла текст (бесплатно), записали other
SCORE_QUOTA = "quota"  # дневная квота пользователя исчерпана, пара остаётся pending
SCORE_ERROR = "error"  # LLM упал или запись не прошла, пара остаётся pending


def classify_match(skills: int, experience: int, average: int, query_conflict: bool) -> str:
    """Детерминированная категория. Считаем в коде, а не LLM — списки стабильны
    и их можно пересчитать на исторических данных без повторных вызовов LLM."""
    if skills == 0 and experience == 0:
        return "other"
    if query_conflict:
        # совпадает по навыкам, но отклоняется от строгого требования запроса:
        # отдельный список, а не мусор — пользователь может заинтересоваться
        return "conflict"
    if average >= MATCH_THRESHOLD:
        return "match"
    return "weak"


def _coalesce(value, fallback):
    return value if value is not None else fallback


async def _mark_not_vacancy(db: AsyncSession, match_id) -> None:
    """Записать вердикт мини-модели: это не вакансия (бесплатно, без LLM).
    Скор 0 означает: в LLM эта пара больше не пойдёт никогда."""
    await db.execute(
        update(Match).where(Match.id == match_id)
        .values(skills_match=0, experience_match=0,
                average_match=0, query_conflict=False,
                match_category="other",
                match_summary="Не вакансия (мини-модель)")
    )
    await db.commit()


async def _score_with_retry(raw_text: str, resume_text: str, prompt_query: str):
    """Одиночный вызов с ретраями (5/10 сек). Ретраи оправданы только для
    сетевых и разовых сбоев: тексты усекаются до промпт-лимитов на входе
    (см. VACANCY_CHARS / RESUME_CHARS в llm_service), поэтому падать по
    длине больше нечему, а ретрай с тем же промптом — обычная попытка.
    Отдельный «усечённый уровень» убран: он дублировал бы обычный вызов
    с теми же текстами и жёг латентность на каждый провал."""
    last_exc: Exception | None = None
    for attempt in range(LLM_RETRIES + 1):
        if attempt:
            delay = LLM_RETRY_DELAY * attempt  # 5, 10, ... — нарастающая пауза
            log.warning("llm_retry", attempt=attempt, max_attempts=LLM_RETRIES + 1,
                        delay=delay, error=repr(last_exc))
            await asyncio.sleep(delay)
        t0 = time.perf_counter()
        try:
            score = await score_vacancy(raw_text, resume_text, prompt_query)
            if score is None:
                raise RuntimeError("LLM вернул пустой ответ")
            metrics.record_llm_call("single", "ok", time.perf_counter() - t0)
            return score
        except Exception as exc:
            last_exc = exc
            metrics.record_llm_call("single", "error", time.perf_counter() - t0)
            log.warning("llm_single_failed", attempt=attempt + 1,
                        max_attempts=LLM_RETRIES + 1, error=repr(exc))
    raise last_exc from last_exc


async def _apply_score(db: AsyncSession, match_row, vacancy_row, score,
                       prefer_existing: bool) -> None:
    """Пишет паспорт вакансии + скор пары. prefer_existing=True (hh) не затирает
    данные из API пустотой от LLM: пропускаем только непустые значения."""
    if prefer_existing:
        passport = dict(
            company_name=_coalesce(score.company_name, vacancy_row.company_name),
            company_url=_coalesce(score.company_url, vacancy_row.company_url),
            work_format=_coalesce(score.work_format, vacancy_row.work_format),
            salary_min=_coalesce(score.salary_min, vacancy_row.salary_min),
            salary_max=_coalesce(score.salary_max, vacancy_row.salary_max),
            salary_currency=_coalesce(score.salary_currency, vacancy_row.salary_currency),
        )
    else:
        passport = dict(
            company_name=score.company_name,
            company_url=score.company_url,
            work_format=score.work_format,
            salary_min=score.salary_min,
            salary_max=score.salary_max,
            salary_currency=score.salary_currency,
        )
    # телефон/почта/прочие контакты LLM извлекает из текста — пишем в обоих режимах
    passport.update(telegram=score.telegram, email=score.email,
                    other_contacts=score.other_contacts)

    # паспорт — свойство вакансии; скор, категория и конфликт — свойство пары
    await db.execute(update(Vacancy).where(Vacancy.id == vacancy_row.id).values(**passport))
    await db.execute(
        update(Match).where(Match.id == match_row.id)
        .values(
            skills_match=score.skills_match,
            experience_match=score.experience_match,
            average_match=score.average_match,
            query_conflict=score.query_conflict,
            conflict_reasons=score.conflict_reasons or [],
            match_category=classify_match(
                score.skills_match, score.experience_match,
                score.average_match, score.query_conflict,
            ),
            match_summary=score.match_summary,
            low_confidence=score.low_confidence,
        )
    )
    await db.commit()  # блокировки строк живут секунды, а не десятки минут
    metrics.record_match(metrics.MatchAction.UPDATED)   # после commit: откат транзакции счётчик не искажает


async def _score_llm_pipeline(db, user_id, match_row, vacancy_row,
                              resume_text, prompt_query, prefer_existing) -> str:
    t0 = time.perf_counter()
    try:
        score = await _score_with_retry(vacancy_row.raw_text or "",
                                        resume_text, prompt_query)
    except Exception:
        log.error("scoring_failed", source_id=vacancy_row.source_id,
                  attempts=LLM_RETRIES + 2, exc_info=True)
        await log_event("llm_single_called", user_id=user_id,
                        match_id=match_row.id, outcome="error",
                        latency_ms=int((time.perf_counter() - t0) * 1000))
        return SCORE_ERROR

    if not await spend_or_log(db, user_id, kind="single"):
        await log_event("llm_single_called", user_id=user_id,
                        match_id=match_row.id, outcome="quota")
        return SCORE_QUOTA

    try:
        await _apply_score(db, match_row, vacancy_row, score, prefer_existing)
    except Exception:
        await db.rollback()
        log.error("score_write_failed", source_id=vacancy_row.source_id, exc_info=True)
        await log_event("llm_single_called", user_id=user_id,
                        match_id=match_row.id, outcome="error")
        return SCORE_ERROR

    await log_event("llm_single_called", user_id=user_id, match_id=match_row.id,
                    outcome="ok", latency_ms=int((time.perf_counter() - t0) * 1000))
    return SCORE_OK


async def score_match(db: AsyncSession, user_id, match_row, vacancy_row,
                      resume_text: str, prompt_query: str,
                      prefer_existing: bool = False) -> str:
    """Полный проход одной пары «запрос × вакансия» (одиночный путь). Возвращает
    один из SCORE_*. При "quota" и "error" вакансия остаётся pending без
    изменений и доскорится в следующем цикле; квота при этом не тратится."""
    raw_text = vacancy_row.raw_text or ""

    # --- мини-модель: статьи/мемы отсекаем без траты квоты GigaChat ---
    if not await is_vacancy_ml(raw_text):
        try:
            await _mark_not_vacancy(db, match_row.id)
        except Exception:
            await db.rollback()
            log.error("mini_classifier_write_failed",
                      source_id=vacancy_row.source_id, exc_info=True)
            return SCORE_ERROR
        return SCORE_REJECTED

    result = await _score_llm_pipeline(db, user_id, match_row, vacancy_row,
                                       resume_text, prompt_query, prefer_existing)
    # score_match не вызывается из score_matches_batch (тот идёт через
    # _score_llm_pipeline напрямую), так что двойного учёта scores_total нет
    metrics.record_score(result)
    await log_event("score_status", user_id=user_id,
                    status=result, match_id=match_row.id)
    return result


async def _score_chunk(db: AsyncSession, user_id, chunk,
                       resume_text: str, prompt_query: str,
                       prefer_existing: bool) -> dict:
    """Одна пачка до BATCH_SIZE пар: батч-вызов → запись → одиночный фолбэк
    для вакансий, по которым батч не ответил."""
    statuses: dict = {}
    vacancy_texts = [vr.raw_text or "" for _, vr in chunk]

    batch_results: dict[int, object] = {}
    t0 = time.perf_counter()
    try:
        batch_results = await score_vacancies_batch(vacancy_texts, resume_text, prompt_query)
    except Exception as exc:
        latency = time.perf_counter() - t0
        metrics.record_llm_call("batch", "error", latency)
        log.warning("llm_batch_failed", batch_size=len(chunk), error=repr(exc))
        await log_event("llm_batch_failed", user_id=user_id,
                        batch_size=len(chunk), error=repr(exc))
    else:
        latency = time.perf_counter() - t0
        ok_count = len(batch_results)
        fallback_count = len(chunk) - ok_count
        metrics.record_llm_call(
            "batch", "fallback" if fallback_count else "ok", latency)
        await log_event("llm_batch_called", user_id=user_id,
                        batch_size=len(chunk), ok_count=ok_count,
                        fallback_count=fallback_count,
                        latency_ms=int(latency * 1000))

    if batch_results:
        # один вызов LLM = одна единица квоты, независимо от числа вакансий в пачке
        if not await spend_or_log(db, user_id, kind="batch"):
            log.info("batch_quota_exhausted", batch_size=len(chunk))
            # пачку уже посчитали, но без квоты не записываем: скоры пропадут,
            # пары доскорятся в следующем цикле (как и в одиночном пути)
            return {m.id: SCORE_QUOTA for m, _ in chunk}
        for idx, score in batch_results.items():
            match_row, vacancy_row = chunk[idx - 1]
            try:
                await _apply_score(db, match_row, vacancy_row, score, prefer_existing)
                statuses[match_row.id] = SCORE_OK
            except Exception:
                await db.rollback()
                log.error("batch_score_write_failed",
                          source_id=vacancy_row.source_id, exc_info=True)
                statuses[match_row.id] = SCORE_ERROR

    # фолбэк: всё, что не записано из пачки (упал батч, модель пропустила id,
    # запись не прошла) — по одиночному конвейеру с ретраями и усечением
    fallback = [(m, v) for m, v in chunk if statuses.get(m.id) != SCORE_OK]
    if fallback:
        metrics.record_fallback(len(fallback))
        log.info("batch_fallback", batch_size=len(chunk),
                 fallback_count=len(fallback))
    for match_row, vacancy_row in fallback:
        statuses[match_row.id] = await _score_llm_pipeline(
            db, user_id, match_row, vacancy_row,
            resume_text, prompt_query, prefer_existing)
    return statuses


async def score_matches_batch(db: AsyncSession, user_id, pairs,
                              resume_text: str, prompt_query: str,
                              prefer_existing: bool = False) -> dict:
    """Батч-скоринг списка пар (match_row, vacancy_row). Возвращает
    {match_id: SCORE_*}. Заменяет цикл «for pair: await score_match(...):
    10 вакансий → один вызов LLM и одна единица квоты на пачку.

    Порядок для каждой пары: мини-классификатор (бесплатно) → пачка →
    одиночный фолбэк с ретраями → усечённый вызов. При "quota" и "error"
    пара остаётся pending и доскорится в следующем цикле."""
    statuses: dict = {}
    pending: list = []

    if not pairs:
        return statuses

    # предпроверка квоты: если заведомо пуста — не сжигаем вызовы LLM впустую.
    # Гонка с параллельным списанием не критична: spend_or_log всё равно
    # атомарен и отменит запись результата.
    if await quota_left(db, user_id) <= 0:
        log.info("quota_precheck_empty", user_id=str(user_id),
                 pending_count=len(pairs))
        await log_event("quota_precheck_empty", user_id=user_id,
                        pending_count=len(pairs))
        # пустой dict — сигнал вызывающему «квота исчерпана на предпроверке»:
        # статусы не считаем, воркер прервёт цикл по not statuses
        return {}

    # мини-классификатор — бесплатно, до всяких батчей
    for match_row, vacancy_row in pairs:
        raw_text = vacancy_row.raw_text or ""
        if not await is_vacancy_ml(raw_text):
            try:
                await _mark_not_vacancy(db, match_row.id)
                statuses[match_row.id] = SCORE_REJECTED
            except Exception:
                await db.rollback()
                log.error("mini_classifier_write_failed",
                          source_id=vacancy_row.source_id, exc_info=True)
                statuses[match_row.id] = SCORE_ERROR
        else:
            pending.append((match_row, vacancy_row))

    # пачки по BATCH_SIZE; внутри каждой — свой вызов LLM и своё списание квоты
    for start in range(0, len(pending), BATCH_SIZE):
        chunk = pending[start:start + BATCH_SIZE]
        statuses.update(await _score_chunk(db, user_id, chunk,
                                           resume_text, prompt_query, prefer_existing))

    # сводка по статусам: метрика scores_total + события score_status
    # одним пакетным INSERT (events.log_events)
    for status in statuses.values():
        metrics.record_score(status)
    await log_events([
        {"event_type": "score_status", "user_id": user_id,
         "payload": {"status": status, "match_id": str(match_id)}}
        for match_id, status in statuses.items()
    ])
    return statuses

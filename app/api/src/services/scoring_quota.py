# src/services/scoring_quota.py
# Суточная квота скорингов: per-user и персистентная в БД.
#
# Было: счётчик в памяти процесса, общий на всех, сбрасывался рестартом воркера.
# Стало: таблица scoring_quota_usage, одна строка на пару (user_id, day).
# Инкремент атомарный (INSERT ... ON CONFLICT DO UPDATE), так что даже при
# нескольких воркерах счёт не дублируется и лимит не превышается.
#
# Наблюдаемость (этап 1 ТЗ):
#  - spend_or_log инкрементирует quota_spent_total{kind} и пишет событие
#    quota_spent (kind, units) — по факту успешного списания;
#  - kind — batch | single: семантика «1 списание = 1 вызов LLM» сохранена,
#    батч-списание в _score_chunk передаёт kind="batch";
#  - все логи — структурные события structlog (snake_case, первое поле — суть).
import datetime as dt

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from src.models import ScoringQuotaUsage
from src.observability import metrics
from src.observability.events import log_event
from src.observability.logging import get_logger

log = get_logger(__name__)

# Лимит на ПОЛЬЗОВАТЕЛЯ в сутки (UTC), не на всю систему.
# Сейчас пользователей один — поведение на вид то же, но счёт станет честным
# при втором пользователе и не будет сбрасываться при рестарте воркера.
SCORE_DAILY_LIMIT = 200


def _today_utc() -> dt.date:
    return dt.datetime.now(dt.timezone.utc).date()


async def scored_today(db: AsyncSession, user_id) -> int:
    """Сколько скорингов пользователь уже потратил сегодня (UTC)."""
    return await db.scalar(
        select(ScoringQuotaUsage.scored).where(
            ScoringQuotaUsage.user_id == user_id,
            ScoringQuotaUsage.day == _today_utc(),
            )
    ) or 0


async def quota_left(db: AsyncSession, user_id) -> int:
    """Остаток квоты на сегодня. Для логов и диагностики; в основном потоке
    решения принимает spend(), а не отдельная проверка — она теряла бы атомарность."""
    return max(0, SCORE_DAILY_LIMIT - await scored_today(db, user_id))


async def spend(db: AsyncSession, user_id, amount: int = 1) -> bool:
    """Списать amount скорингов из дневной квоты пользователя.

    Возвращает True, если списание удалось, и False, если квота на сегодня
    исчерпана. Вызов НЕ коммитит транзакцию сам — коммит делает вызывающий
    код вместе с результатами скоринга (списание живёт в одной транзакции
    со скором: если воркер упал после скоринга до коммита, вакансия вернётся
    в pending и будет доскорена завтра — квота на этот скоринг не сгорит).

    Конкурентность: два воркера, списывающие одновременно, упираются в
    уникальный PK (user_id, day); ON CONFLICT делает инкремент атомарно,
    а WHERE в DO UPDATE не даёт перепрыгнуть лимит. Если обновление не
    произошло (упёрлись в лимит), RETURNING не вернёт строку — это и есть
    сигнал False.
    """
    today = _today_utc()

    stmt = (
        pg_insert(ScoringQuotaUsage)
        .values(user_id=user_id, day=today, scored=amount)
        .on_conflict_do_update(
            index_elements=[ScoringQuotaUsage.user_id, ScoringQuotaUsage.day],
            set_={"scored": ScoringQuotaUsage.scored + amount},
            # не обновлять, если после инкремента вылезем за лимит
            where=ScoringQuotaUsage.scored + amount <= SCORE_DAILY_LIMIT,
        )
        .returning(ScoringQuotaUsage.scored)
    )

    new_total = await db.scalar(stmt)

    if new_total is None:
        # конфликт была, но WHERE не пустил — лимит исчерпан
        return False

    if new_total >= SCORE_DAILY_LIMIT:
        log.info("quota_limit_reached", user_id=str(user_id),
                 spent=new_total, limit=SCORE_DAILY_LIMIT)
    return True


async def spend_or_log(db: AsyncSession, user_id, amount: int = 1,
                       kind: str = "single") -> bool:
    """Обёртка списания с наблюдаемостью (этап 1 ТЗ, п. 3.6):
    успешное списание — метрика quota_spent_total{kind} + событие quota_spent
    (kind, units) в event_log; отказ — структурный лог, вакансии остаются
    в pending до завтра.

    kind: "batch" — списание за один батч-вызов LLM (_score_chunk),
    "single" — за один одиночный вызов (фолбэк, score_match, collect).
    Семантика «1 списание = 1 вызов LLM» не меняется.
    """
    ok = await spend(db, user_id, amount)
    if ok:
        metrics.record_quota(kind, amount)
        await log_event("quota_spent", user_id=user_id, kind=kind, units=amount)
    else:
        left = await quota_left(db, user_id)
        log.info("quota_exhausted", user_id=str(user_id), quota_left=left)
    return ok

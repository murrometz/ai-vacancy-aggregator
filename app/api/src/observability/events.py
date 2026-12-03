# src/observability/events.py
# Бизнес-события в таблицу event_log: семантика, которую не видно в
# инфраструктуре (квота, усечённый режим, причины конфликтов).
#
# РЕШЕНИЕ ПО СЕССИИ: событие пишется ОТДЕЛЬНОЙ короткой сессией (SessionLocal),
# а не той же сессией db, что и основная транзакция. Причины:
#  1) события не откатываются вместе с основной транзакцией (падение записи
#     скоринга не должно стирать историю «что происходило»);
#  2) события не держат блокировки основной транзакции и не удлиняют её;
#  3) запись события не должна ломать основной поток: любое исключение
#     глотается с warning в structlog (критерий приёмки 4).
import json

from sqlalchemy.ext.asyncio import AsyncSession  # noqa: F401 — для типизации вызывающих

from src.db import SessionLocal
from src.models import EventLog
from src.observability.logging import get_logger
from src.observability.trace import current_trace_id

log = get_logger(__name__)


def _jsonable(payload: dict) -> dict:
    """JSONB не принимает datetime/UUID — приводим к простым типам."""
    return json.loads(json.dumps(payload, ensure_ascii=False, default=str))


async def log_event(event_type: str, *, user_id=None, severity: str = "info",
                    **payload) -> None:
    """Единственная точка записи события. Никогда не бросает исключение наружу."""
    try:
        async with SessionLocal() as db:
            db.add(EventLog(
                trace_id=current_trace_id(),
                user_id=user_id,
                event_type=event_type,
                severity=severity,
                payload=_jsonable(payload),
            ))
            await db.commit()
    except Exception as exc:
        log.warning("event_log_write_failed", event_type=event_type, error=repr(exc))


async def log_events(rows: list[dict]) -> None:
    """Пакетная запись (score_status по каждой паре пачки — одним INSERT'ом).
    rows: [{"event_type": ..., "user_id": ..., "severity": ..., "payload": {...}}]."""
    if not rows:
        return
    try:
        async with SessionLocal() as db:
            db.add_all([
                EventLog(
                    trace_id=r.get("trace_id") or current_trace_id(),
                    user_id=r.get("user_id"),
                    event_type=r["event_type"],
                    severity=r.get("severity", "info"),
                    payload=_jsonable(r.get("payload") or {}),
                )
                for r in rows
            ])
            await db.commit()
    except Exception as exc:
        log.warning("event_log_write_failed", count=len(rows), error=repr(exc))

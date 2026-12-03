# src/observability/logging.py
# structlog с JSON-рендерером.
#
# Этап 2: trace_id теперь приходит из активного OTel-спана — это происходит
# внутри trace.current_trace_id(), процессор остаётся единственной точкой
# прикрепления trace_id к записям (замена привязки из фазы 1 выполнена
# без правки вызывающего кода: и structlog, и stdlib-логи, и events.py
# читают current_trace_id() как раньше).
#
# Собственные логи идут через structlog: merge_contextvars -> trace_id ->
# add_log_level -> TimeStamper(ts, iso) -> dict_tracebacks -> JSONRenderer.
# Логи сторонних библиотек (telethon, uvicorn) идут через ProcessorFormatter
# с тем же JSON-рендером — иначе docker logs не будет целиком JSON
# (критерий приёмки 1).
#
# logging.basicConfig(format="%(message)s") вызывается как в ТЗ: прежний
# текстовый форматтер на процессоры structlog не наслаивается, дублирования нет.
import logging
import sys

import structlog

from src.observability.trace import current_trace_id


def _add_trace_id(logger, method_name, event_dict):
    """structlog-процессор: trace_id из активного OTel-спана (внутри
    current_trace_id()), вне спана — contextvar-фолбэк фазы 1.
    setdefault: если trace_id уже привязан через bind_contextvars
    (например, api-слой привязал id запроса), не перезатираем."""
    try:
        event_dict.setdefault("trace_id", current_trace_id())
    except Exception:  # noqa: BLE001 — сбой телеметрии не должен ломать логирование
        event_dict.setdefault("trace_id", None)
    return event_dict


_STDLIB_CHAIN = [
    structlog.contextvars.merge_contextvars,
    _add_trace_id,
    structlog.stdlib.add_log_level,
    structlog.processors.TimeStamper(fmt="iso", key="ts"),
    structlog.processors.dict_tracebacks,
]


def configure_logging(level: str = "INFO") -> None:
    """Настройка JSON-логов всего процесса. Идемпотентна: можно звать из
    воркера, из collect (он живёт и в api-процессе) и из main.py."""
    # совместимость со старым кодом: базовая настройка stdlib, но формат
    # %(message)s, чтобы текстовый форматтер не дублировал JSON structlog
    logging.basicConfig(format="%(message)s", stream=sys.stdout)

    # сторонние stdlib-логгеры (telethon, uvicorn) — тоже в JSON
    for handler in logging.getLogger().handlers:
        handler.setFormatter(structlog.stdlib.ProcessorFormatter(
            processor=structlog.processors.JSONRenderer(ensure_ascii=False),
            foreign_pre_chain=_STDLIB_CHAIN,
        ))
    logging.getLogger().setLevel(level)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            _add_trace_id,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", key="ts"),
            structlog.processors.dict_tracebacks,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging.getLevelNamesMapping().get(level.upper(), logging.INFO)
        ),
        logger_factory=structlog.PrintLoggerFactory(sys.stdout),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None) -> structlog.BoundLogger:
    """Логгер: каждое событие получает trace_id из активного спана или
    contextvar-фолбэка (см. _add_trace_id)."""
    return structlog.get_logger(name)

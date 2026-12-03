# src/observability/telemetry.py
# Единая точка подключения наблюдаемости (этап 2 ТЗ, п. 4.3 + решение владельца):
#  - OpenTelemetry: TracerProvider с Resource(service.name="job-scoring"),
#    OTLP-экспортёр в Tempo, BatchSpanProcessor;
#  - инструментация: httpx (трейсы вызовов GigaChat с латентностью),
#    SQLAlchemy (трейсы запросов к БД), FastAPI (корневой span каждого
#    api-запроса: метод, путь, статус, общая латентность — расширение сверх
#    минимального списка п. 4.3, отмечено здесь осознанно);
#  - Sentry подключается в main.py/worker.py через init_sentry() — его init
#    требует интеграций фреймворка, отличных для api и воркера, поэтому живёт
#    в точках входа, а не здесь.
#
# ВАЖНО о порядке: setup_telemetry() должна вызваться ДО создания экземпляра
# FastAPI() и до первого исходящего httpx-запроса — глобальные instrument()
# патчат классы, объекты, созданные позже, трассируются автоматически.
import logging
from urllib.parse import urlparse

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from contextlib import contextmanager
from opentelemetry import trace

from src.observability.logging import get_logger
from src.config import settings

log = get_logger(__name__)

_tracer_provider: TracerProvider | None = None

SERVICE_NAME = "job-scoring"

_TRACER = trace.get_tracer("job-scoring.worker")


def _otlp_grpc_endpoint(raw: str) -> tuple[str, bool]:
    """Готовим endpoint для grpc-экспортёра. Он принимает и 'tempo:4317',
    и 'http://tempo:4317'; для http:// нужно insecure=True, иначе exporter
    попробует TLS и упадёт с ошибкой handshake на каждый батч."""
    parsed = urlparse(raw)
    if parsed.scheme:
        # grpc-экспортёр хочет чистый host:port без схемы
        host = parsed.netloc or parsed.path
        return host, parsed.scheme != "https"
    return raw, True  # схема не указана — считаем трафик внутри docker-сети insecure


def setup_telemetry() -> None:
    """Инициализация OTel для всего процесса. Вызывается ОДИН раз на процесс
    в точке входа (main.py, worker.py) ДО создания FastAPI-приложения и
    до первого исходящего запроса."""
    global _tracer_provider
    if _tracer_provider is not None:
        return

    resource = Resource.create({
        "service.name": SERVICE_NAME,
        "service.version": settings.app_version,
    })
    provider = TracerProvider(resource=resource)

    if settings.otlp_endpoint:
        endpoint, insecure = _otlp_grpc_endpoint(settings.otlp_endpoint)
        try:
            exporter = OTLPSpanExporter(endpoint=endpoint, insecure=insecure)
            provider.add_span_processor(BatchSpanProcessor(exporter))
            log.info("otlp_exporter_started", endpoint=endpoint)
        except Exception as exc:  # noqa: BLE001 — Tempo может быть не поднят, но сервис должен жить
            log.error("otlp_exporter_failed", endpoint=endpoint, error=repr(exc))
            # спаны остаются локальными: current_trace_id() и вложенность работают,
            # в Tempo ничего не попадёт — увидим в логе при первом старте
    else:
        log.warning("otlp_endpoint_not_set", hint="spans stay local, Tempo gets nothing")

    trace.set_tracer_provider(provider)
    _tracer_provider = provider

    # глобальная инструментация: патчатся классы, поэтому действует на все
    # клиенты и приложения, созданные ПОСЛЕ этого вызова — вызывать до
    # создания FastAPI-экземпляра и до первого httpx-запроса
    HTTPXClientInstrumentor().instrument()
    SQLAlchemyInstrumentor().instrument()
    FastAPIInstrumentor().instrument()


def shutdown_telemetry() -> None:
    """Слить остаток BatchSpanProcessor-буфера в Tempo. Для воркера — в finally
    main(); для api достаточно atexit-поведения самого SDK, но вызов
    безвреден и там."""
    global _tracer_provider
    if _tracer_provider is not None:
        try:
            _tracer_provider.shutdown()
        except Exception:  # noqa: BLE001 — на выходе ошибки телеметрии не критичны
            pass
        _tracer_provider = None

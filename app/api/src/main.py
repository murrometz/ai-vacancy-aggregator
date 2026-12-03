# src/main.py
# Точка входа api-процесса: FastAPI + HTTP /metrics.
#
# Наблюдаемость (этапы 1–2 ТЗ):
#  - configure_logging(settings.log_level) — JSON-логи для всего процесса,
#    включая сторонние stdlib-логгеры (uvicorn, httpx); basicConfig вызывается
#    внутри с format="%(message)s", текстового наслоения нет;
#  - setup_telemetry() — OTel TracerProvider + OTLP-экспортёр в Tempo +
#    инструментация httpx/SQLAlchemy/FastAPI. ВАЖНО: вызывается ДО создания
#    FastAPI(...): глобальные instrument() патчат классы, приложения, созданные
#    позже, трассируются автоматически. Корневой span запроса даёт
#    FastAPI-инструментация — дерево «запрос → scoring_cycle → GigaChat»
#    в Tempo собирается целиком;
#  - init_sentry() — DSN через env, sample rate 0.2; FastApiIntegration
#    (контекст запроса в ошибках: URL, метод) + AsyncioIntegration;
#  - /metrics смонтирован через prometheus_client.make_asgi_app() — те же
#    метрики, что и у воркера, отдаются на порту 8000, отдельный порт не нужен.
import uvicorn
from fastapi import FastAPI
from prometheus_client import make_asgi_app

from src.config import settings
from src.observability.logging import configure_logging, get_logger
from src.observability.telemetry import setup_telemetry, shutdown_telemetry

log = get_logger(__name__)

def init_sentry() -> None:
    """Sentry api-процесса (п. 4.2): DSN через env, sample rate 0.2.
    FastApiIntegration — ошибки из роутеров приходят с контекстом запроса
    (URL, метод); AsyncioIntegration — корректные стектрейсы из async-кода.
    Без DSN — no-op: локальный запуск без облака не должен падать."""
    if not settings.sentry_dsn:
        log.info("sentry_disabled", hint="SENTRY_DSN не задан")
        return
    import sentry_sdk
    from sentry_sdk.integrations.asyncio import AsyncioIntegration
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    sentry_sdk.init(
        dsn=settings.sentry_dsn,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        integrations=[FastApiIntegration(), AsyncioIntegration()],
        release=f"job-scoring@{settings.app_version}",
    )
    log.info(
        "sentry_initialized", traces_sample_rate=settings.sentry_traces_sample_rate
    )

# --- порядок инициализации критичен ---
configure_logging(settings.log_level)   # 1. логи: JSON всего процесса
setup_telemetry()                       # 2. OTel: до создания FastAPI-классов-патчей
init_sentry()                           # 3. Sentry: после OTel, до первого запроса

from src.routers import auth, users, resumes, searches, vacancies
from src.routers.resumes import router_cover

app = FastAPI(title="Vacancy parser API", version="1.0.0")

app.include_router(auth.router)
app.include_router(resumes.router)
app.include_router(router_cover)
app.include_router(searches.router)
app.include_router(vacancies.router)
app.include_router(users.router)

# метрики на том же порту, что и api: отдельный METRICS_PORT для api не нужен
app.mount("/metrics", make_asgi_app())


@app.get("/health")
async def health():
    return {"status": "ok"}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)

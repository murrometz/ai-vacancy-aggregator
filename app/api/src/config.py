# src/config.py
# Настройки через pydantic-settings: env-переменные + .env (п. 3.2 ТЗ).
# Все параметры наблюдаемости этапа 2 — опциональные с пустыми дефолтами:
# без SENTRY_DSN и OTEL_EXPORTER_OTLP_ENDPOINT сервис обязан запускаться
# локально (graceful degradation: Sentry — no-op, спаны OTel живут локально
# и не экспортируются, корреляция логов по trace_id сохраняется).
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    database_url: str
    telegram_api_id: int
    telegram_api_hash: str
    telegram_string_session: str
    telegram_session_name: str = "session"  # доменно-безопасный дефолт можно оставить
    telegram_sessions_dir: str = "/app/sessions"
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    jwt_secret: str = ""  # обязателен только для api, проверка в src/auth.py

    app_version: str = "1.0.0"
    log_level: str = "INFO"

    # --- наблюдаемость, этап 2 ---
    metrics_port: int = 9100  # HTTP /metrics воркера (prometheus_client); api отдаёт /metrics на своём порту 8000
    otlp_endpoint: str = ""  # OTLP-gRPC Tempo, напр. "tempo:4317"; пусто — спаны не экспортируются
    sentry_dsn: str = ""  # пусто — sentry_sdk.init не вызывается (no-op в worker.py/main.py)
    sentry_traces_sample_rate: float = 0.2  # доля трасс производительности в Sentry (п. 4.2)


settings = Settings()

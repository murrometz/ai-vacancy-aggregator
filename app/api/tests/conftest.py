"""Окружение для тестов: settings валидируется при импорте src.config,
поэтому все обязательные переменные должны существовать ДО импорта src.*.
Значения фиктивные — реальную сеть и БД тесты не трогают (LLM замокан,
коннектов нет); живой контрольный прогон читает настоящие ключи из .env
вручную, см. README-команду с RUN_LLM_TESTS."""

import os

_TEST_ENV = {
    "DATABASE_URL": "postgresql+asyncpg://test:test@localhost:5432/test",
    "TELEGRAM_API_ID": "1",
    "TELEGRAM_API_HASH": "test",
    "TELEGRAM_SESSION_NAME": "test_session",
    "TELEGRAM_STRING_SESSION": "test",
    "LLM_API_KEY": "test",
    "LLM_BASE_URL": "https://localhost",
    "LLM_MODEL": "test",
}

for key, value in _TEST_ENV.items():
    os.environ.setdefault(key, value)

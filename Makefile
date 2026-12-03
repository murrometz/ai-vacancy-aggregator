# Vacancy Parser — управление проектом из корня
# Список целей: make help

COMPOSE := docker compose
API_DIR := app/api
NLI_MODEL := $(API_DIR)/src/services/models/nli_onnx/onnx/model_quantized.onnx

.DEFAULT_GOAL := help
.PHONY: help setup venv poetry env secret up stop restart down build download-local-model \
	logs logs-api logs-worker logs-ui shell db-shell tg-login migrate clean pack-code

help:
	@echo "Установка и настройка:"
	@echo "  make setup    — полная настройка: venv + poetry + .env"
	@echo "  make venv     — создать виртуальное окружение (.venv в корне проекта)"
	@echo "  make poetry   — poetry lock && poetry install в .venv"
	@echo "  make env      — создать .env из .env.example (если его нет)"
	@echo "  make secret   — сгенерировать JWT_SECRET"
	@echo "  make download-local-model — скачать ONNX-модель классификатора (один раз)"
	@echo "Docker:"
	@echo "  make up       — собрать и запустить всё (postgres, api, worker, ui)"
	@echo "  make stop | restart | down | build"
	@echo "  make logs | logs-api | logs-worker | logs-ui"
	@echo "  make shell    — bash внутри контейнера api"
	@echo "  make db-shell — psql в postgres (читает .env)"
	@echo "  make tg-login — авторизация Telegram-сессии (один раз)"
	@echo "  make migrate  — alembic upgrade head"
	@echo "  make clean    — полный снос: down -v (удалит БД и тома!)"

# ---------- Установка и настройка ----------

venv:
	python3 -m venv .venv
	@echo "→ Окружение создано: .venv в корне проекта."
	@echo "  Активация: source .venv/bin/activate"
	@echo "  (Windows: .venv\\Scripts\\activate.bat)"

poetry:
	cd $(API_DIR) && poetry env use ../../.venv/bin/python && poetry lock && poetry install
	@echo "→ Зависимости Python установлены в .venv"

env:
	@if [ ! -f .env ]; then \
		cp .env.example .env; \
		echo "→ Создан .env. Заполните: TELEGRAM_API_ID/HASH, LLM_*, JWT_SECRET."; \
	else \
		echo ".env уже существует"; \
	fi

secret:
	@openssl rand -hex 32

setup: venv poetry env
	@echo "→ Настройка завершена. Запуск: make up"

# ---------- Docker ----------

up: download-local-model
	$(COMPOSE) up -d
	@echo "→ Сервисы подняты. Проверка: http://localhost:8000/health и http://localhost:5173"

stop:
	$(COMPOSE) stop

restart:
	$(COMPOSE) restart

down:
	$(COMPOSE) down

build:
	$(COMPOSE) build

logs:
	$(COMPOSE) logs -f --tail=100

logs-api:
	$(COMPOSE) logs -f --tail=100 api

logs-worker:
	$(COMPOSE) logs -f --tail=100 worker

logs-ui:
	$(COMPOSE) logs -f --tail=100 ui

shell:
	$(COMPOSE) exec api bash

db-shell:
	@PG_USER=$$(grep -E '^POSTGRES_USER=' .env | cut -d= -f2); \
	PG_DB=$$(grep -E '^POSTGRES_DB=' .env | cut -d= -f2); \
	$(COMPOSE) exec postgres psql -U "$$PG_USER" -d "$$PG_DB"

tg-login:
	$(COMPOSE) exec -e PYTHONUNBUFFERED=1 api python -m src.scripts.telegram_login

migrate:
	$(COMPOSE) exec api alembic upgrade head

clean:
	@echo "ВНИМАНИЕ: удалит БД, вакансии и Telegram-сессию (все тома)."
	@read -p "Продолжить? [y/N] " a; \
	[ "$$a" = "y" ] && $(COMPOSE) down -v || echo "Отменено"

pack-code:
	find -type f | grep -v 'package-lock.json' | grep -v '\.env' | grep -v diveevo  | grep -v .onnx | grep -v .mypy_cache | grep -v .coverage | grep -v .gigaide | grep -v .openide | grep -v .aiforopenide | grep -v __pycache__ | grep -v .pytest_cache | grep -v tmp | grep -v poetry.lock | grep -v 'diveevo/export/pack\.txt' | grep -v .venv | grep -v .git | grep -v .idea | grep -v .gitkeep | grep -v node_modules | xargs -I % sh -c 'echo "\n=== % ===\n"; cat "%"; echo "\n\n=== END TASK ===\n"' > diveevo/export/pack.txt

# NLI-модель для воркера: скачивается один раз, идемпотентно
download-local-model:
	@if [ -f "$(NLI_MODEL)" ]; then \
		echo "→ NLI-модель на месте, пропуск."; \
	else \
		echo "→ Скачиваю NLI-модель (~280 МБ), это займёт пару минут."; \
		$(COMPOSE) build api >/dev/null; \
		$(COMPOSE) run --rm --no-deps api python -m src.scripts.download_classifier_model; \
	fi
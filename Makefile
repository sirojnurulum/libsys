.DEFAULT_GOAL := help

PYTHON ?= .venv/bin/python
COMPOSE ?= docker compose
HOST ?= 127.0.0.1
PORT ?= 8000
DEV_ENV = DEBUG=1 SECRET_KEY=$${SECRET_KEY:-dev-insecure-dev-only}

.PHONY: help setup db-up db-down migrate roles superuser seed run test lint check e2e prod-up prod-down backup

help:
	@echo "LibSys — perintah yang tersedia:"
	@echo "  make setup     Siapkan virtualenv dan install dependensi"
	@echo "  make run       Jalankan PostgreSQL, migrasi, role, lalu server di http://localhost:$(PORT)"
	@echo "  make db-up     Jalankan container PostgreSQL"
	@echo "  make db-down   Hentikan container PostgreSQL"
	@echo "  make migrate   Jalankan migrasi database"
	@echo "  make roles     Buat/update role dan permission staf"
	@echo "  make superuser Buat akun superuser Django"
	@echo "  make seed      Isi data demo idempotent (development)"
	@echo "  make test      Jalankan seluruh test"
	@echo "  make e2e       Jalankan smoke test E2E Playwright (butuh Chrome)"
	@echo "  make lint      Jalankan ruff"
	@echo "  make check     Jalankan Django system check"
	@echo "  make prod-up   Jalankan stack produksi Docker Compose (butuh .env.prod)"
	@echo "  make prod-down Hentikan stack produksi"
	@echo "  make backup    Backup database produksi ke folder backups/"

setup:
	@if [ ! -x "$(PYTHON)" ]; then \
		if command -v uv >/dev/null 2>&1; then \
			uv venv --python 3.13 .venv && uv pip install -r requirements-dev.txt; \
		else \
			python3 -m venv .venv && .venv/bin/python -m pip install -r requirements-dev.txt; \
		fi; \
	fi

db-up:
	$(COMPOSE) up -d --wait postgres

db-down:
	$(COMPOSE) down

migrate:
	$(DEV_ENV) $(PYTHON) manage.py migrate

roles:
	$(DEV_ENV) $(PYTHON) manage.py setup_roles

superuser:
	$(DEV_ENV) $(PYTHON) manage.py createsuperuser

seed: migrate roles
	$(DEV_ENV) $(PYTHON) manage.py seed_demo

run: setup db-up migrate roles
	$(DEV_ENV) $(PYTHON) manage.py runserver $(HOST):$(PORT)

test:
	$(PYTHON) -m pytest -q

e2e:
	$(PYTHON) -m pytest tests/e2e -m e2e -q

lint:
	$(PYTHON) -m ruff check .

check:
	$(DEV_ENV) $(PYTHON) manage.py check

prod-up:
	@test -f .env.prod || (echo "Buat .env.prod dari .env.prod.example terlebih dahulu." >&2; exit 1)
	docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build

prod-down:
	docker compose -f docker-compose.prod.yml --env-file .env.prod down

backup:
	./scripts/backup_db.sh

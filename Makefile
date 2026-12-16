.DEFAULT_GOAL := help

PYTHON ?= .venv/bin/python
COMPOSE ?= docker compose
HOST ?= 0.0.0.0
PORT ?= 8000

.PHONY: help setup db-up db-down migrate roles superuser seed run test lint check

help:
	@echo "LibSys — perintah yang tersedia:"
	@echo "  make setup     Siapkan virtualenv dan install dependensi"
	@echo "  make run       Jalankan PostgreSQL, migrasi, role, lalu server di http://localhost:$(PORT)"
	@echo "  make db-up     Jalankan container PostgreSQL"
	@echo "  make db-down   Hentikan container PostgreSQL"
	@echo "  make migrate   Jalankan migrasi database"
	@echo "  make roles     Buat/update role dan permission staf"
	@echo "  make superuser Buat akun superuser Django"
	@echo "  make seed      Isi data demo idempotent"
	@echo "  make test      Jalankan seluruh test"
	@echo "  make lint      Jalankan ruff"
	@echo "  make check     Jalankan Django system check"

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
	$(PYTHON) manage.py migrate

roles:
	$(PYTHON) manage.py setup_roles

superuser:
	$(PYTHON) manage.py createsuperuser

seed: migrate roles
	$(PYTHON) manage.py seed_demo

run: setup db-up migrate roles
	$(PYTHON) manage.py runserver $(HOST):$(PORT)

test:
	$(PYTHON) -m pytest -q

lint:
	$(PYTHON) -m ruff check .

check:
	$(PYTHON) manage.py check

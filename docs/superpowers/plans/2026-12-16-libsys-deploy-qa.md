# LibSys Deployment & QA Implementation Plan (Plan 5)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Make LibSys deployable on-prem with Docker Compose (Nginx + Gunicorn + PostgreSQL + backups), add CI for lint/check/migrations/tests, and verify production configuration.

**Architecture:** Multi-stage-free Python 3.13 slim image runs Django via Gunicorn behind Nginx; PostgreSQL stays internal; named volumes hold static files, private e-book media, and DB data. Nginx sets `X-Real-IP` for trusted-proxy CIDR logic and explicitly denies `/private-media/`. Backup script uses `pg_dump` via Compose with gzip and retention.

**Tech Stack:** Docker Compose, Nginx 1.27, Gunicorn 23, PostgreSQL 16, GitHub Actions, pytest.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md`

## Global Constraints

- No `git commit`/`git push` unless user explicitly asks.
- Do not serve `/private-media/` publicly.
- UI/pesan in Bahasa Indonesia; code/config identifiers in English.
- Keep secrets out of repo; `.env.prod` ignored; only `.env.prod.example` committed.
- TDD for configuration tests; final verify: pytest, ruff, manage.py check, makemigrations check, compose config validation, bash -n.

## Tasks

### Task 1: Production container and Compose stack
- Create `Dockerfile`, `.dockerignore`, `deploy/nginx.conf`, `docker-compose.prod.yml`, `.env.prod.example`, `scripts/backup_db.sh`.
- Add `gunicorn>=23.0` to `requirements.txt`; add production settings env handling (`CSRF_TRUSTED_ORIGINS`, proxy SSL, secure cookies).
- Tests in `tests/test_deploy_config.py` for required files, security directives, env defaults, backup script syntax.

### Task 2: CI, Makefile, README
- Create `.github/workflows/ci.yml` (PostgreSQL 16 service, Python 3.13, lint/check/migrations/pytest).
- Update `Makefile` with `prod-up`, `prod-down`, `backup`; update `.gitignore`; document deployment in README.

### Task 3: Verify and review
- Run full test suite, ruff, Django checks, `docker compose -f docker-compose.prod.yml --env-file .env.prod.example config` (temporary copy), `bash -n scripts/backup_db.sh`.
- Fresh Code Reviewer review; fix Critical/Important findings with TDD; report in Bahasa Indonesia without committing.

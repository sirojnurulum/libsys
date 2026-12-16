# LibSys

**LibSys** is a free and open-source Integrated Library System (ILS) for a central, national-scale public library operating from a single location.

It brings two systems together in one modular platform:

- **Library management (ILS)** — catalog, copies, membership, circulation, fines, holds, reports, acquisitions, serials, reserves, interlibrary loan, ERM, SIP2 self-check, and public OPAC.
- **Digital library** — in-library e-book reading with access controls, no public download endpoints, patron watermarking, and e-book lending licenses.

LibSys is designed to run **on-premises** on a local server inside the library building, using a Docker Compose deployment, with no mandatory cloud dependency.

> **Project status: working implementation in active hardening (pre-production).**
> Core ILS, digital library, OAI-PMH, PWA offline OPAC, circulation completeness, hold/notification lifecycle, search/audit trail, acquisitions, serials, course reserves, interlibrary loan, ERM/eHoldings/eUsage, SIP2 self-check, i18n (Indonesian/English), and a Swiss-minimal cyan UI are implemented and covered by automated tests (447 regular tests + 4 Playwright E2E tests). Review security, backup/restore, e-book licensing, and privacy requirements before serving real users.

---

## Table of Contents

- [Project Status](#project-status)
- [Why LibSys](#why-libsys)
- [Implemented Features](#implemented-features)
- [Out of Scope and Removed Features](#out-of-scope-and-removed-features)
- [Technology Stack](#technology-stack)
- [Architecture](#architecture)
- [Documentation](#documentation)
- [Roadmap](#roadmap)
- [Installation and Deployment](#installation-and-deployment)
- [Open Source, Free to Use, and Built with AI](#open-source-free-to-use-and-built-with-ai)
- [Contributing](#contributing)
- [Security](#security)
- [License](#license)
- [Legal Disclaimer and Limitation of Liability](#legal-disclaimer-and-limitation-of-liability)

---

## Project Status

**Current phase: Phase 1–3 core operations implemented, pre-production hardening.**

What exists today:

- [x] Product research and approved system design: [`docs/superpowers/specs/2026-12-16-libsys-design.md`](docs/superpowers/specs/2026-12-16-libsys-design.md).
- [x] MIT License.
- [x] Core ILS: catalog, patrons, circulation, fines, holds, OPAC, reports, Excel import/export, QR labels, notifications, seed data.
- [x] Catalog completeness: staff CRUD for bibliographic records/items, Excel import, ISBN API import (Google Books/Open Library), cover upload, MARC21 import/export, authority control.
- [x] Circulation completeness (W1): hold expiry/renewal lifecycle, holiday handling, manual fine adjustments, lost/damaged handling, and restriction/payment flows.
- [x] Hold and notification lifecycle (W2): hold cancellation/expiry, customizable notification templates, daily notification rate limit, and systemd timer units.
- [x] Search, facets, and audit log viewer (W4): PostgreSQL full-text/faceted OPAC with trigram fallback and staff audit trail page.
- [x] Digital e-books with in-library network access controls, private streaming, e-book lending quotas/licenses, and upload size limit.
- [x] OAI-PMH/Dublin Core endpoint for metadata harvesting (`/oai/`).
- [x] PWA/offline read-only OPAC, stock taking, acquisitions, serials, course reserves, ILL, ERM/eHoldings/eUsage, and SIP2 self-check server.
- [x] Reports/analytics dashboards, Excel/PDF export, scheduled exports with email and systemd timer.
- [x] i18n Indonesian (default) and English with flag dropdown language switcher; Swiss-minimal cyan UI design system.
- [x] Automated tests (447 regular tests + 4 E2E tests), production Docker Compose configuration, security hardening, and CI.
- [ ] Production security review and TLS termination configured for your institution.
- [ ] Remaining hardening items (see Roadmap).

Implementation plans live under `docs/superpowers/plans/`. The software is usable for development and internal evaluation; review security, backup/restore, e-book licensing, and privacy requirements before serving real users.

---

## Why LibSys

Many libraries operate with spreadsheets or legacy tools that do not cover modern needs. LibSys is built around a few core ideas:

1. **One integrated system.** Catalog, circulation, digital collections, and self-check share the same membership and catalog data.
2. **Correct rules first.** Loan policies and fines are data-driven and configurable by staff, not hardcoded across screens.
3. **Public access with strong privacy.** The OPAC is open to the public, while reading history is private by default and retained only with the patron's opt-in.
4. **On-premises and resilient.** The library keeps ownership of its data and can operate on a local network, even with intermittent internet access.
5. **Built for high-volume single-campus operation.** The design targets a large central library in one building without unnecessary multi-branch SaaS complexity.

Primary users:

- **Library visitors and patrons** — search the catalog, manage their loans, and read in-library e-books.
- **Librarians and catalogers** — manage bibliographic records, copies, authorities, and collections.
- **Circulation desk staff** — check items in and out, manage holds, fines, and patron accounts.
- **Administrators** — configure policies, roles, fine rules, networks, and system settings.

---

## Implemented Features

### Core ILS

| Area | Capabilities |
|---|---|
| **Catalog** | Bibliographic records and physical copies, staff CRUD, Excel import/export, ISBN API import, cover upload, MARC21 import/export, authority control (names/subjects), QR/barcode labels, stock taking |
| **Patrons** | Staff registration, membership categories, expiry dates, QR cards, import/export, member login (member number or email + password), manual restrictions with expiry/audit, fine settlement, private-by-default reading history with opt-in |
| **Circulation** | Checkout, check-in, renewal, idempotent scan endpoints, data-driven `LoanPolicy`, holidays, lost/damaged item handling, manual fines, `Payment` recording (manual settlement), blocking rules, fine settings page, anonymization on return |
| **Holds** | Title-level queue, shelf pickup window (`HOLD_SHELF_DAYS`), ready/expired/cancelled lifecycle, fulfillment at checkout, hold-ready notification |
| **OPAC** | Public search with facets (author, subject, year, item type), availability, detail pages with cover, PostgreSQL FTS with `pg_trgm` typo fallback, patron account area, PWA/offline read-only OPAC |
| **Search & audit** | Faceted OPAC, trigram fallback, staff audit log viewer (`/staf/audit-log/`) |
| **Reports** | Dashboard, collection/circulation/overdue/fines/member/popular/location/monthly/active-member reports, Excel/PDF export, scheduled reports (`ReportSchedule`) emailed via `run_scheduled_exports` |
| **Notifications** | Email templates, reminders (H-1), overdue, hold-ready, daily rate limit, delivery log page, optional WhatsApp gateway (`send_whatsapp_notifications`) |
| **Acquisitions** | Vendors, purchase orders with line items and totals, ordering, receiving, cancellation |
| **Serials** | Subscriptions, issue tracking, claims (`claim_serials`) |
| **Course reserves** | Staff course management with shorter loan periods, public `/reserve/` listing |
| **ILL** | Interlibrary loan request lifecycle: create, ship, receive, return, cancel |
| **ERM** | Electronic resources (e-book, database, e-journal, website), licenses with expiry window, monthly eUsage records (searches, downloads, record views), public `/erm/` listing |
| **SIP2 self-check** | TCP SIP2 server for self-check terminals: login `93`, checkout `11`, check-in `09`, renew `29`, patron status `63`, item status `17`; uses existing circulation domain rules |

### Digital library

- Staff upload and publish PDF/EPUB e-books (size limit `EBOOK_MAX_UPLOAD_BYTES`, default 20 MB).
- Private file storage — never served from a public URL; Nginx blocks `/private-media/`.
- Browser-based streaming viewer with download/print controls disabled and patron watermarking.
- Access restricted to authenticated patrons on computers inside configured library network CIDRs (**Staf → Jaringan**).
- E-book lending with license/parallel-copy quotas, loan duration, borrow/return, and license management.

### Platform, UI, and integration

- **OAI-PMH:** `/oai/` serves Dublin Core metadata from the public catalog.
- **PWA/offline OPAC:** `/manifest.webmanifest`, `/sw.js`, `/offline/`.
- **UI design system:** Swiss minimalism with cyan palette (`static/css/app.css`), shared tokens/components, flag-based language dropdown.
- **i18n:** Indonesian and English (`LANGUAGES` `id`/`en`, default `id`), `LocaleMiddleware`, translations in `locale/*/LC_MESSAGES/django.po`/`.mo`, `/i18n/setlang/` (`set_language`).
- **Health check:** `/healthz/` verifies application and database connectivity.

---

## Out of Scope and Removed Features

Explicitly **not part of the current implementation** (unless separately commissioned and scoped):

- **Removed:** kiosk/PC control, kiosk agent, PC booking/waitlist, and the `Petugas Kiosk` role. Current roles: Admin, Pustakawan, Petugas Sirkulasi, Anggota.
- **SSO** via OIDC/SAML/LDAP.
- **Multi-location branches and transit** (future schema readiness only).
- **Online payment gateway** — payments are recorded manually by staff via `Payment`.
- **Phase 4 national program features** (legal deposit, national bibliography, ISBN/ISSN/ISMN agency workflows, union catalog, digital preservation, web archiving) — these require a separate mandate.

---

## Technology Stack

LibSys deliberately favors mature, boring, well-supported tools that are easy to operate on-premises.

| Layer | Choice | Notes |
|---|---|---|
| Language | **Python 3.13** (3.12+ compatible) | Strong library ecosystem |
| Backend framework | **Django 5.2** | Built-in auth, permissions, admin, migrations, ORM, i18n |
| Database | **PostgreSQL 16** | Transactions, constraints, partial indexes, full-text search, `pg_trgm` |
| UI | **Django Templates + HTMX + Alpine.js + CSS design system** | Server-rendered, lightweight; Swiss minimal cyan palette |
| Staff backoffice | **Customized Django Admin + dedicated staff screens** | Fast CRUD coverage; custom circulation and fine settings screens |
| Search | **PostgreSQL FTS + trigram** | Meilisearch/Typesense deferred until measurements justify them |
| Background work | **Management commands + systemd timers** | Celery/Redis deferred until actually needed |
| E-book viewer | **pdf.js / epub.js in browser** | Private file streaming; no public download endpoint |
| File storage | **Private local volume** (`private_media`) | Never publicly served |
| Deployment | **Docker Compose: Gunicorn + Nginx + PostgreSQL** | On-premises, local data ownership |
| Key libraries | **openpyxl, qrcode, reportlab, Pillow, gunicorn, sentry-sdk (optional)** | Excel, QR, PDF, images, WSGI, error monitoring |
| Tests and quality | **pytest, pytest-django, factory_boy, Hypothesis, Playwright, ruff, pyright** | Unit, property-based, E2E, lint; type checking setup in progress |
| Primary UI language | **Bahasa Indonesia** (English available) | i18n via `locale/` |

---

## Architecture

LibSys is a **modular monolith**: one Django application with clear module boundaries rather than microservices or Kubernetes.

### Django Modules

| Module | Responsibility |
|---|---|
| `catalog` | Bibliographic records, copies/items, catalog search, MARC21, authority, ISBN import, covers, stock taking, import/export |
| `patrons` | Patron records, categories, membership, cards, restrictions, privacy preferences |
| `circulation` | Loans, holds, fines, payments, loan policies, holiday calendar |
| `digital` | E-books, allowed networks, streaming viewer, lending licenses/loans |
| `acquisitions` | Vendors, purchase orders, and receiving |
| `serials` | Serial subscriptions, issue tracking, claims |
| `reserves` | Course reserves with shorter loan periods |
| `ill` | Interlibrary loan requests |
| `erm` | Electronic resources, licenses, eUsage records |
| `sip2` | SIP2 self-check protocol and TCP server |
| `notifications` | Email/WhatsApp templates, scheduled messages, delivery logs |
| `reports` | Aggregate queries, Excel/PDF exports, scheduled reports |
| `oai` | OAI-PMH Dublin Core endpoint |
| `core` | Audit log, RBAC, system settings, staff login, PWA endpoints, health check |

### Key Design Principles

- **Bibliographic record ≠ item.** A title's metadata is separate from each physical copy (barcode, location, condition, status).
- **Policies are data.** Loan rules and fine calculations come from configurable policies, not scattered hardcoded logic.
- **Idempotent scan operations.** Checkout/check-in accept idempotency keys; duplicate scans do not alter state.
- **Time handling.** Store UTC; display `Asia/Jakarta`; due dates account for the library holiday calendar.
- **Money handling.** Store integers in cents (rupiah), never floating point.
- **Audit trail.** Critical staff actions and data changes are recorded in an audit log.
- **Granular RBAC.** Roles include Admin, Pustakawan, Petugas Sirkulasi, and Anggota, with explicit permissions such as `can_adjust_fines`.
- **Privacy by default.** Reading history is not exposed unless the patron opts in; staff only see active loans and outstanding obligations.

### Core Workflows

1. **Checkout** — validate active patron, lendable item, restrictions, and configured blocking rules (unpaid fine threshold or overdue-item limit), compute due date from policy + holidays, record loan.
2. **Check-in** — close loan, calculate late fine, activate next hold if any, handle lost/damaged status, and anonymize patron linkage for non-opt-in patrons when there is no unpaid fine.
3. **Fine calculation** — `min(cap, max(0, overdue_days - grace_days) × daily_rate × multiplier)`, configured by staff through the fine settings page; staff can add manual fines and record payments.
4. **Holds** — title-level queue, shelf pickup window, notification, fulfillment at checkout, expiry job.
5. **Renewal** — check renewal limit, active holds, overdue status, and restrictions.
6. **E-book access** — authenticated patron from a trusted in-library network opens a short-lived streamed viewer session, with download/print disabled and a visible patron watermark; lending licenses enforce quota and duration.
7. **Patron registration** — staff creates the account, sets initial credentials/activation, assigns category and expiry, and issues a QR card.
8. **Notifications** — scheduled jobs generate reminders (H-1), overdue notices, and hold-ready notices using templates and rate limits; optional WhatsApp channel.

See the [approved design document](docs/superpowers/specs/2026-12-16-libsys-design.md) for data models, scope boundaries, non-functional requirements, and testing strategy.

---

## Documentation

- **System design:** [`docs/superpowers/specs/2026-12-16-libsys-design.md`](docs/superpowers/specs/2026-12-16-libsys-design.md)
- **Implementation plans:** [`docs/superpowers/plans/`](docs/superpowers/plans/) — historical plans for each workstream (core ILS, digital library, e-book lending, OAI-PMH, PWA OPAC, stock taking, operations, circulation/hold completeness, search/audit, catalog completeness, ISBN, MARC, acquisitions, serials, reserves, ILL, ERM, SIP2, WhatsApp, i18n, advanced reports, ops validation).
- **Restore drill runbook:** [`scripts/restore_drill.md`](scripts/restore_drill.md)
- **License:** [`LICENSE`](LICENSE) (MIT)

---

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| Research & Design | Feature research, stack selection, approved specification | Complete |
| Core ILS MVP | Core modules, catalog, patrons, circulation, OPAC, reports, exports | Implemented |
| Digital Library | E-book streaming access control and lending licenses | Implemented |
| Operations & Deployment | Notifications, reports, backups, Docker Compose, monitoring, load test, restore drill | Implemented |
| Phase 2 | OAI-PMH, stock taking, PWA, advanced reports, serials, reserves, ILL | Implemented |
| Phase 3 (non-SSO) | Acquisitions, MARC21/authority, SIP2 self-check, ERM/eHoldings/eUsage, i18n | Implemented |
| Hardening | Type checking setup (Pyright), production security review, TLS per institution | In progress |
| Out of scope | SSO (OIDC/SAML/LDAP), multi-location/transit, online payment gateway | Not planned |
| Phase 4 | National program features (only if separately commissioned) | Not scoped |

---

## Installation and Deployment

### Local development

Requirements: Python 3.12+ (3.13 recommended), Docker (for PostgreSQL), and `make` (or run the underlying commands manually).

```bash
make setup        # create .venv (Python 3.13 via uv if available) and install requirements-dev.txt
make db-up        # start PostgreSQL 16 via Docker Compose
make migrate      # run migrations
make roles        # create/update staff role groups
make seed         # optional demo data (idempotent; runs migrate + roles + seed_demo)
make run          # setup + db-up + migrate + roles, then http://localhost:8000
```

Useful commands:

```bash
make test         # pytest (regular suite)
make e2e          # Playwright smoke tests (Chrome channel required)
make lint         # ruff check .
make check        # Django system check
make superuser    # create Django superuser
make db-down      # stop PostgreSQL container
```

Development `make` targets run with `DEBUG=1` and a local PostgreSQL container. Copy `.env.example` to `.env` for the documented environment defaults; never use development defaults in production.

### Tests, E2E, and load smoke test

- **Regular suite:** `make test` runs `pytest -q` against PostgreSQL. Baseline: **447 regular tests**; the suite is warning-free under `-W error::DeprecationWarning`.
- **E2E:** `make e2e` runs `pytest tests/e2e -m e2e -q` (4 tests) using Playwright (`playwright` dev dependency) with system Chrome (`channel="chrome"`, headless). Screenshots of failures are written to `playwright/screenshots/`. Install dev dependencies with `make setup` (or `pip install -r requirements-dev.txt`); Chrome must be installed.
- **Load smoke test:** `scripts/load_test.py` (stdlib only) sends parallel GET requests and reports latency/failures:
  ```bash
  make load-test BASE_URL=http://127.0.0.1:8000 LOAD_REQUESTS=20 LOAD_CONCURRENCY=4
  # or directly:
  .venv/bin/python scripts/load_test.py --base-url http://127.0.0.1:8000 --path /katalog/ --requests 20 --concurrency 4
  ```
- **CI:** `.github/workflows/ci.yml` runs `ruff check .`, `python manage.py check`, `python manage.py makemigrations --check --dry-run`, and `pytest -q` against PostgreSQL 16 on pushes and pull requests. Pyright type checking configuration is being added (in progress); it is not yet a verified blocking CI step.

### Production (Docker Compose)

The production stack is **Nginx → Gunicorn → Django** with **PostgreSQL** and private persistent volumes for static files and e-books. Nginx serves static files, proxies application requests to `web:8000`, forwards `X-Real-IP`/`X-Forwarded-For`/`X-Forwarded-Proto`, and explicitly blocks `/private-media/` (e-book files are only streamed through authenticated Django views). Nginx also denies `/staf/` and `/admin/` for clients outside internal networks (localhost, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16), rate-limits login endpoints, and adds security headers/HSTS. There are no `/api/` or kiosk routes.

1. Copy the production environment template and set **strong, unique secrets**:

   ```bash
   cp .env.prod.example .env.prod
   # edit .env.prod: SECRET_KEY, POSTGRES_PASSWORD, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, SMTP
   chmod 600 .env.prod
   ```

   `.env.prod` is git-ignored and must never be committed. Set `DEBUG=0`, a unique `SECRET_KEY` of at least 50 characters (the application refuses to start in production with a missing, short, or placeholder secret), real `ALLOWED_HOSTS`, and matching `CSRF_TRUSTED_ORIGINS`.

   **TLS requirement:** the bundled Nginx listens on HTTP port 80 only, so the production stack **must** run behind a TLS-terminating reverse proxy (HTTPS) for any public exposure. The template sets `TRUST_PROXY_SSL=1`, `SESSION_COOKIE_SECURE=1`, and `CSRF_COOKIE_SECURE=1`; an external TLS proxy must forward `X-Forwarded-Proto` and `X-Forwarded-For`/`X-Real-IP`, and its address must be included in `TRUSTED_PROXY_CIDRS`. The bundled Docker network uses subnet `172.28.0.0/16` (`TRUSTED_PROXY_CIDRS=172.28.0.0/16` trusts the bundled Nginx). Configure in-library e-book CIDRs under **Staf → Jaringan** with real client LAN ranges, and never overlap them with the Docker or TLS-proxy subnet — otherwise client IP detection can be bypassed or deny legitimate readers.

2. Start the stack:

   ```bash
   make prod-up      # docker compose -f docker-compose.prod.yml --env-file .env.prod up -d --build
   ```

   The `web` service runs migrations, `collectstatic`, then Gunicorn (`exec`, configurable with `GUNICORN_WORKERS`/`GUNICORN_THREADS`/`GUNICORN_TIMEOUT`). Check `/healthz/` once the stack is ready — it verifies application and database connectivity. Nginx resolves `web` dynamically via Docker DNS; after rebuilding `web`, Nginx reconnects automatically, though restarting Nginx is safe if needed.

3. Backups: run `make backup` (or `scripts/backup_db.sh` from cron/systemd timer). It runs `pg_dump` inside the `db` container, writes a permissions-restricted (`600`) gzip file to `backups/` (directory `700`), verifies the archive with `gzip -t`, and keeps `RETENTION_DAYS` (default 14) days. The script never sources `.env.prod` as shell code, so strong passwords with special characters are safe.

   Restore (destructive — overwrites the target database; always take a backup first, and only run manually as an authorized operator):

   ```bash
   scripts/restore_db.sh backups/libsys-YYYYMMDD-HHMMSS.sql.gz
   ```

   The restore script verifies the gzip archive, asks for explicit confirmation (type `YA`), then streams the dump into `psql` with `ON_ERROR_STOP=1`. Follow the full monthly runbook in [`scripts/restore_drill.md`](scripts/restore_drill.md) — it restores only to a disposable database/stack (`libsys_restore_drill`, project `libsys_drill`) and never against production data.

4. Stop the stack with `make prod-down`. Logs and container health can be inspected with `docker compose -f docker-compose.prod.yml logs`.

5. Before go-live: configure the in-library network CIDRs under **Staf → Jaringan** (otherwise e-book access is denied by default), configure SMTP/email environment variables, run a backup/restore drill, review the e-book licensing terms, and complete an institutional security/privacy review. The bundled Compose file is an on-prem baseline, not a substitute for your organization's operational controls.

### Scheduled jobs, OAI-PMH, and runtime settings

- **systemd timers:** example units live in `deploy/` — `libsys-notifications.timer`/`.service` (`send_notifications`, hourly), `libsys-expire-holds.timer`/`.service` (`expire_holds`, daily), and `libsys-reports.timer`/`.service` (`run_scheduled_exports`, daily). Install them on the host with `systemctl enable --now` and adjust paths/user to your deployment.
- **Other management commands:** `send_whatsapp_notifications`, `claim_serials`, and `sip2_server --host 127.0.0.1 --port 6001` (add `--check` to validate configuration without serving).
- **OAI-PMH:** set `OAI_REPOSITORY_NAME`, `OAI_ADMIN_EMAIL`, and `OAI_PAGE_SIZE` in `.env`/`.env.prod` (or the shell environment). The endpoint is `/oai/` and serves Dublin Core metadata from the public catalog.
- **Notifications:** `NOTIFICATION_DAILY_LIMIT` caps sends per recipient+kind per day (`0` disables the cap).
- **WhatsApp (optional):** set `WHATSAPP_API_URL` (gateway endpoint) and `WHATSAPP_API_TOKEN` (optional bearer token); when the URL is empty, WhatsApp sending is skipped. Numbers are normalized to Indonesian `628...` format.
- **SIP2 credentials:** `SIP2_LOGIN_USER` (default `sip2`) and `SIP2_LOGIN_PASSWORD` (default `sip2pass`); override both outside development.
- **e-Book and hold limits:** `EBOOK_MAX_UPLOAD_BYTES` (default `20971520` = 20 MB) and `HOLD_SHELF_DAYS` (default `3`).
- **Logging and login rate limit:** `LOG_LEVEL` accepts `DEBUG`, `INFO` (default), `WARNING`, `ERROR`, or `CRITICAL`; logs are written to console as `timestamp LEVEL logger message`. `LOGIN_RATE_LIMIT_ATTEMPTS` (default `20` per 300 seconds) controls Django-side failed-login throttling per IP+path in addition to the Nginx `limit_req` rule.
- **Monitoring (optional):** `SENTRY_DSN` (empty disables Sentry), `SENTRY_ENVIRONMENT` (default `development`), `SENTRY_TRACES_SAMPLE_RATE` (default `0.0`); invalid values fail safe to disabled/`0.0`.
- **Local examples:** `.env.example` documents the development defaults; `.env.prod.example` is the safe production template.

### Environment variables

All variables are read from the process environment (or `.env.prod` for Docker Compose); secrets must never be committed.

| Variable | Default | Purpose |
|---|---|---|
| `DEBUG` | `0` | `1` enables development mode |
| `SECRET_KEY` | dev-only in `DEBUG=1`; required in production | Must be ≥50 chars, non-placeholder when `DEBUG=0` |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated allowed hosts |
| `CSRF_TRUSTED_ORIGINS` | empty | Comma-separated trusted HTTPS origins |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | `libsys` / `libsys` / `libsys` | Database connection |
| `POSTGRES_HOST` / `POSTGRES_PORT` | `localhost` / `5432` | Database host/port (`db` in Compose) |
| `TRUSTED_PROXY_CIDRS` | `127.0.0.1/32,::1/128` | Trusted proxy ranges for client IP detection |
| `TRUST_PROXY_SSL` | `0` | Trust `X-Forwarded-Proto: https` |
| `SESSION_COOKIE_SECURE` / `CSRF_COOKIE_SECURE` | `0` | Secure cookie flags |
| `SECURE_SSL_REDIRECT` | `0` | Force HTTPS redirect |
| `LOG_LEVEL` | `INFO` | `DEBUG`/`INFO`/`WARNING`/`ERROR`/`CRITICAL` |
| `LOGIN_RATE_LIMIT_ATTEMPTS` | `20` | Failed logins per IP+path in 300 s before HTTP 429 |
| `NOTIFICATION_DAILY_LIMIT` | `0` | Daily sends per recipient+kind (`0` = unlimited) |
| `HOLD_SHELF_DAYS` | `3` | Days a ready hold stays on the pickup shelf |
| `EBOOK_MAX_UPLOAD_BYTES` | `20971520` | Maximum e-book upload size (20 MB) |
| `DEFAULT_FROM_EMAIL` | `libsys@localhost` | Default sender address |
| `EMAIL_BACKEND` | `django.core.mail.backends.console.EmailBackend` | SMTP backend in production |
| `EMAIL_HOST` / `EMAIL_PORT` | `localhost` / `25` | SMTP server |
| `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | empty | SMTP credentials |
| `EMAIL_USE_TLS` / `EMAIL_USE_SSL` | `0` | SMTP TLS/SSL flags |
| `OAI_REPOSITORY_NAME` / `OAI_ADMIN_EMAIL` / `OAI_PAGE_SIZE` | `LibSys Library` / `admin@example.org` / `50` | OAI-PMH identity and page size |
| `SENTRY_DSN` / `SENTRY_ENVIRONMENT` / `SENTRY_TRACES_SAMPLE_RATE` | empty / `development` / `0.0` | Optional error monitoring |
| `WHATSAPP_API_URL` / `WHATSAPP_API_TOKEN` | empty | Optional WhatsApp gateway |
| `SIP2_LOGIN_USER` / `SIP2_LOGIN_PASSWORD` | `sip2` / `sip2pass` | SIP2 terminal login (override outside dev) |
| `GUNICORN_WORKERS` / `GUNICORN_THREADS` / `GUNICORN_TIMEOUT` | `3` / `4` / `120` | Gunicorn worker settings in Compose |
| `ENV_FILE` / `COMPOSE_FILE` / `BACKUP_DIR` / `RETENTION_DAYS` | `.env.prod` / `docker-compose.prod.yml` / `backups` / `14` | Backup/restore script settings |
| `BASE_URL` / `LOAD_REQUESTS` / `LOAD_CONCURRENCY` | `http://127.0.0.1:8000` / `20` / `4` | `make load-test` settings |

---

## Open Source, Free to Use, and Built with AI

LibSys is an **open-source project released under the MIT License**. Anyone may use, copy, modify, merge, publish, distribute, sublicense, and sell copies of the software, subject to the license terms. It is intended to be free to use, self-host, and adapt — including by libraries with limited budgets.

The project is **built with AI assistance**. Code, documentation, architecture notes, and tests may be generated or drafted with the help of AI tools and reviewed by human contributors. AI assistance makes the project faster to develop, but it does not guarantee correctness, security, legal compliance, or fitness for any particular purpose. Every deployment should be independently reviewed, tested, and maintained by the operator.

What this means in practice:

- You are free to use and modify LibSys at no charge under the MIT License.
- You are responsible for how you deploy, configure, and operate it.
- If you need legal, regulatory, privacy, copyright, or compliance advice for your library, consult qualified professionals in your jurisdiction.

---

## Contributing

Contributions are welcome.

General expectations:

- Open an issue to discuss significant changes before submitting large pull requests.
- Follow the project's design documents and keep changes small, focused, and tested.
- Include automated tests for non-trivial logic, especially circulation rules, fines, privacy, access control, and money handling.
- Do not commit secrets, real patron data, production credentials, or personal data.
- Keep user-facing text accessible and translated (Indonesian and English).
- Respect the privacy-by-default design: reading history must not be exposed without opt-in.
- Keep code comments in Indonesian consistent with the existing codebase style.

---

## Security

Security issues should be reported responsibly. Do not publish exploit details, credentials, or sensitive data in a public issue. Until a private security contact is formally published, use the repository's private maintainer contact channels where available.

Built-in hardening in the application:

- **Security headers** (`core.middleware.SecurityHeadersMiddleware`): defaults for `Content-Security-Policy` (`default-src 'self'`, `script-src 'self'`, `style-src 'self' 'unsafe-inline'`, `img-src 'self' data:`, `frame-src 'self'`, `frame-ancestors 'self'`, `object-src 'none'`, `base-uri 'self'`), `X-Content-Type-Options: nosniff`, and `Referrer-Policy: strict-origin-when-cross-origin`. Existing per-view headers (such as the e-book stream CSP) are preserved. Nginx adds equivalent headers plus HSTS at the edge.
- **Login rate limiting** (`core.middleware.LoginRateLimitMiddleware`): failed POST logins on `/masuk/`, `/staf/login/`, and `/admin/login/` are counted per client IP + path in Django cache (300-second window); reaching `LOGIN_RATE_LIMIT_ATTEMPTS` (default 20) returns HTTP 429 with an Indonesian message, and a successful login (302) clears the counter. Nginx `limit_req_zone login_limit` provides a second layer.
- **Internal network restriction** (`deploy/nginx.conf`): `/staf/` and `/admin/` return 403 for clients outside private/internal networks; `/private-media/` always returns 404.
- **Password validators**: Django `MinimumLengthValidator` (minimum 8 characters), `CommonPasswordValidator`, and `NumericPasswordValidator` are enabled.
- **Structured logging**: console logging configured with timestamp, level, logger name, and message; level controlled by `LOG_LEVEL` (default `INFO`, invalid values fail startup).
- **Secrets and cookies**: production refuses empty/short/placeholder `SECRET_KEY`; TLS proxy, secure cookies, CSRF trusted origins, and trusted proxy CIDRs are environment-driven as documented above.
- **E-book protection**: private storage only, no public download endpoint, authenticated library-network streaming, and private no-store responses.
- **Login throttling caveat**: the Django cache is per-process (`LocMemCache`); with multiple Gunicorn workers use Nginx rate limiting as the primary global throttle or configure a shared cache backend later.

Never test against production data or real patron records. Use local, anonymized test fixtures only.

---

## License

LibSys is licensed under the **MIT License**. See [`LICENSE`](LICENSE) for the full text.

---

## Legal Disclaimer and Limitation of Liability

**Please read this section carefully before using LibSys.**

LibSys is provided by its authors, maintainers, and contributors on an **"AS IS"** and **"AS AVAILABLE"** basis, **without warranties of any kind**, whether express, implied, or statutory, including but not limited to warranties of merchantability, fitness for a particular purpose, title, non-infringement, accuracy, completeness, security, or uninterrupted operation.

To the maximum extent permitted by applicable law, the authors, maintainers, contributors, and copyright holders of LibSys shall **not be liable** for any claim, damages, losses, liabilities, costs, or expenses — whether direct, indirect, incidental, special, consequential, exemplary, or punitive — arising from or in connection with:

- use, misuse, inability to use, or reliance on LibSys or its documentation;
- errors, omissions, bugs, defects, or AI-generated inaccuracies in the software or documentation;
- data loss, corruption, unauthorized access, service interruption, or security incidents;
- failure of the software to comply with any law, regulation, standard, policy, or contractual obligation;
- library operations, circulation decisions, fine assessments, blocking decisions, patron disputes, or financial records;
- copyright, licensing, or intellectual property issues related to catalog records, metadata, imported data, e-books, digital files, or other content uploaded or managed by users;
- personal data protection, privacy, retention, or disclosure obligations;
- content available through public computers or internet browsing sessions;
- access controls, e-book restrictions, watermarking, or technical protection measures, which can be bypassed and are not guaranteed to prevent copying or misuse;
- procurement, deployment, configuration, integration, or maintenance performed by the library or any third party; or
- any other use of the software.

**LibSys is not a legal service and does not provide legal, compliance, privacy, tax, or regulatory advice.** The project's scope is technical software development only. Libraries, operators, and users are solely responsible for:

- determining whether their use complies with applicable laws and regulations, including library and archive laws, copyright and licensing rules, personal data protection laws, child and visitor protection rules, accessibility requirements, records-retention rules, and e-book/digital-content licensing terms;
- obtaining any permits, licenses, consents, and approvals required for their operations;
- publishing their own privacy notices, terms of use, and policies for patrons and visitors;
- securing their servers, networks, backups, credentials, e-book files, and patron data;
- supervising public computer usage and enforcing their institution's acceptable-use policies; and
- consulting qualified legal counsel or other professionals for their specific circumstances.

The MIT License contains the binding warranty disclaimer and limitation of liability for this project. This README's disclaimer explains the project's intent and does not replace or modify the license. Nothing in this README creates a partnership, joint venture, fiduciary relationship, or assumption of legal responsibility by the project's authors or contributors for any library's operations or compliance obligations.

If any provision of this disclaimer is held unenforceable in a particular jurisdiction, the remaining provisions shall remain in effect to the fullest extent permitted by law.

By using, copying, modifying, or distributing LibSys, you acknowledge that you have read and understood the license and this disclaimer.

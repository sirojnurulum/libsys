# LibSys

**LibSys** is a free and open-source Integrated Library System (ILS) for a central, national-scale public library operating from a single location.

It brings three systems together in one modular platform:

- **Library management (ILS)** — catalog, copies, membership, circulation, fines, holds, reports, and public OPAC.
- **Digital library** — in-library e-book reading with access controls, no public download endpoints, and patron watermarking.
- **Public computer management** — a staff dashboard and lightweight kiosk agent to manage visitor sessions on library workstations.

LibSys is designed to run **on-premises** on a local server inside the library building, using a Docker Compose deployment, with no mandatory cloud dependency.

> **Project status: working implementation in active hardening (pre-production).**
> Core ILS, digital library, kiosk management, OAI-PMH, PWA offline OPAC, circulation completeness, hold/notification lifecycle, and search/audit trail are implemented and covered by automated tests (`pytest`, 251+ tests). Security hardening, CI, and production deployment configuration are in place. Review security, backup/restore, e-book licensing, and privacy requirements before serving real users.

---

## Table of Contents

- [Project Status](#project-status)
- [Why LibSys](#why-libsys)
- [Planned Features](#planned-features)
- [Technology Stack](#technology-stack)
- [Architecture](#architecture)
- [Design Documentation](#design-documentation)
- [Roadmap](#roadmap)
- [Installation and Deployment](#installation-and-deployment)
- [Open Source, Free to Use, and Built with AI](#open-source-free-to-use-and-built-with-ai)
- [Contributing](#contributing)
- [Security](#security)
- [License](#license)
- [Legal Disclaimer and Limitation of Liability](#legal-disclaimer-and-limitation-of-liability)

---

## Project Status

**Current phase: Phase 1 core operations implemented in development (pre-production hardening).**

What exists today:

- [x] Product research and feature benchmarking against established ILS platforms.
- [x] Approved system design: [`docs/superpowers/specs/2026-12-16-libsys-design.md`](docs/superpowers/specs/2026-12-16-libsys-design.md).
- [x] MIT License.
- [x] Core ILS: catalog, patrons, circulation, fines, holds, OPAC, reports, Excel import/export, QR labels, notifications, seed data.
- [x] Circulation completeness (W1): hold expiry/renewal lifecycle, holiday handling, manual fine adjustments, and restriction/payment flows.
- [x] Hold and notification lifecycle (W2): hold cancellation/expiry, customizable notification templates, daily notification rate limit, and systemd timer units.
- [x] Search, facets, and audit log viewer (W4): PostgreSQL full-text/faceted OPAC and staff audit trail page.
- [x] Digital e-books with in-library network access controls, private streaming, and e-book lending quotas.
- [x] Kiosk management (workstations, sessions, policies, booking, agent, command audit) — kiosk agent needs OS-level operational setup per deployment.
- [x] OAI-PMH/Dublin Core endpoint for metadata harvesting.
- [x] PWA/offline read-only OPAC, stock taking, and PC booking.
- [x] Automated tests (`pytest`, 251+ tests), production Docker Compose configuration, security hardening, and CI.
- [ ] Production security review and TLS termination configured for your institution.
- [ ] Remaining Phase 3 roadmap items (see Roadmap).

Implementation specifications and plans live under `docs/superpowers/`. The software is usable for development and internal evaluation; review security, backup/restore, e-book licensing, and privacy requirements before serving real users.

---

## Why LibSys

Many libraries operate with spreadsheets, disconnected spreadsheets, or legacy tools that do not cover modern needs. LibSys is designed around a few core ideas:

1. **One integrated system.** Catalog, circulation, digital collections, and visitor computers share the same membership and catalog data.
2. **Correct rules first.** Loan policies and fines are data-driven and configurable by staff, not hardcoded across screens.
3. **Public access with strong privacy.** The OPAC is open to the public, while reading history is private by default and retained only with the patron's opt-in.
4. **On-premises and resilient.** The library keeps ownership of its data and can operate on a local network, even with intermittent internet access.
5. **Built for high-volume single-campus operation.** The design targets a large central library in one building without unnecessary multi-branch SaaS complexity.

Primary users:

- **Library visitors and patrons** — search the catalog, manage their loans, and read in-library e-books.
- **Librarians and catalogers** — manage bibliographic records, copies, and collections.
- **Circulation desk staff** — check items in and out, manage holds, fines, and patron accounts.
- **Kiosk/IT staff** — monitor and control public computers from one dashboard.
- **Administrators** — configure policies, roles, fine rules, and system settings.

---

## Planned Features

The full product is delivered in phases, starting from a correct core rather than many half-built modules.

### Phase 1 — Foundation (MVP)

- **Catalog and copies**
  - Bibliographic records with title, author, publisher, year, language, ISBN, subjects, DDC, summary, and cover.
  - Physical copies with unique barcode, item type, location, condition, status, and optional replacement price.
  - Excel import/export and PostgreSQL full-text search.
- **Membership**
  - Patrons registered by staff (no self-registration in Phase 1).
  - Membership categories, expiry dates, QR cards, and member login using member number or email + password.
  - Private-by-default reading history with explicit opt-in.
- **Circulation**
  - Checkout, check-in, renewal, holds/reservation queues, and holiday calendar.
  - Idempotent scan endpoints so duplicate scans do not create duplicate transactions.
  - Data-driven `LoanPolicy` per patron category and item type.
  - **Staff fine settings page** for daily fine rate, multiplier, grace period, maximum fine cap, blocking thresholds, overdue-item limits, and default replacement price.
  - Manual patron restrictions with reason, staff actor, expiry date, and audit trail.
  - Current-staff-only visibility of active loans and outstanding obligations.
  - Privacy anonymization: when a patron has not opted in and a returned loan has no unpaid fine, the loan's link to the patron is removed while preserving aggregate statistics.
- **Public OPAC and patron account**
  - Public search with facets, availability, and catalog detail pages.
  - Patron account area to view active loans, renew, reserve, and view personal history only when opted in.
- **Digital library**
  - Staff upload and publish PDF/EPUB e-books.
  - Private file storage — never served from a public URL.
  - Browser-based streaming viewer with download/print controls disabled and patron watermarking.
  - Access restricted to authenticated patrons on computers inside the library network (trusted CIDR ranges).
- **Kiosk workstation management**
  - Register public PCs and monitor online/offline status.
  - Visitor sessions with time limits using QR/member login or staff-created guest sessions.
  - Lock/unlock, restart, log off, and shut down commands from the staff dashboard.
  - Visual floor/location map of workstations.
  - Python kiosk agent for Windows and Linux that enforces local session timeout when the server is temporarily unreachable.
- **Operations**
  - Basic reports: circulation, collection, membership, overdue, fines, popular titles, with Excel/PDF export.
  - Email notifications (scheduled reminders, overdue, hold-ready); optional WhatsApp gateway.
  - Docker Compose deployment, database backups, structured logging, and error tracking.

### Phase 2 — Depth

- PC booking and queues, session extensions with daily quotas, browsing modes (restricted/whitelist vs. general), and print quotas.
- E-book lending with parallel-copy quotas, loan duration, and watermarking.
- OAI-PMH/Dublin Core endpoint for a simple repository.
- Stock taking with barcode scanners, ISBN lookup from Google Books/Open Library, printed barcode/QR labels.
- PWA/offline read-only OPAC, advanced reports, scheduled exports, dashboards.
- Optional online fine payment via hosted payment page.

### Phase 3 — Advanced ILS Parity

- Acquisitions (vendors, budgets, purchase orders, receiving, invoices) and serials (subscriptions, check-in, claims).
- Authority control, MARC21 import/export, Z39.50/SRU copy cataloging.
- Interlibrary loan/resource sharing and course reserves where relevant.
- SSO via OIDC/SAML/LDAP, SIP2/self-check kiosks, ERM/eHoldings/eUsage (COUNTER).
- Multi-location branches and transit (future schema readiness).

### Phase 4 — National Program Features (separate decision required)

- Legal deposit, national bibliography, ISBN/ISSN/ISMN agency workflows, union catalog, digital preservation, and web archiving.

These are not part of the current implementation unless separately commissioned and scoped.

---

## Technology Stack

LibSys deliberately favors mature, boring, well-supported tools that are easy to operate on-premises.

| Layer | Choice | Notes |
|---|---|---|
| Language | **Python 3.12+** | Widely available, strong library ecosystem |
| Backend framework | **Django LTS** | Built-in auth, permissions, admin, migrations, ORM |
| Database | **PostgreSQL** | Transactions, constraints, partial indexes, full-text search, `pg_trgm` |
| UI | **Django Templates + HTMX + Alpine.js + Tailwind CSS** | Server-rendered, lightweight, no SPA build required for core workflows |
| Staff backoffice | **Customized Django Admin + dedicated staff screens** | Fast coverage for CRUD; custom circulation, fine settings, and kiosk dashboards |
| Search | **PostgreSQL FTS + trigram** | Meilisearch/Typesense deferred until measurements justify them |
| Background work | **Management commands + cron/systemd timers** | Celery/Redis deferred until actually needed |
| E-book viewer | **pdf.js / epub.js in browser** | Private file streaming; no public download endpoint |
| File storage | **Local disk or S3-compatible storage** | Private by default |
| Kiosk control | **Python agent (Windows service / Linux daemon) + web dashboard** | Device token authentication over LAN |
| Deployment | **Docker Compose: Gunicorn + Nginx + PostgreSQL** | On-premises, local data ownership |
| Tests and quality | **pytest, pytest-django, factory_boy, Hypothesis, Playwright, ruff, pyright/mypy** | Unit, property-based, E2E, lint, and type checks |
| Primary UI language | **Bahasa Indonesia** | i18n-ready |

---

## Architecture

LibSys is a **modular monolith**: one Django application with clear module boundaries rather than microservices or Kubernetes.

### Django Modules

| Module | Responsibility |
|---|---|
| `catalog` | Bibliographic records, copies/items, catalog search, import/export |
| `patrons` | Patron records, categories, membership, cards, privacy preferences |
| `circulation` | Loans, holds, fines, payments, loan policies, holiday calendar |
| `digital` | E-books, digital collection access, streaming viewer, future lending |
| `kiosk` | Workstations, kiosk policies, visitor sessions, agent commands, floor map |
| `notifications` | Email/WhatsApp templates, scheduled messages, delivery logs |
| `reports` | Aggregate queries, Excel/PDF exports, scheduled reports |
| `core` | Audit log, RBAC, system settings, shared job runner utilities |

### Key Design Principles

- **Bibliographic record ≠ item.** A title's metadata is separate from each physical copy (barcode, location, condition, status).
- **Policies are data.** Loan rules and fine calculations come from configurable policies, not scattered hardcoded logic.
- **Idempotent scan operations.** Checkout/check-in accept idempotency keys; duplicate scans do not alter state.
- **Time handling.** Store UTC; display `Asia/Jakarta`; due dates account for the library holiday calendar.
- **Money handling.** Store integers in cents (rupiah), never floating point.
- **Audit trail.** Critical staff actions and data changes are recorded in an audit log.
- **Granular RBAC.** Roles include Admin, Librarian, Circulation Staff, Kiosk Staff, and Patron, with explicit permissions such as `can_adjust_fines`.
- **Kiosk separation.** Kiosk agents authenticate per device over the LAN; the public web tier is not the kiosk control plane.
- **Privacy by default.** Reading history is not exposed unless the patron opts in; staff only see active loans and outstanding obligations.

### Core Workflows

1. **Checkout** — validate active patron, lendable item, restrictions, and configured blocking rules (unpaid fine threshold or overdue-item limit), compute due date from policy + holidays, record loan, return quickly.
2. **Check-in** — close loan, calculate late fine, activate next hold if any, handle lost/damaged status, and anonymize patron linkage for non-opt-in patrons when there is no unpaid fine.
3. **Fine calculation** — `min(cap, max(0, overdue_days - grace_days) × daily_rate × multiplier)`, configured by staff through the fine settings page.
4. **Holds** — title-level queue, shelf pickup window, notification, fulfillment at checkout.
5. **Renewal** — check renewal limit, active holds, overdue status, and restrictions.
6. **E-book access** — authenticated patron from a trusted in-library network opens a short-lived streamed viewer session, with download/print disabled and a visible patron watermark.
7. **Patron registration** — staff creates the account, sets initial credentials/activation, assigns category and expiry, and issues a QR card.
8. **Kiosk session** — visitor authenticates via card/QR or staff-created guest session; agent locks the desktop into the session, counts down, accepts staff extensions, and resets for the next visitor. Local timeout still applies if the server is unreachable.
9. **Notifications** — scheduled jobs generate reminders (H-1), overdue notices, and hold-ready notices using templates and rate limits.

See the [approved design document](docs/superpowers/specs/2026-12-16-libsys-design.md) for data models, scope boundaries, non-functional requirements, and testing strategy.

---

## Design Documentation

- **System design (approved):** [`docs/superpowers/specs/2026-12-16-libsys-design.md`](docs/superpowers/specs/2026-12-16-libsys-design.md)
- **Implementation plans:** will be stored under `docs/superpowers/plans/` as they are written.
- **License:** [`LICENSE`](LICENSE) (MIT)

---

## Roadmap

| Milestone | Scope | Status |
|---|---|---|
| Research & Design | Feature research, stack selection, approved specification | Complete |
| Core ILS Plan | Implementation plan for scaffold, core, catalog, patrons, circulation, fine settings, OPAC | In progress |
| Core ILS MVP | Working Phase 1 core modules with automated tests | Planned |
| Digital & Kiosk MVP | E-book streaming access control and kiosk dashboard/agent | Planned |
| Operations & Deployment | Notifications, reports, backups, Docker Compose, monitoring | Planned |
| Phase 2 | Booking, e-book lending, OAI-PMH, stock taking, PWA, advanced reports | Planned |
| Phase 3 | Acquisitions, serials, MARC21/authority, Z39.50/SRU, SSO, SIP2, ERM | Planned |
| Phase 4 | National program features (only if separately commissioned) | Not scoped |

---

## Installation and Deployment

### Local development

Requirements: Python 3.12+, Docker (for PostgreSQL), and `make` (or run the underlying commands manually).

```bash
cp .env.example .env
make setup        # create .venv (Python 3.13) and install dependencies
make db-up        # start PostgreSQL 16 via Docker Compose
make migrate      # run migrations
make roles        # create/update staff role groups
make seed         # optional demo data (idempotent)
make run          # http://localhost:8000
```

Useful commands: `make test`, `make lint`, `make check`, `make superuser`. Development defaults use `DEBUG=1` and a local PostgreSQL container; do not use development defaults in production.

### Production (Docker Compose)

The production stack is **Nginx → Gunicorn → Django** with **PostgreSQL** and private persistent volumes for static files and e-books. Nginx serves static files, proxies application requests to `web:8000`, forwards `X-Real-IP`/`X-Forwarded-For`/`X-Forwarded-Proto`, and explicitly blocks `/private-media/` (e-book files are only streamed through authenticated Django views).

1. Copy the production environment template and set **strong, unique secrets**:

   ```bash
   cp .env.prod.example .env.prod
   # edit .env.prod: SECRET_KEY, POSTGRES_PASSWORD, ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS
   chmod 600 .env.prod
   ```

   `.env.prod` is git-ignored and must never be committed. Set `DEBUG=0`, a unique `SECRET_KEY` of at least 50 characters (the application refuses to start in production with a missing, short, or placeholder secret), real `ALLOWED_HOSTS`, and matching `CSRF_TRUSTED_ORIGINS`.

   **TLS requirement:** the bundled Nginx listens on HTTP port 80 only, so the production stack **must** run behind a TLS-terminating reverse proxy (HTTPS) for any public exposure. The template sets `TRUST_PROXY_SSL=1`, `SESSION_COOKIE_SECURE=1`, and `CSRF_COOKIE_SECURE=1`; an external TLS proxy must forward `X-Forwarded-Proto` and `X-Forwarded-For`/`X-Real-IP`, and its address must be included in `TRUSTED_PROXY_CIDRS`. The bundled Docker network uses subnet `172.28.0.0/16` (`TRUSTED_PROXY_CIDRS=172.28.0.0/16` trusts the bundled Nginx). Configure in-library e-book CIDRs under **Staf → Jaringan** with real client LAN ranges, and never overlap them with the Docker or TLS-proxy subnet — otherwise client IP detection can be bypassed or deny legitimate readers.

2. Start the stack:

   ```bash
   make prod-up      # docker compose -f docker-compose.prod.yml up -d --build
   ```

   The `web` service runs migrations, `collectstatic`, then Gunicorn (`exec`, configurable with `GUNICORN_WORKERS`/`GUNICORN_THREADS`/`GUNICORN_TIMEOUT`). Check `/healthz/` once the stack is ready — it also verifies database connectivity. Nginx resolves `web` dynamically via Docker DNS; after rebuilding `web`, Nginx reconnects automatically, though restarting Nginx is safe if needed.

3. Backups: run `make backup` (or `scripts/backup_db.sh` from cron/systemd timer). It runs `pg_dump` inside the `db` container, writes a permissions-restricted (`600`) gzip file to `backups/` (directory `700`), verifies the archive with `gzip -t`, and keeps `RETENTION_DAYS` (default 14) days. The script never sources `.env.prod` as shell code, so strong passwords with special characters are safe.

   Restore (destructive — overwrites the target database; always take a backup first):

   ```bash
   scripts/restore_db.sh backups/libsys-YYYYMMDD-HHMMSS.sql.gz
   ```

   The restore script verifies the gzip archive, asks for explicit confirmation, then streams the dump into `psql` with `ON_ERROR_STOP=1`. Run a backup/restore drill before go-live and periodically after that.

4. Stop the stack with `make prod-down`. Logs and container health can be inspected with `docker compose -f docker-compose.prod.yml logs`. For kiosk PCs, see `kiosk_agent/README.md`; configure the agent service, token, and `--state-file` on each public workstation.

5. Before go-live: configure the in-library network CIDRs under **Staf → Jaringan** (otherwise e-book access is denied by default), configure SMTP/email environment variables, run a backup/restore drill, review the e-book licensing terms, and complete an institutional security/privacy review. The bundled Compose file is an on-prem baseline, not a substitute for your organization's operational controls.

### Scheduled jobs, OAI-PMH, and runtime settings

- **systemd timers:** example units live in `deploy/` — `libsys-notifications.timer`/`.service` (scheduled reminders, overdue, hold-ready notifications) and `libsys-expire-holds.timer`/`.service` (daily hold expiry). Install them on the host with `systemctl enable --now` and adjust paths/user to your deployment.
- **OAI-PMH:** set `OAI_REPOSITORY_NAME`, `OAI_ADMIN_EMAIL`, and `OAI_PAGE_SIZE` in `.env`/`.env.prod` (or the shell environment). The endpoint is `/oai/` and serves Dublin Core metadata from the public catalog.
- **Notifications:** `NOTIFICATION_DAILY_LIMIT` caps sends per recipient+kind per day (`0` disables the cap).
- **Logging and login rate limit:** `LOG_LEVEL` accepts `DEBUG`, `INFO` (default), `WARNING`, `ERROR`, or `CRITICAL`; logs are written to console as `timestamp LEVEL logger message`. `LOGIN_RATE_LIMIT_ATTEMPTS` (default `20` per 300 seconds) controls Django-side failed-login throttling per IP+path in addition to the Nginx `limit_req` rule.
- **Local example:** `.env.example` documents the development defaults for these variables; `.env.prod.example` is the safe production template.

### Tests and CI

- `make test` runs the Django test suite with PostgreSQL.
- `make lint` runs `ruff check .`; `make check` runs Django system checks.
- `manage.py makemigrations --check --dry-run` verifies no migrations are missing.
- GitHub Actions workflow `.github/workflows/ci.yml` runs lint, Django checks, migration check, and tests against PostgreSQL 16 on pushes and pull requests.
- Current baseline: 251+ automated tests.
- Note: `pyright` is installed in dev dependencies, but Django dynamic attributes (`.objects`, query results) currently produce hundreds of basic-mode errors without stubs, so it is not yet a blocking CI step.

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

Contributions are welcome once the initial implementation scaffold exists.

General expectations:

- Open an issue to discuss significant changes before submitting large pull requests.
- Follow the project's design documents and keep changes small, focused, and tested.
- Include automated tests for non-trivial logic, especially circulation rules, fines, privacy, access control, and money handling.
- Do not commit secrets, real patron data, production credentials, or personal data.
- Keep user-facing text accessible and available for internationalization.
- Respect the privacy-by-default design: reading history must not be exposed without opt-in.

---

## Security

Security issues should be reported responsibly. Do not publish exploit details, credentials, or sensitive data in a public issue. Until a private security contact is formally published, use the repository's private maintainer contact channels where available.

Built-in hardening in the application:

- **Security headers** (`core.middleware.SecurityHeadersMiddleware`): defaults for `Content-Security-Policy` (`default-src 'self'`, `script-src 'self'`, `style-src 'self' 'unsafe-inline'`, `img-src 'self' data:`, `frame-src 'self'`, `frame-ancestors 'self'`, `object-src 'none'`, `base-uri 'self'`), `X-Content-Type-Options: nosniff`, and `Referrer-Policy: strict-origin-when-cross-origin`. Existing per-view headers (such as the e-book stream CSP) are preserved. Nginx adds equivalent headers plus HSTS at the edge.
- **Login rate limiting** (`core.middleware.LoginRateLimitMiddleware`): failed POST logins on `/masuk/`, `/staf/login/`, and `/admin/login/` are counted per client IP + path in Django cache (300-second window); reaching `LOGIN_RATE_LIMIT_ATTEMPTS` (default 20) returns HTTP 429 with an Indonesian message, and a successful login (302) clears the counter. Nginx `limit_req_zone login_limit` provides a second layer.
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
- content available through public computers, kiosks, or internet browsing sessions;
- access controls, e-book restrictions, watermarking, or technical protection measures, which can be bypassed and are not guaranteed to prevent copying or misuse;
- procurement, deployment, configuration, integration, or maintenance performed by the library or any third party; or
- any other use of the software.

**LibSys is not a legal service and does not provide legal, compliance, privacy, tax, or regulatory advice.** The project's scope is technical software development only. Libraries, operators, and users are solely responsible for:

- determining whether their use complies with applicable laws and regulations, including library and archive laws, copyright and licensing rules, personal data protection laws, child and visitor protection rules, accessibility requirements, records-retention rules, and e-book/digital-content licensing terms;
- obtaining any permits, licenses, consents, and approvals required for their operations;
- publishing their own privacy notices, terms of use, and policies for patrons and visitors;
- securing their servers, networks, backups, credentials, e-book files, and patron data;
- supervising public computer and kiosk usage and enforcing their institution's acceptable-use policies; and
- consulting qualified legal counsel or other professionals for their specific circumstances.

The MIT License contains the binding warranty disclaimer and limitation of liability for this project. This README's disclaimer explains the project's intent and does not replace or modify the license. Nothing in this README creates a partnership, joint venture, fiduciary relationship, or assumption of legal responsibility by the project's authors or contributors for any library's operations or compliance obligations.

If any provision of this disclaimer is held unenforceable in a particular jurisdiction, the remaining provisions shall remain in effect to the fullest extent permitted by law.

By using, copying, modifying, or distributing LibSys, you acknowledge that you have read and understood the license and this disclaimer.

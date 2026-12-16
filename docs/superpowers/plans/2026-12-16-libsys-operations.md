# LibSys Operations Implementation Plan (Plan 2)

> **For agentic workers:** Use superpowers:executing-plans and superpowers:test-driven-development. Steps use RED → GREEN. Repo rule: do not commit/push unless user asks.

**Goal:** Complete Phase 1 operations around the core ILS: Excel import/export, QR cards/labels, basic reports with XLSX/PDF export, email notification job, and demo seed.

**Architecture:** New Django apps `reports` and `notifications`; catalog/patrons services for Excel; templates extend existing `staff/base.html`. Business logic stays in services, tests use Django test client + openpyxl + locmem email.

**Tech Stack:** Django 5.2, PostgreSQL 16, openpyxl, qrcode, reportlab, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md`

## Global Constraints

- UI/pesan Bahasa Indonesia; kode/identifier English.
- All money integer cents; display uses `rupiah` filter.
- Staff-only pages use `staff_required` / `staff_permission_required`; respect existing RBAC.
- Every interactive HTML element has stable `data-testid`; forms have labels.
- No secrets in logs; no destructive SQL; tests use local test DB only.
- No git commit/push unless user explicitly asks.

## Review Focus

1. Excel import validation: malformed rows, missing headers, duplicate barcode/member, atomicity/report counts.
2. Report query correctness: date range boundaries in Asia/Jakarta, integer cents, privacy (anonymized loans must not crash/leak patron data), exports match displayed data.
3. QR/label security: member/item endpoints enforce staff permission, no arbitrary SSR; QR SVG valid and content matches member_no/barcode.
4. Notification dedupe/retry: one email per due loan/day/hold; failed send logged and retried without duplicate sent emails; missing email skipped safely.
5. Permission boundaries: non-staff 403, staff lacking module permission 403, public pages remain accessible.

---

### Task 1: Reports Dashboard, Registry, XLSX + PDF Export

**Files:** `reports/__init__.py`, `reports/apps.py`, `reports/services.py`, `reports/views.py`, `templates/staff/reports_dashboard.html`, `templates/staff/report_detail.html`, `tests/test_reports.py`, modify `libsys/settings.py`, `libsys/urls.py`, `templates/staff/base.html`, `circulation/templatetags/rupiah.py` (shared formatting helper optional).

**Interfaces:** `reports.services.REPORTS: dict[str, ReportSpec]`, `get_report(slug, params) -> ReportSpec` with `title`, `headers`, `rows`; views `/staf/laporan/` (`report_dashboard`), `/staf/laporan/<slug>/` (`report_detail`), `/staf/laporan/<slug>/ekspor/` (`report_export`) with `?format=xlsx|pdf`. Reports: `koleksi`, `sirkulasi`, `keterlambatan`, `denda`, `anggota`, `populer`.

- [ ] Write failing tests: dashboard staff 200/non-staff 403; collection counts; overdue list; fines totals; export xlsx valid zip + headers; export pdf `%PDF`; invalid slug 404/format 400; anonymized loans don't crash.
- [ ] Implement query functions using ORM aggregates/select_related; date filter `start`/`end` optional for circulation/populer with localdate bounds.
- [ ] Generic template table + dashboard cards; nav link "Laporan".
- [ ] Run `pytest tests/test_reports.py -q` → PASS.

### Task 2: Excel Import/Export Catalog and Patrons

**Files:** `catalog/excel.py`, `patrons/excel.py`, views in `catalog/views.py` & `patrons/views.py`, `templates/staff/catalog_index.html`, `templates/staff/catalog_import.html`, `templates/staff/patron_import.html`, modify urls/templates, `tests/test_excel.py`.

**Interfaces:** catalog headers `Katalog` sheet: `judul, pengarang, penerbit, tahun, bahasa, isbn, subjek, ddc, ringkasan, barcode, jenis, lokasi, kondisi, status, harga_pengganti`; `export_catalog_workbook() -> BytesIO`; `import_catalog_workbook(file) -> ImportResult(created_bib, created_items, skipped, errors)`. Patron headers `Anggota`: `nomor_anggota, nama, email, telepon, kategori, masa_berlaku, password_awal, simpan_riwayat`; `export_patrons_workbook()`, `import_patrons_workbook(file, actor)`.

- [ ] Write failing tests: export headers/rows; import creates bib+item; duplicate barcode skipped; malformed header/row errors; patron import uses register_patron, duplicate skipped, invalid password reports error; permission 403.
- [ ] Implement services with `openpyxl.load_workbook(BytesIO, data_only=True)`; atomic per-file, collect row errors not crash; validate required columns; create only missing barcodes.
- [ ] Staff catalog index `/staf/katalog/` with item label links; import/export pages `/staf/katalog/impor/`, `/staf/katalog/ekspor/`, `/staf/anggota/impor/`, `/staf/anggota/ekspor/`; nav links.
- [ ] Run `pytest tests/test_excel.py -q` → PASS.

### Task 3: QR Member Cards and Item Labels

**Files:** `catalog/qr.py` (or in `core/qr.py`), views/urls catalog+patrons, `templates/staff/patron_card.html`, `templates/staff/item_label.html`, `tests/test_qr.py`.

**Interfaces:** `core.qr.svg_for(value: str) -> bytes` using `qrcode.image.svg.SvgPathImage`; `/staf/anggota/<member_no>/kartu/` (`staff_patron_card`), `/staf/anggota/<member_no>/qr.svg` (`staff_patron_qr`), `/staf/katalog/eksemplar/<int:pk>/label/` (`staff_item_label`), `/staf/katalog/eksemplar/<int:pk>/qr.svg` (`staff_item_qr`). Permissions: `patrons.view_patron` and `catalog.view_item`.

- [ ] Write failing tests: QR SVG starts with `<svg`, content-type image/svg+xml, permission required, card/label pages contain member_no/barcode/title and image link, 404 unknown.
- [ ] Implement QR generator + views/templates; link card from patron detail, label from catalog index.
- [ ] Run `pytest tests/test_qr.py -q` → PASS.

### Task 4: Email Notifications Job and Log

**Files:** `notifications/__init__.py`, `notifications/apps.py`, `notifications/models.py`, `notifications/services.py`, `notifications/views.py`, migration, `notifications/management/commands/send_notifications.py`, `templates/staff/notification_log.html`, `tests/test_notifications.py`; modify settings/urls/nav.

**Interfaces:** `NotificationLog(kind, recipient, dedupe_key unique, subject, status pending/sent/failed, error, attempts, sent_at, created_at, updated_at)`; `send_notifications(now=None) -> NotificationStats(sent, skipped, failed)`; kinds `due_soon` (open loan due == today+1, key per loan+due date), `overdue` (open overdue, key per loan+day), `hold_ready` (ready hold, key per hold, not expired). Command `manage.py send_notifications`. Page `/staf/notifikasi/` staff_required.

- [ ] Write failing tests with `override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")`: due soon/overdue/hold ready emails; second run skips all; failed send logged status failed + attempts; no email patron skipped; anonymized/no-patron open loan skipped; permission for log page; management command calls service.
- [ ] Implement model+migration, service building candidates, `get_or_create` dedupe, send via `send_mail`, update status/attempts; retries failed <3 attempts without duplicate sent.
- [ ] Add settings `DEFAULT_FROM_EMAIL`, `EMAIL_BACKEND` env default console; nav link.
- [ ] Run `pytest tests/test_notifications.py -q` → PASS.

### Task 5: Demo Seed and Dependencies

**Files:** `core/management/commands/seed_demo.py`, `tests/test_seed_demo.py`, `requirements.txt`, `Makefile` (`seed` target optional), update requirements.

- [ ] Write failing test: `call_command("seed_demo")` creates roles, sample policy, patrons, bib/items; running twice idempotent (counts unchanged).
- [ ] Implement idempotent seed using `ensure_roles`, `register_patron`, `get_or_create`; print summary.
- [ ] Update `requirements.txt` with openpyxl/qrcode/reportlab; add Makefile `seed`.
- [ ] Run full `pytest -q`, `ruff check .`, `manage.py check`, `makemigrations --check --dry-run` → all pass.

## Out of Scope (Next Plans)

- E-book digital collection/CIDR viewer, kiosk workstations/agent, Playwright E2E setup, production Docker/Nginx/Sentry, Phase 2 e-book lending/OAI-PMH/booking PC.

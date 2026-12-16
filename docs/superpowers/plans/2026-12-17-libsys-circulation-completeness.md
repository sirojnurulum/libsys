# LibSys Circulation Completeness Implementation Plan (Workstream W1)

**Goal:** Complete the circulation module around return conditions (lost/damaged), manual fines, and holiday calendar CRUD, with audit trails and Indonesian UI copy.

**Architecture:** Extend `circulation.services.checkin_item` with an optional `condition` (`good`/`damaged`/`lost`) and add `assess_manual_fine`. Staff routes live in `circulation/urls_extra.py` (already included by `libsys/urls.py`); nav links live in `templates/staff/_nav_circulation.html` (already included by `staff/base.html`). No model/migration changes are needed (`Holiday`, `Fine.Reason`, `Item.Status` already exist).

**Tech Stack:** Django 5.2, PostgreSQL, Django Templates, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md`

## Global Constraints

- UI copy/messages in Bahasa Indonesia; identifiers/code in English.
- Preserve existing Indonesian comments; add new comments in Indonesian.
- Money is integer cents; staff forms accept whole rupiah and convert `x100`.
- Anonymization: non-opt-in patron link is cleared only when no unpaid fine exists.
- Audit actions: `loan.checkin` (existing), `fine.create`, `holiday.create`, `holiday.delete`.
- Targeted tests use `POSTGRES_DB=libsys_w1`; do not touch shared dev DB.
- No commit/push unless the user explicitly asks.

## Task 1: Check-in lost/damaged handling

- [x] Extend `checkin_item(..., condition="good")`; validate `good`/`damaged`/`lost`, reject others with `CirculationError("invalid_condition")`.
- [x] For `lost`/`damaged`: set item status to `lost`/`damaged`, skip next-hold assignment, create replacement Fine reason `lost`/`damaged` using `item.replacement_price_cents` (if not None) else `policy.replacement_price_cents`; skip zero-amount fine.
- [x] Keep existing late-fine behavior for `good`; anonymize only when no fine is created; audit `fine.create` metadata `{reason, amount_cents, loan_id, member_no}` for both late and replacement fines.
- [x] Add return-condition select (`data-testid="checkin-condition-select"`) on check-in template/view, pass `return_condition`, show Indonesian messages/errors.
- [x] Tests in `tests/test_checkin.py` cover lost/damaged/zero-price/invalid condition, view select and late-fine audit.

## Task 2: Manual fine

- [x] Add `assess_manual_fine(*, patron_id, amount_cents, actor, reason=Fine.Reason.MANUAL, now=None)` validating positive integer cents (`invalid_fine_amount`), locking patron, creating Fine with `assessed_at=now`, auditing `fine.create`.
- [x] Add staff POST route `/staf/anggota/<member_no>/denda/tambah/` (`staff_add_manual_fine`, permission `circulation.change_fine`) parsing `amount_rupiah` (whole rupiah -> cents), redirecting to `staff_patron_detail` with Indonesian success/error messages.
- [x] Add manual fine form section on `templates/staff/patron_detail.html` with `data-testid="manual-fine-amount-input"` and `manual-fine-submit-button`.
- [x] Tests in `tests/test_manual_fine.py` cover service validation/audit, permission, conversion, invalid input, detail form.

## Task 3: Holiday CRUD

- [x] Add `HolidayForm` in `circulation/forms.py` with Indonesian validation messages (date unique, name required, invalid date) and testids on widgets.
- [x] Add staff page `/staf/hari-libur/` (`staff_holiday_list`, permission `circulation.can_adjust_fines`) list + add form; create audits `holiday.create`.
- [x] Add POST `/staf/hari-libur/<pk>/hapus/` (`staff_holiday_delete`, same permission, POST-only); delete audits `holiday.delete`.
- [x] Create `templates/staff/holiday_list.html` and `templates/staff/holiday_form.html` with required testids (`holiday-date-input`, `holiday-name-input`, `holiday-submit-button`, `holiday-delete-button`).
- [x] Add nav link `staff-nav-holidays` in `templates/staff/_nav_circulation.html` gated by `perms.circulation.can_adjust_fines`.
- [x] Tests in `tests/test_holidays.py` cover permissions, CRUD, validation messages, audit, delete method/404, nav gating.

## Verification

- [x] `POSTGRES_DB=libsys_w1 .venv/bin/pytest tests/test_checkin.py tests/test_manual_fine.py tests/test_holidays.py -q` → 27 passed.
- [x] `.venv/bin/ruff check circulation/services.py circulation/forms.py circulation/views.py circulation/urls_extra.py tests/test_checkin.py tests/test_holidays.py tests/test_manual_fine.py` → all passed.
- [x] `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_w1 .venv/bin/python manage.py check` → no issues.
- [x] `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_w1 .venv/bin/python manage.py makemigrations --check --dry-run` → no changes detected.

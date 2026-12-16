# LibSys PC Booking Implementation Plan (Plan 7)

**Goal:** Add PC booking for public kiosk workstations so patrons can reserve a time slot, staff see and manage bookings, and starting a kiosk session enforces/fulfills the active booking.

**Architecture:** Extend `kiosk` app with `WorkstationBooking` model and service functions in `kiosk/services.py`. Booking creation/cancellation use row locks on workstation/patron to prevent double-booking; `start_session` fulfills a matching patron booking and rejects a conflicting one. Member account UI adds booking form/list; staff kiosk dashboard lists bookings and allows cancellation.

**Tech Stack:** Django 5.2, PostgreSQL, Django Templates, pytest.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md`

## Global Constraints

- UI copy/labels in Bahasa Indonesia; identifiers/code in English.
- Datetimes stored UTC (`USE_TZ=True`), displayed Asia/Jakarta; forms interpret naive datetime-local input in current timezone.
- Max booking duration 240 minutes; start time cannot be in the past.
- Overlap prevention via `select_for_update` on workstation and patron locks (no DB exclusion constraint).
- Booking actions/status transitions audited (`booking.create`, `booking.cancel`, `booking.fulfill`, `booking.expire`).
- Do not commit or push unless the user explicitly asks.

## Task 1: Booking model + services

- Add `WorkstationBooking` in `kiosk/models.py`: workstation FK, patron FK, start_at, end_at, status (`booked`, `fulfilled`, `cancelled`, `expired`), fulfilled_session OneToOne KioskSession null, created_by, cancelled_at, timestamps; ordering start_at/id; index workstation/start_at.
- Add services: `create_booking`, `cancel_booking`, `expire_missed_bookings`.
- Integrate with `start_session`: reject `workstation_booked` when another patron's booked slot overlaps now; fulfill same patron's overlapping booked slot.
- Tests in `tests/test_booking.py` cover creation, validation, overlap/conflicts, cancellation, start_session fulfillment/rejection, expiry, audit.

## Task 2: Patron account + staff dashboard UI

- Add `BookingForm` (`workstation`, `start_at` datetime-local, `duration_minutes` 15..240 default 60) in `kiosk/forms.py`.
- Add member views/urls: POST `/akun/booking/` (`member_booking_create`), POST `/akun/booking/<pk>/batalin/` (`member_booking_cancel`).
- Update `member_account` context with active workstations and upcoming bookings; template `templates/patrons/account.html` adds booking form + list (testids).
- Update staff kiosk dashboard with upcoming bookings list and cancel POST `/staf/kiosk/booking/<pk>/batal/` (`staff_kiosk_cancel_booking`, perm `kiosk.change_kiosksession`); template testid `kiosk-booking-list`.
- Tests cover permissions, ownership, form validation, UI flows, cancel.

## Task 3: Final verification & review

- Run `pytest -q`, `ruff check .`, `manage.py check`, `makemigrations --check --dry-run`.
- Fresh independent review; fix Critical/Important via TDD; report in Bahasa Indonesia, no commit/push.

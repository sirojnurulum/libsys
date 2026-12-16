# LibSys Holds & Notification Lifecycle Implementation Plan (Workstream W2)

**Goal:** Lengkapi siklus hidup reservasi (hold) — kedaluwarsa otomatis, pembatalan oleh anggota, audit trail — serta template notifikasi per jenis, rate limit harian, dan unit systemd untuk job terjadwal.

**Architecture:** Job hold baru di `circulation/hold_jobs.py` (`expire_ready_holds`, `cancel_hold`) dengan helper pelepasan eksemplar ke antrean berikutnya; audit `hold.place`/`hold.ready`/`hold.fulfill` ditambahkan di `circulation/services.py`. `NotificationTemplate` ditambahkan di app notifications (migrasi `0002`) dan dirender di `notifications/services.py` dengan fallback teks Indonesia. Rute anggota `/akun/reservasi/<pk>/batalin/` lewat `patrons/urls_extra.py`. Unit systemd di `deploy/` memanggil command lewat container `web`.

**Tech Stack:** Django 5.2, PostgreSQL, Django Templates, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md`

## Global Constraints

- Salin UI/pesan dalam Bahasa Indonesia; identifier/kode dalam English.
- Pertahankan komentar Bahasa Indonesia yang ada; komentar baru dalam Bahasa Indonesia.
- Database test terpisah: `POSTGRES_DB=libsys_w2`; tidak menyentuh DB dev bersama.
- Rate limit dibaca via `getattr(settings, "NOTIFICATION_DAILY_LIMIT", 0)` tanpa mengubah `libsys/settings.py`.
- Tanpa commit/push kecuali diminta eksplisit.

## Task 1: Hold lifecycle

- [x] `circulation/hold_jobs.py`: `expire_ready_holds(*, now=None) -> int` mengunci hold READY dengan `expires_at < today` (timezone-aware), menandai EXPIRED + mengosongkan `pickup_item`, melepas item `on_hold_shelf`: hold PENDING berikutnya (urut `position,id`) menjadi READY (`pickup_item=item`, `expires_at=today+HOLD_SHELF_DAYS`, audit `hold.ready`), atau item AVAILABLE (audit `item.available`); audit `hold.expire` dengan metadata `hold_id`, `bib_id`, `member_no`.
- [x] `cancel_hold(*, hold_id, patron, actor=None, now=None) -> Hold`: lock hold milik patron (else `hold_not_found`), hanya PENDING/READY (else `hold_not_cancellable`), pelepasan item sama seperti kedaluwarsa untuk READY, status CANCELLED, audit `hold.cancel`.
- [x] Management command `circulation/management/commands/expire_holds.py` mencetak `Kedaluwarsa: <n>`.
- [x] Audit tambahan: `hold.place` di `place_hold(..., actor=None)`, `hold.ready` di checkin, `hold.fulfill` di checkout (metadata `hold_id`/`bib_id`/`member_no`, + `loan_id`).
- [x] View anggota `member_cancel_hold` (login_required + require_POST, kepemilikan → 404, pesan error Indonesia), rute di `patrons/urls_extra.py`, tombol `hold-cancel-button` di halaman akun, pesan sukses `Reservasi berhasil dibatalkan.`.

## Task 2: Notification template + rate limit

- [x] Model `NotificationTemplate` (`kind` unique sesuai `NotificationLog.Kind`, `subject_template`, `body_template`, `is_active`, timestamps) + migrasi `0002_notificationtemplate.py` + registrasi admin.
- [x] Render template aktif via `format_map` dengan konteks `title`, `member_name`, `barcode`, `due_date`, `expiry`; fallback teks Indonesia untuk `KeyError`/`ValueError`/`IndexError`; subjek tetap dibersihkan `_clean_subject`.
- [x] Rate limit harian per penerima + jenis (`NOTIFICATION_DAILY_LIMIT`, default 0 nonaktif) memakai batas hari lokal aware; kandidat berlebih dihitung `stats.skipped`.
- [x] Admin Django `notifications/admin.py` untuk log & template.

## Task 3: Systemd units

- [x] `deploy/libsys-notifications.service` + `.timer` (hourly, menjalankan `send_notifications` via docker compose prod).
- [x] `deploy/libsys-expire-holds.service` + `.timer` (harian 00:30, menjalankan `expire_holds` via docker compose prod).

## Task 4: Tests

- [x] `tests/test_hold_expiry.py`: kedaluwarsa + antrean berikutnya/tersedia/tidak tersentuh, audit, command, cancel pending/ready, error kode, 404 kepemilikan, tombol halaman akun, pesan Indonesia, audit place/ready/fulfill.
- [x] `tests/test_notifications.py`: render template kustom (loan + hold), fallback placeholder salah & template nonaktif, rate limit harian per penerima+jenis dan reset antar hari, keberadaan unit systemd.

## Verification

- [x] `POSTGRES_DB=libsys_w2 .venv/bin/pytest tests/test_hold_expiry.py tests/test_notifications.py -q` → 19 passed.
- [x] `POSTGRES_DB=libsys_w2 .venv/bin/pytest tests/test_hold_expiry.py tests/test_notifications.py tests/test_holds_renewals.py tests/test_checkin.py tests/test_checkout.py tests/test_opac.py tests/test_patrons.py tests/test_booking.py tests/test_deploy_config.py -q` → 94 passed.
- [x] `.venv/bin/ruff check <file yang disentuh>` → All checks passed.
- [x] `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_w2 .venv/bin/python manage.py check` → no issues.
- [x] `... manage.py makemigrations --check --dry-run` → No changes detected.

# LibSys Workstream W7 — Kiosk & Booking Gaps Implementation Plan

**Goal:** Menutup celah fitur kiosk & booking: re-cek kuota harian saat perpanjangan sesi, antrean booking (waitlist) dengan penawaran otomatis saat slot dilepas, peta PC di dashboard staf, unit systemd agen kiosk, dan pengiriman `browsing_mode` lewat heartbeat.

**Architecture:** Menambah model `BookingWaitlist` dan service di `kiosk/services.py` dengan pola kunci baris (`select_for_update`) dan audit `log_action` yang sama seperti `WorkstationBooking`. UI anggota memakai form di `/akun/` dan URL tambahan di `kiosk/urls_extra.py`; dashboard staf menampilkan daftar antrean dan peta PC. Agen kiosk menyimpan `browsing_mode` dari heartbeat (hanya informasi; belum ada penegakan pembatasan browser di OS).

**Tech Stack:** Django 5.2, PostgreSQL, Django Templates, pytest, Python stdlib (kiosk agent).

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md`

## Global Constraints

- Copy/label UI dalam Bahasa Indonesia; identifier/kode dalam English.
- Semua waktu disimpan UTC; input `datetime-local` ditafsirkan timezone saat ini.
- Durasi slot 15..240 menit; start tidak boleh di masa lalu.
- Akses ke data dilakukan lewat service (validasi + audit).
- Jangan commit/push kecuali diminta eksplisit.
- `browsing_mode` hanya dikirim & disimpan agen; dashboard tetap jujur menyatakan belum diterapkan di OS.

## Task 1: Re-cek kuota harian di `extend_session`

- Tambah helper perhitungan pemakaian detik patron hari ini (dipakai bersama `start_session`).
- `extend_session`: bila sesi milik patron dan `policy.max_daily_minutes_per_patron > 0`, tolak dengan `KioskError("daily_quota_exceeded")` jika pemakaian hari ini + menit tambahan melebihi kuota.
- Test di `tests/test_booking.py`.

## Task 2: Model & service antrean booking (waitlist)

- Model `BookingWaitlist` di `kiosk/models.py`: workstation (PROTECT, `related_name="waitlist_entries"`), patron (PROTECT, `related_name="booking_waitlist"`), `start_at`, `end_at`, status (`waiting`/`offered`/`cancelled`/`expired`/`fulfilled`, default `waiting`), `offered_until`, `created_by`, timestamps; constraint `end_at > start_at`; ordering `created_at, id`. Migrasi baru.
- Service `join_waitlist`: validasi waktu/durasi 15..240/anggota/workstation, wajib ada booking BOOKED yang overlap (`slot_available`), tolak duplikat waiting/offered yang overlap milik patron yang sama (`already_waitlisted`), catat audit `waitlist.join`.
- Service `cancel_waitlist`: cek kepemilikan bila `patron` diberikan (`waitlist_not_found`), hanya waiting/offered bisa dibatalkan (`waitlist_not_cancellable`), audit `waitlist.cancel`.
- Service `offer_waitlist_for_slot`: pilih waiting paling awal yang overlap slot, ubah ke `offered` dengan `offered_until = now + 30 menit`, audit `waitlist.offer`.
- `cancel_booking` dan `expire_missed_bookings` memanggil `offer_waitlist_for_slot` dengan aman (tanpa error bila antrean kosong).
- Service `expire_waitlist_offers`: offered dengan `offered_until <= now` menjadi `expired` + audit `waitlist.expire`; kembalikan jumlah.
- Test di `tests/test_booking_waitlist.py`.

## Task 3: UI anggota & dashboard staf

- `WaitlistForm` di `kiosk/forms.py` (workstation, start_at datetime-local, duration_minutes 15..240) dengan testid `waitlist-workstation-select`, `waitlist-start-input`, `waitlist-duration-input`.
- View anggota di `kiosk/views.py`: `member_booking_create` dkk tetap; tambah `member_waitlist_create` dan `member_waitlist_cancel` (login + patron check + POST).
- URL di `kiosk/urls_extra.py`: `/akun/booking/antrean/` (`member_waitlist_create`), `/akun/booking/antrean/<pk>/batalin/` (`member_waitlist_cancel`), `/staf/kiosk/booking/antrean/<pk>/batal/` (`staff_kiosk_cancel_waitlist`).
- `patrons/views.py` `member_account`: tambah context `waitlist_form`, `waitlist_entries`, panggil `expire_waitlist_offers()`.
- Template `templates/patrons/account.html`: form `waitlist-form` + daftar antrean aktif dengan tombol `waitlist-cancel-button`.
- Dashboard staf: bagian `kiosk-waitlist-list` dan tombol `kiosk-waitlist-cancel-button` (izin `kiosk.change_kiosksession`).
- Test di `tests/test_booking_waitlist.py`.

## Task 4: Peta PC di dashboard staf

- View mengelompokkan workstation per lokasi (`floor_map`: list grup `location` + `workstations`), kosong menjadi "Tanpa lokasi".
- Template `templates/staff/kiosk_dashboard.html`: bagian `kiosk-floor-map` dengan tautan ubin `kiosk-map-tile-<pk>` menampilkan kode & status; kartu workstation lama tetap utuh.
- Test di `tests/test_booking_waitlist.py`.

## Task 5: Heartbeat `browsing_mode` & agen

- API heartbeat menyertakan `browsing_mode` di payload `policy`.
- `kiosk_agent/agent.py`: `self.browsing_mode` default `"general"`, diperbarui dari policy heartbeat.
- Test di `tests/test_kiosk_api.py` dan `tests/test_kiosk_agent.py`.

## Task 6: Unit systemd agen kiosk & dokumentasi

- File `deploy/libsys-kiosk-agent.service`: `Type=simple`, `WorkingDirectory=/opt/libsys`, `EnvironmentFile`, `ExecStart` dengan `--server/--token/--code/--state-file`, `Restart=always`, komentar Bahasa Indonesia.
- Perbarui `kiosk_agent/README.md`: langkah instalasi konkret, keamanan token via env file, catatan platform.
- Test di `tests/test_kiosk_agent.py`.

## Task 7: Verifikasi

- Jalankan test terarah dengan DB terpisah (`POSTGRES_DB=libsys_w7`), `ruff check` pada file yang disentuh, cek migrasi. Laporkan ringkasan dalam Bahasa Indonesia, tanpa commit/push.

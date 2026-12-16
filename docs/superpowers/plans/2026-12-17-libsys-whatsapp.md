# W18 — Gateway Notifikasi WhatsApp (Opsional)

## Tujuan

Menambahkan kanal notifikasi WhatsApp yang bersifat opsional ke aplikasi `notifications`
tanpa menambah dependency baru dan tanpa mengubah perilaku notifikasi email yang sudah ada.

## Ruang Lingkup

- Gateway abstraksi `notifications/whatsapp.py` berbasis `urllib.request` (stdlib).
- Konfigurasi lewat settings/env: `WHATSAPP_API_URL` (wajib untuk aktif) dan
  `WHATSAPP_API_TOKEN` (opsional, dikirim sebagai `Authorization: Bearer <token>`).
- Bila `WHATSAPP_API_URL` kosong, fitur nonaktif: tidak ada request jaringan dan tidak ada log.
- Kolom `channel` (`email`/`whatsapp`, default `email`) pada `NotificationLog` + migrasi `0003`.
- Service `send_whatsapp_notifications()` dan command
  `python manage.py send_whatsapp_notifications`.
- Halaman staf `/staf/notifikasi/` menampilkan kolom kanal (`data-testid="notification-channel"`).
- Admin Django menampilkan dan memfilter kolom `channel`.

## Aturan Fungsi (FSD Ringkas)

| Aspek | Ketentuan |
|-------|-----------|
| Normalisasi nomor | Buang spasi, tanda hubung, titik, kurung; `+62`/`62`/`0` menjadi `628...` |
| Payload gateway | `POST` JSON `{"to": "<nomor ternormalisasi>", "message": "<isi>"}` |
| Header | `Content-Type: application/json`; `Authorization: Bearer <token>` hanya jika token diisi |
| Error konfigurasi | `WHATSAPP_API_URL` kosong → `WhatsAppNotConfigured("not_configured")` |
| Error transport | `HTTPError`/`URLError`/`TimeoutError`/`ValueError` → `WhatsAppError("send_failed")` |
| Kandidat | Sama dengan email (H-1, terlambat, hold siap diambil); hanya anggota yang punya nomor HP |
| Dedupe | `NotificationLog` kanal `whatsapp`, dedupe key berawalan `wa:` |
| Retry & batas | Mengikuti `MAX_ATTEMPTS = 3` dan `NOTIFICATION_DAILY_LIMIT` per kanal |
| Email lama | `send_notifications()` tetap hanya memproses kanal email dan dedupe key lama tidak berubah |
| Nonaktif / tanpa nomor HP | Dilewati tanpa membuat log dan tanpa memanggil gateway |
| Keamanan | Test selalu mock `opener`/fungsi kirim; tidak ada request jaringan nyata |

## File yang Diubah

- `notifications/whatsapp.py` (baru)
- `notifications/models.py`, `notifications/migrations/0003_notificationlog_channel.py` (baru)
- `notifications/services.py`
- `notifications/management/commands/send_whatsapp_notifications.py` (baru)
- `notifications/admin.py`
- `templates/staff/notifications.html`
- `tests/test_whatsapp.py` (baru), `tests/test_notifications.py` (diperluas)

## Strategi Verifikasi (TDD)

1. RED: test unit normalisasi nomor, payload/header, not configured, error transport;
   test integrasi command WhatsApp, skip tanpa nomor HP/nonaktif, retry, batas harian,
   independensi dedupe email vs WhatsApp, dan kolom kanal di halaman staf.
2. GREEN: implementasi gateway, kolom `channel`, service, command, template, admin.
3. Verifikasi:
   - `POSTGRES_DB=libsys_wa .venv/bin/python -m pytest tests/test_whatsapp.py tests/test_notifications.py -q`
   - `POSTGRES_DB=libsys_wa DEBUG=1 SECRET_KEY=dev-insecure-dev-only .venv/bin/python manage.py makemigrations --check --dry-run notifications`
   - `.venv/bin/python -m ruff check <file yang disentuh>`

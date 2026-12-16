# Rencana Implementasi — Sinkronisasi Dokumentasi (Workstream W25)

Tanggal: 2026-12-17

## Ringkasan

Menyinkronkan `README.md` dengan implementasi aktual LibSys setelah seluruh workstream
fungsional selesai. Tidak ada perubahan kode, template, static, test, CI, requirement,
atau konfigurasi deploy. Tidak ada commit/push.

## Perubahan

- `README.md`:
  - Status proyek dan fitur aktual: core ILS, katalog lengkap (CRUD staf, impor Excel,
    impor ISBN, sampul, MARC21, authority), sirkulasi (lost/damaged, denda manual, hari
    libur, siklus hold), OPAC (facet, trigram, audit viewer), laporan/ekspor terjadwal,
    notifikasi email + WhatsApp opsional, e-book dengan pembatasan jaringan dan lisensi
    pinjam, OAI-PMH, akuisisi, serial, course reserves, ILL, ERM/eHoldings/eUsage, server
    SIP2, PWA/offline OPAC, design system Swiss minimal cyan + dropdown bendera, i18n
    Indonesia/English.
  - Fitur yang dihapus/di luar cakupan: kiosk/PC control, kiosk agent, PC booking/waitlist,
    role Petugas Kiosk; SSO (OIDC/SAML/LDAP), multi-location/transit, payment gateway
    online (pembayaran manual via `Payment`), Fase 4 program nasional butuh mandat terpisah.
  - Tech stack dan dependensi aktual (Django 5.2, PostgreSQL 16, openpyxl, qrcode,
    reportlab, Pillow, gunicorn, sentry-sdk opsional, Playwright dev dep, locale).
  - Setup/dev/production/backup/restore: perintah `make`, Playwright (Chrome channel),
    `scripts/load_test.py` + `make load-test`, `scripts/restore_drill.md` (peringatan
    manual/destruktif), `scripts/backup_db.sh`, TLS/reverse proxy, pembatasan internal
    Nginx (staf/admin; api/kiosk dihapus), healthz DB check.
  - Tabel environment variable beserta default sesuai `libsys/settings.py`,
    `.env.example`, `.env.prod.example`, dan modul terkait.
  - Baseline test: 447 regular tests + 4 E2E tests; catatan Pyright masih dalam proses.
  - Bagian lisensi MIT, open source/AI-built, dan legal disclaimer dipertahankan.

## Validasi

- Semua tautan file di README diperiksa terhadap keberadaan file aktual.
- Semua perintah `make` dan script diverifikasi terhadap `Makefile` dan `scripts/`.
- Jumlah test diverifikasi dengan `pytest --collect-only` (447 + 4 E2E).

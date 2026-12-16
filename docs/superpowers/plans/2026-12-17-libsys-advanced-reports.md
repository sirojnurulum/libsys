# Rencana: LibSys Advanced Reports, Scheduled Exports, Dashboard Analytics (W8)

Tanggal: 2026-12-17
Branch: `feat/core-ils`

## Tujuan

1. Menambah laporan lanjutan: ringkasan koleksi per lokasi, rekap sirkulasi bulanan,
   dan daftar anggota aktif dengan pinjaman terbuka.
2. Menambah jadwal ekspor laporan otomatis (`ReportSchedule`) beserta command
   `run_scheduled_exports`, email berlampiran, dan unit systemd timer.
3. Meningkatkan dasbor laporan dengan kartu KPI serta daftar jadwal read-only.

## Ruang Lingkup File

- `reports/models.py` (baru): model `ReportSchedule` + validasi slug/email.
- `reports/migrations/0001_report_schedule.py` (baru): migrasi tabel jadwal.
- `reports/admin.py` (baru): registrasi admin `ReportSchedule`.
- `reports/services.py`: slug laporan baru (`koleksi_lokasi`, `sirkulasi_bulanan`,
  `anggota_aktif`), builder laporan, dan service `run_scheduled_exports`.
- `reports/views.py`: KPI dasbor, tren 5 bulan, daftar jadwal di konteks.
- `reports/management/commands/run_scheduled_exports.py` (baru): command dengan `--now`.
- `templates/staff/reports_dashboard.html`: kartu KPI, tren bulanan, daftar jadwal.
- `deploy/libsys-reports.service`, `deploy/libsys-reports.timer` (baru): timer harian.
- `tests/test_reports.py`, `tests/test_report_schedules.py`: TDD RED → GREEN.
- Tidak ada route baru; slug baru memakai route yang sudah ada
  (`/staf/laporan/<slug>/`, `/staf/laporan/<slug>/ekspor/`). `reports/urls_extra.py`
  tidak dibuat.

## Definisi Laporan Baru

- `koleksi_lokasi` — header: Lokasi, Total Eksemplar, Tersedia, Dipinjam, Lainnya;
  dikelompokkan per `location_code`, urut lokasi. `Lainnya = total - tersedia - dipinjam`.
- `sirkulasi_bulanan` — header: Bulan (YYYY-MM), Jumlah Pinjam, Jumlah Kembali, Terlambat;
  mendukung filter `start`/`end` atas `checked_out_at`. Kembali dibucket berdasarkan
  bulan `returned_at`; terlambat melekat ke bulan pinjam (returned date > `due_at`,
  atau pinjaman terbuka dengan `due_at < hari ini`).
- `anggota_aktif` — header: Nomor Anggota, Nama, Kategori, Pinjaman Aktif, Terlambat;
  anggota `is_active=True` yang memiliki minimal satu pinjaman terbuka.

## Jadwal Ekspor

- Model `ReportSchedule`: `name` unik, `report_slug` (pilihan 9 slug), `export_format`
  (`xlsx`/`pdf`), `recipients` (teks email dipisah koma, boleh kosong), `frequency`
  (`daily`/`weekly`/`monthly`), `is_active`, `last_run_at`, timestamps.
- Aturan jatuh tempo: harian = tanggal lokal berganti; mingguan = selisih >= 7 hari;
  bulanan = bulan/tahun lokal berganti.
- Eksekusi: laporan dibangun via `get_report(slug, {})`, file ditulis ke
  `REPORT_EXPORT_DIR` (fallback `BASE_DIR / "exports"`), email dikirim dengan lampiran
  bila penerima ada memakai `EmailMessage` (karena `send_mail` tidak menerima lampiran),
  `last_run_at` diperbarui setelah sukses. Kegagalan satu jadwal dicatat dan tidak
  menghentikan jadwal lain.
- Output command: `Dibuat: N, Email: N, Dilewati: N, Gagal: N`.

## Dasbor

- KPI: `total_titles`, `total_items`, `available_items`, `active_patrons`, `open_loans`,
  `overdue_loans`, `outstanding_fines_cents`, `outstanding_fines` (format Rupiah).
- Testid wajib: `report-kpi-titles`, `report-kpi-items`, `report-kpi-patrons`,
  `report-kpi-open-loans`, `report-kpi-overdue`, `report-kpi-fines`, serta
  `report-card-<slug>` tetap dipertahankan.
- Tren `monthly_counts`: 5 bulan terakhir (termasuk bulan berjalan).
- Daftar jadwal read-only: `report-schedule-list` + `report-schedule-item`.

## Verifikasi

- RED: pytest gagal karena `reports.models` belum ada.
- GREEN: `POSTGRES_DB=libsys_w8 .venv/bin/pytest tests/test_reports.py tests/test_report_schedules.py -q`
  → 22 passed.
- `ruff check` pada file yang disentuh → bersih.
- `manage.py check` dan `makemigrations --check --dry-run` → tidak ada perubahan tertunda.

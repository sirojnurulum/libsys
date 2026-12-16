# Rencana Implementasi — Modul ERM / eHoldings / eUsage (Workstream W21)

## Ringkasan

Modul ERM tahap awal (Phase 3) mencakup **pengelolaan sumber daya elektronik**
(e-book, database, e-journal, situs web) beserta **informasi lisensi** dan
**pencatatan data penggunaan (eUsage) bulanan** per metrik. Staf berizin dapat
mengelola sumber daya dan data penggunaan; publik dapat melihat daftar sumber
daya aktif di halaman `/erm/`.

## Cakupan

- Model `ErmResource`, `EUsageRecord` + migrasi `0001_initial`.
- Service domain dengan transaksi atomik, penguncian baris (`select_for_update`),
  error domain `ErmError(code)`, upsert usage, ringkasan total, dan audit
  `core.audit.log_action`.
- Halaman staf: daftar (dengan filter jenis/status aktif/status lisensi + pencarian),
  tambah, detail (info lisensi, tabel penggunaan, ringkasan total, form tambah),
  ubah, hapus (POST), dan tambah data penggunaan (POST).
- Halaman publik `/erm/` (`public_erm_resources`) hanya menampilkan sumber daya aktif.
- Permission model Django untuk `erm`; peran `Pustakawan` mendapat seluruh permission
  erm, `Admin` otomatis semua, `Petugas Sirkulasi` tidak mendapat akses (403).
- Navigasi `templates/staff/_nav_erm.html` digating dengan
  `perms.erm.view_ermresource`.
- Admin registration `ErmResource` (inline `EUsageRecord`) dan `EUsageRecord`.
- Test otomatis `tests/test_erm.py`.

## Model Data (`erm/models.py`)

### ErmResource
`title` (max 255), `provider` (opsional), `resource_type`
(`e_book`/`database`/`e_journal`/`website`), `identifier` (opsional, ISSN/ISBN/URL),
`access_url` (`URLField`, opsional), `coverage_start_year` & `coverage_end_year`
(`PositiveSmallIntegerField`, nullable), `license_name` (opsional),
`license_start_date` & `license_end_date` (`DateField`, nullable), `license_status`
(`active`/`expiring`/`expired`/`cancelled`, default `active`), `annual_cost_cents`
(`PositiveIntegerField`, default 0), `notes`, `is_active` (default True),
`created_at`, `updated_at`; ordering `["title", "id"]`.

Batasan database (`CheckConstraint`):
- `coverage_end_year` null atau `>= coverage_start_year`
  (`erm_resource_coverage_year_order`).
- `license_end_date` null atau `>= license_start_date`
  (`erm_resource_license_date_order`).

Helper turunan: `license_state(today=None)` — `cancelled` bila status tersimpan
cancelled; `expired` bila `license_end_date < today`; `expiring` bila tanggal akhir
dalam 30 hari ke depan; selain itu status tersimpan. Properti `license_state_display`
memberi label Bahasa Indonesia.

### EUsageRecord
`resource` (FK `CASCADE`, `related_name="usage_records"`), `year`
(`PositiveSmallIntegerField`), `month` (`PositiveSmallIntegerField`), `metric`
(`searches`/`full_text_downloads`/`record_views`), `value` (`PositiveIntegerField`),
`created_at`, `updated_at`; ordering `["-year", "-month", "metric", "id"]`.

Batasan database:
- `CheckConstraint` `year >= 2000` (`erm_usage_year_gte_2000`).
- `CheckConstraint` `1 <= month <= 12` (`erm_usage_month_1_12`).
- `UniqueConstraint(resource, year, month, metric)`
  (`erm_usage_unique_resource_period_metric`).

## Service Domain (`erm/services.py`)

| Fungsi | Perilaku | Audit |
|--------|----------|-------|
| `create_resource(*, actor, ...)` | Validasi judul/tipe/urutan tahun & tanggal lisensi/biaya; buat resource | `erm.resource_create` |
| `update_resource(resource_id, *, actor, ...)` | Ubah resource (baris dikunci); argumen tak dikirim mempertahankan nilai lama; validasi sama | `erm.resource_update` |
| `delete_resource(resource_id, *, actor)` | Hapus resource (usage ikut cascade); audit ditulis sebelum delete dalam transaksi | `erm.resource_delete` |
| `record_usage(resource_id, year, month, metric, value, actor)` | Validasi resource, tahun >= 2000, bulan 1..12, metrik valid, nilai >= 0; upsert `update_or_create` | `erm.usage_record` |
| `usage_summary(resource)` | Total per metrik + `total` keseluruhan (menerima instance atau id) | — |

Kode error domain: `resource_not_found`, `title_required`, `invalid_resource_type`,
`invalid_coverage_year`, `invalid_coverage_range`, `invalid_license_date`,
`invalid_license_range`, `invalid_license_status`, `invalid_cost`, `invalid_year`,
`invalid_month`, `invalid_metric`, `invalid_value` — dipetakan ke pesan Bahasa
Indonesia di `views.py` (`ERROR_MESSAGES`).

## Route & View (`erm/urls_extra.py`, `erm/views.py`)

| Path | Nama URL | Method | Permission | Keterangan |
|------|----------|--------|------------|------------|
| `/erm/` | `public_erm_resources` | GET | publik | Daftar sumber daya aktif + filter jenis & pencarian `q` |
| `/staf/erm/` | `staff_erm_list` | GET | `erm.view_ermresource` | Daftar + filter `resource_type`, `is_active` (`1`/`0`), `license_status`, `q` |
| `/staf/erm/tambah/` | `staff_erm_create` | GET/POST | `erm.add_ermresource` | Form tambah sumber daya |
| `/staf/erm/<pk>/` | `staff_erm_detail` | GET | `erm.view_ermresource` | Detail lisensi, tabel penggunaan, ringkasan total, form tambah |
| `/staf/erm/<pk>/ubah/` | `staff_erm_edit` | GET/POST | `erm.change_ermresource` | Form ubah sumber daya |
| `/staf/erm/<pk>/hapus/` | `staff_erm_delete` | POST | `erm.delete_ermresource` | Hapus sumber daya |
| `/staf/erm/<pk>/penggunaan/tambah/` | `staff_erm_usage_add` | POST | `erm.add_eusagerecord` | Tambah/upsert data penggunaan |

Semua view staf memakai `staff_permission_required`; endpoint hapus & penggunaan
memakai `@require_POST` (GET oleh pengguna berizin → 405). Form & aksi dilindungi
CSRF. Pesan sukses Indonesia: "Sumber daya ERM berhasil ditambahkan/diperbarui/dihapus."
dan "Data penggunaan berhasil disimpan."

## Template (`templates/`)

- `staff/_nav_erm.html` — tautan "Sumber Daya ERM"
  (`data-testid="erm-nav-resources"`), hanya tampil bila `perms.erm.view_ermresource`.
- `staff/erm_resource_list.html` — form filter, tabel sumber daya, tautan tambah/detail/ubah.
- `staff/erm_resource_form.html` — form tambah/ubah sumber daya.
- `staff/erm_resource_detail.html` — ringkasan lisensi, ringkasan penggunaan, tabel
  penggunaan, form tambah penggunaan, tombol hapus.
- `opac/erm_list.html` — halaman publik (extends `patrons/base.html`) sumber daya aktif.

`data-testid` utama: `erm-title-input`, `erm-resource-type-select`,
`erm-license-status-select`, `erm-access-url-input`, `erm-resource-save-button`,
`erm-usage-year-input`, `erm-usage-month-input`, `erm-usage-metric-select`,
`erm-usage-value-input`, `erm-usage-add-button`, `erm-nav-resources`,
`erm-resource-add-link`, `erm-resource-row`, `erm-resource-edit-link`,
`erm-resource-detail-link`, `erm-resource-delete-button`, `erm-usage-row`,
`erm-usage-summary`, `erm-filter-search-input`, `erm-filter-resource-type-select`,
`erm-filter-active-select`, `erm-filter-license-status-select`,
`public-erm-search-input`, `public-erm-resource-type-select`,
`public-erm-resource-card`.

## Admin (`erm/admin.py`)

`ErmResourceAdmin` (inline `EUsageRecordInline`) dan `EUsageRecordAdmin`
terdaftar lewat `@admin.register`.

## Verifikasi

- `POSTGRES_DB=libsys_erm .venv/bin/python -m pytest tests/test_erm.py -q` → 11 lulus.
- `.venv/bin/ruff check erm tests/test_erm.py` → lulus.
- `.venv/bin/ruff format --check erm tests/test_erm.py` → rapi.
- `POSTGRES_DB=libsys_erm DEBUG=1 SECRET_KEY=dev-insecure-dev-only .venv/bin/python manage.py makemigrations erm --check --dry-run` → "No changes detected in app 'erm'".

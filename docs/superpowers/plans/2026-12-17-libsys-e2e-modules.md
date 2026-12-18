# Rencana Implementasi — Smoke Test E2E Playwright Modul Lainnya (W26)

## Ringkasan

Workstream W26 memperluas cakupan smoke test E2E Playwright dari 4 test awal
(`tests/e2e/test_smoke.py`) menjadi 14 test dengan menambahkan 10 test alur nyata di
browser untuk modul yang belum tercakup: Stocktake, OAI-PMH, Acquisitions, Serials,
Course Reserves, ILL, ERM/eHoldings, MARC21 & Authority, Reports & Audit, dan Notifications.

Semua test berada di `tests/e2e/test_modules_smoke.py` dan memakai fixture yang sudah ada
(`page`, `live_server`, channel Chrome, locale `id-ID`) tanpa mengubah kode aplikasi,
template, static, settings, URL, maupun test non-e2e.

## Cakupan

| # | Modul | Fungsi test | Alur yang diuji |
|---|-------|-------------|-----------------|
| 1 | Stocktake | `test_stocktake_create_scan_and_complete_smoke` | Login staf -> buat sesi stock opname -> scan barcode eksemplar -> selesaikan sesi (dialog dikonfirmasi) -> status `completed` terlihat |
| 2 | OAI-PMH | `test_oai_pmh_identify_formats_and_records_smoke` | Setup bibliografi via ORM -> `GET /oai/?verb=Identify`, `ListMetadataFormats`, `ListRecords&metadataPrefix=oai_dc` lewat `page.request` -> parse XML |
| 3 | Acquisitions | `test_acquisitions_vendor_po_receive_smoke` | Buat vendor -> buat PO -> tambah baris (2 eksemplar) -> pesan -> terima -> eksemplar otomatis dibuat |
| 4 | Serials | `test_serials_subscription_issue_receive_smoke` | Buat langganan -> buka detail -> tambah terbitan -> terima terbitan |
| 5 | Course Reserves | `test_course_reserves_create_and_public_list_smoke` | Buat mata kuliah -> tambah eksemplar cadangan -> verifikasi halaman publik `/reserve/` |
| 6 | ILL | `test_ill_request_ship_receive_and_return_smoke` | Buat permintaan -> kirim -> terima dengan jatuh tempo -> kembalikan |
| 7 | ERM/eHoldings | `test_erm_resource_usage_and_public_list_smoke` | Buat sumber daya ERM -> tambah data penggunaan -> verifikasi halaman publik `/erm/` |
| 8 | MARC21 & Authority | `test_authority_and_marc_export_import_smoke` | Buat authority -> ekspor MARC via `page.request` (cek bytes & header) -> impor berkas `.mrc` kecil lewat UI |
| 9 | Reports & Audit | `test_reports_dashboard_and_audit_log_smoke` | Dashboard `/staf/laporan/` memuat KPI -> aksi staf (tambah authority) -> `/staf/audit-log/` menampilkan entri & filter aksi |
| 10 | Notifications | `test_notification_log_page_smoke` | Setup `NotificationLog` via ORM -> `/staf/notifikasi/` memuat tabel, penerima, subjek, kanal |

## Strategi Test

- **TDD RED -> GREEN**: test ditulis lebih dulu untuk alur yang belum tercakup, lalu
  dijalankan sampai lulus tanpa mengubah kode aplikasi (fitur sudah tersedia dari
  workstream sebelumnya; kegagalan selector/aset akan diperbaiki di sisi test).
- **Data terisolasi**: setiap test memakai sufiks `uuid4().hex[:8]` untuk username staf,
  kode, nomor PO, barcode, ISBN, dan heading agar aman diulang.
- **Database test terpisah**: jalankan dengan `POSTGRES_DB=libsys_e2e` sehingga memakai
  database uji `test_libsys_e2e` (tidak menyentuh data pengembangan).
- **ORM setup**: `@pytest.mark.django_db(transaction=True)` dipakai untuk data awal
  (bibliografi, eksemplar, patron, log notifikasi) karena live server berjalan di proses
  terpisah dan harus melihat data yang sudah di-commit.
- **Selector stabil**: memakai `data-testid` yang sudah ada. Tidak ada template yang
  diubah. Untuk endpoint non-HTML (OAI-PMH dan ekspor MARC) verifikasi dilakukan lewat
  `page.request` dengan parsing XML/bytes. Form tanpa testid khusus tidak dijumpai;
  field form sudah memiliki `data-testid` dari workstream masing-masing.
- **Tanpa `sleep`**: seluruh penantian memakai `expect(...)` auto-retry dan
  `wait_for_url`, kecuali tidak ada kebutuhan menunggu buatan.
- **Dialog**: finalisasi stock opname memakai `page.on("dialog", ...)` untuk menerima
  konfirmasi browser.

## Selector & Kontrak UI yang Dipakai

- Stocktake: `stocktake-create-link`, `stocktake-name-input`, `stocktake-location-input`,
  `stocktake-submit-button`, `stocktake-scan-input`, `stocktake-scan-submit-button`,
  `stocktake-summary`, `stocktake-missing-list`, `stocktake-complete-button`,
  `stocktake-completed`.
- Acquisitions: `acquisition-vendor-add-link`, `acquisition-vendor-name-input`,
  `acquisition-vendor-contact-person-input`, `acquisition-vendor-email-input`,
  `acquisition-vendor-phone-input`, `acquisition-vendor-submit-button`,
  `acquisition-vendor-row`, `acquisition-po-create-link`, `acquisition-po-vendor-select`,
  `acquisition-po-number-input`, `acquisition-po-order-date-input`,
  `acquisition-po-submit-button`, `acquisition-po-status`, `acquisition-po-line-title-input`,
  `acquisition-po-line-isbn-input`, `acquisition-po-line-quantity-input`,
  `acquisition-po-line-unit-price-input`, `acquisition-po-line-add-button`,
  `acquisition-po-line-row`, `acquisition-po-total`, `acquisition-po-order-button`,
  `acquisition-po-receive-button`.
- Serials: `serial-subscription-add-link`, `serial-subscription-bib-select`,
  `serial-subscription-vendor-input`, `serial-subscription-issn-input`,
  `serial-subscription-frequency-select`, `serial-subscription-start-date-input`,
  `serial-subscription-claim-days-input`, `serial-subscription-active-checkbox`,
  `serial-subscription-submit-button`, `serial-subscription-row`,
  `serial-subscription-detail-link`, `serial-issue-volume-input`,
  `serial-issue-number-input`, `serial-issue-expected-date-input`,
  `serial-issue-add-button`, `serial-issue-row`, `serial-issue-status`,
  `serial-issue-receive-button`.
- Reserves: `reserve-course-add-link`, `reserve-course-code-input`,
  `reserve-course-name-input`, `reserve-course-instructor-input`,
  `reserve-course-department-input`, `reserve-course-semester-input`,
  `reserve-course-active-checkbox`, `reserve-course-submit-button`,
  `reserve-item-barcode-input`, `reserve-item-loan-days-input`,
  `reserve-item-add-button`, `reserve-item-row`, `reserve-public-course`,
  `reserve-public-item`.
- ILL: `ill-create-link`, `ill-patron-select`, `ill-title-input`, `ill-author-input`,
  `ill-isbn-input`, `ill-lender-input`, `ill-create-submit-button`, `ill-status`,
  `ill-ship-button`, `ill-due-date-input`, `ill-receive-button`, `ill-return-button`.
- ERM: `erm-resource-add-link`, `erm-title-input`, `erm-provider-input`,
  `erm-resource-type-select`, `erm-identifier-input`, `erm-license-status-select`,
  `erm-annual-cost-input`, `erm-active-checkbox`, `erm-resource-save-button`,
  `erm-resource-row`, `erm-resource-detail-link`, `erm-usage-year-input`,
  `erm-usage-month-input`, `erm-usage-metric-select`, `erm-usage-value-input`,
  `erm-usage-add-button`, `erm-usage-row`, `erm-usage-total-searches`,
  `public-erm-resource-card`.
- MARC/Authority: `authority-heading-input`, `authority-type-select`,
  `authority-source-input`, `authority-save-button`, `authority-list`,
  `marc-import-file-input`, `marc-import-submit-button`, `marc-import-result`.
- Reports/Audit: `report-kpi-section`, `report-kpi-titles`, `report-kpi-items`,
  `audit-log-table`, `audit-log-row`, `audit-action-input`, `audit-filter-submit-button`.
- Notifications: `notification-log-table`, `notification-channel`.
- Public: `/reserve/`, `/erm/`, `/oai/`, `/staf/katalog/marc/ekspor/`.

## Perintah Verifikasi

```bash
# Seluruh smoke test E2E (4 lama + 10 baru)
POSTGRES_DB=libsys_e2e .venv/bin/python -m pytest tests/e2e -m e2e -o addopts='' -q

# Hanya test modul baru
POSTGRES_DB=libsys_e2e .venv/bin/python -m pytest tests/e2e/test_modules_smoke.py -m e2e -o addopts='' -q

# Lint file test
.venv/bin/python -m ruff check tests/e2e
```

## Batasan & Catatan

- Tidak ada perubahan kode aplikasi, template, static, settings, URL, maupun test non-e2e.
- Screenshot kegagalan otomatis tersimpan di `playwright/screenshots/` lewat hook
  `pytest_runtest_makereport` di `tests/e2e/conftest.py`.
- Perintah WhatsApp tidak diuji lewat browser (sesuai lingkup; hanya halaman log
  notifikasi yang diuji).

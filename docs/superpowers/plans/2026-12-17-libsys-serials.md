# Rencana Implementasi — Modul Terbitan Berkala / Serials (Workstream W11)

## Ringkasan

Modul serials tahap awal (Phase 3) mencakup pengelolaan **langganan terbitan berkala**
(jurnal, majalah, surat kabar) beserta **daftar terbitan (issue)** dan siklus hidupnya:
diharapkan → diklaim → diterima/dilewati, termasuk aksi klaim terbitan terlambat.

## Cakupan

- Model `SerialSubscription`, `SerialIssue` + migrasi `0001_initial`.
- Service domain dengan transaksi atomik, penguncian baris (`select_for_update`), error domain
  `SerialError(code)`, dan audit `core.audit.log_action`.
- Halaman staf: daftar/tambah/ubah/detail langganan, tambah terbitan di halaman detail,
  aksi terima/lewati terbitan, dan tombol klaim semua terbitan terlambat.
- Management command `claim_serials` untuk penjadwalan klaim (cron/manual).
- Permission model Django untuk `serials`; peran `Pustakawan` mendapat seluruh permission
  serials, `Admin` otomatis semua, `Petugas Sirkulasi` tidak mendapat akses (403).
- Navigasi `templates/staff/_nav_serials.html` digating dengan
  `perms.serials.view_serialsubscription`.
- Test otomatis `tests/test_serials.py`.

## Model Data

### SerialSubscription
`bib` (FK `PROTECT` ke `catalog.BibliographicRecord`, `related_name="serial_subscriptions"`),
`vendor_name` (opsional), `issn` (opsional), `frequency`
(`monthly`/`quarterly`/`weekly`/`irregular`, default `monthly`), `start_date`, `end_date`
(nullable), `claim_after_days` (`PositiveSmallIntegerField`, default 7), `is_active`
(default True), `notes`, `created_at`, `updated_at`.

Batasan database (`CheckConstraint`): `end_date` null atau `end_date >= start_date`
(`serial_subscription_end_gte_start`).

### SerialIssue
`subscription` (FK `CASCADE`, `related_name="issues"`), `volume`, `issue_number`,
`expected_date`, `received_date` (nullable), `received_at` (nullable), `status`
(`expected`/`claimed`/`received`/`skipped`, default `expected`), `claimed_at` (nullable),
`notes`, `created_at`, `updated_at`. Properti/metode `is_overdue(today=None)`.

Batasan database: `UniqueConstraint(subscription, volume, issue_number)`
(`serial_issue_unique_volume_number`).

## Service Domain (`serials/services.py`)

| Fungsi | Perilaku | Audit |
|--------|----------|-------|
| `create_subscription` | Buat langganan; validasi bib, frekuensi, tanggal, batas klaim | `serial_subscription.create` |
| `update_subscription` | Ubah langganan (baris dikunci); validasi sama | `serial_subscription.update` |
| `add_issue` | Tambah terbitan pada langganan aktif & belum berakhir; validasi tanggal wajib, cegah duplikat volume+nomor | `serial_issue.create` |
| `receive_issue` | Transisi `expected`/`claimed` → `received`; isi `received_date` + `received_at` | `serial.issue_receive` |
| `skip_issue` | Transisi `expected`/`claimed` → `skipped` | `serial.issue_skip` |
| `claim_overdue_issues(now=None, *, actor=None)` | Tandai `claimed` terbitan `expected` dengan `expected_date < today - claim_after_days` pada langganan aktif & belum berakhir; kembalikan jumlah | `serial.issue_claim` |

Semua fungsi memakai `transaction.atomic()`. Kode error domain (`bib_not_found`,
`invalid_frequency`, `start_date_required`, `invalid_start_date`, `invalid_date_range`,
`invalid_claim_after_days`, `subscription_not_found`, `subscription_inactive`,
`subscription_ended`, `expected_date_required`, `invalid_expected_date`, `duplicate_issue`,
`issue_not_found`, `invalid_status`) dipetakan ke pesan Bahasa Indonesia di `views.py`
(`ERROR_MESSAGES`).

## Route & View Staf (`serials/urls_extra.py`, `serials/views.py`)

| Path | Nama URL | Method | Permission | Keterangan |
|------|----------|--------|------------|------------|
| `/staf/serials/` | `staff_serial_list` | GET | `serials.view_serialsubscription` | Daftar langganan + tombol klaim |
| `/staf/serials/tambah/` | `staff_serial_create` | GET/POST | `serials.add_serialsubscription` | Form langganan baru |
| `/staf/serials/klaim/` | `staff_serial_claim_all` | POST | `serials.change_serialsubscription` | Klaim semua terbitan terlambat |
| `/staf/serials/<pk>/` | `staff_serial_detail` | GET | `serials.view_serialsubscription` | Detail + daftar terbitan + form tambah |
| `/staf/serials/<pk>/ubah/` | `staff_serial_edit` | GET/POST | `serials.change_serialsubscription` | Form ubah langganan |
| `/staf/serials/<pk>/terbitan/tambah/` | `staff_serial_issue_add` | POST | `serials.change_serialsubscription` | Tambah terbitan |
| `/staf/serials/terbitan/<issue_pk>/terima/` | `staff_serial_issue_receive` | POST | `serials.change_serialsubscription` | Terima terbitan |
| `/staf/serials/terbitan/<issue_pk>/lewati/` | `staff_serial_issue_skip` | POST | `serials.change_serialsubscription` | Lewati terbitan |

Semua view memakai `staff_permission_required`; endpoint aksi memakai `@require_POST`
(GET oleh pengguna berizin → 405). Form & aksi dilindungi CSRF.

## Template (`templates/staff/`)

- `_nav_serials.html` — tautan "Langganan Terbitan" (`data-testid="serial-nav-subscriptions"`),
  hanya tampil bila `perms.serials.view_serialsubscription`.
- `serials_subscription_list.html` — tabel langganan, tautan tambah/detail/ubah, tombol klaim.
- `serials_subscription_form.html` — form tambah/ubah langganan.
- `serials_subscription_detail.html` — ringkasan langganan, tabel terbitan (tombol
  terima/lewati), form tambah terbitan.

`data-testid` utama: `serial-subscription-bib-select`, `serial-subscription-frequency-select`,
`serial-subscription-add-link`, `serial-subscription-edit-link`, `serial-issue-number-input`,
`serial-issue-add-button`, `serial-issue-receive-button`, `serial-issue-skip-button`,
`serial-claim-button`, `serial-nav-subscriptions`.

## Admin & Management Command

- `serials/admin.py`: `SerialSubscriptionAdmin` (inline `SerialIssueInline`) dan
  `SerialIssueAdmin` terdaftar lewat `@admin.register`.
- `serials/management/commands/claim_serials.py`: memanggil `claim_overdue_issues()` lalu
  mencetak `"<n> terbitan ditandai sebagai klaim."`.

## Verifikasi

- `POSTGRES_DB=libsys_serials .venv/bin/python -m pytest tests/test_serials.py -q` → 10 lulus.
- `.venv/bin/ruff check serials tests/test_serials.py` → lulus.
- `.venv/bin/ruff format --check` untuk file yang disentuh → rapi.
- `manage.py makemigrations serials --check --dry-run` → "No changes detected in app 'serials'".

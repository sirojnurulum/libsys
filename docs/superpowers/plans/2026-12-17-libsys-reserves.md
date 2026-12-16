# Rencana Implementasi — Course Reserves (Workstream W12)

## Ringkasan

Modul course reserve memungkinkan pustakawan menempatkan eksemplar fisik tertentu sebagai
**cadangan mata kuliah** dengan lama pinjam lebih pendek. Saat eksemplar tersebut dipinjam lewat
sirkulasi, jatuh tempo otomatis dibatasi oleh `loan_days` course reserve aktif (diambil yang
terpendek bila ada beberapa mata kuliah aktif). Halaman publik `/reserve/` menampilkan mata
kuliah aktif beserta eksemplar cadangan aktif dan ketersediaannya.

## Cakupan

- Model `Course` & `CourseReserve` + migrasi `0001_initial`.
- Service domain `reserves/services.py` dengan error `ReserveError(code)` dan audit
  `core.audit.log_action`: `course.create`, `course.update`, `reserve.add`, `reserve.remove`.
- View staf (daftar/buat/ubah mata kuliah, detail + tambah/hapus eksemplar cadangan) dengan
  permission `reserves.*` via `staff_permission_required`; view publik `/reserve/`.
- Integrasi `circulation.services.checkout_item` (dan `renew_loan`) dengan batas `loan_days`
  course reserve (impor lokal untuk menghindari circular import).
- Navigasi `templates/staff/_nav_reserves.html` digating `perms.reserves.view_course`.
- Admin Django untuk `Course` & `CourseReserve`; test `tests/test_reserves.py`.

## FSD (Functional Specification Document)

### 1. Mata kuliah (Course)

- Field: `code` (unik, maks 32), `name` (maks 150), `instructor`, `department`, `semester`,
  `is_active` (default `True`), timestamps. Urutan default `name, id`.
- `create_course(*, code, name, instructor="", department="", semester="", is_active=True, actor=None)`
  - kode/nama di-`strip`; kosong → `ReserveError("code_required")` / `ReserveError("name_required")`;
    kode sudah ada → `ReserveError("duplicate_code")`; sukses menulis audit `course.create`.
- `update_course(course_id, *, code, name, instructor="", department="", semester="", is_active=True, actor=None)`
  - course tidak ada → `ReserveError("course_not_found")`; kode milik course lain →
    `ReserveError("duplicate_code")`; sukses menulis audit `course.update`.

### 2. Eksemplar cadangan (CourseReserve)

- Field: `course` (FK CASCADE, `related_name="reserves"`), `item` (FK `catalog.Item` PROTECT,
  `related_name="course_reserves"`), `loan_days` (PositiveSmallInteger, default 2, validasi min 1),
  `notes`, `is_active` (default `True`), `added_by` (FK user SET_NULL), timestamps.
- Constraint database: `UniqueConstraint(course, item)` (`unique_course_reserve_item`) dan
  `CheckConstraint(loan_days >= 1)` (`course_reserve_loan_days_gte_1`).
- `add_reserve_item(course_id, item_id, loan_days=2, actor=None)`
  - course tidak ada → `course_not_found`; item tidak ada → `reserve_item_not_found`;
    `loan_days` bukan bilangan bulat 1..30 → `invalid_loan_days`; pasangan course+item sudah ada
    → `already_reserved`; sukses menulis audit `reserve.add` (metadata `reserve_id`, `course_id`,
    `item_id`, `loan_days`).
- `remove_reserve_item(reserve_id, actor=None)` — reserve tidak ada → `reserve_not_found`; menulis
  audit `reserve.remove` sebelum menghapus baris.
- `active_reserve_for_item(item, now=None)` — mengembalikan `CourseReserve` aktif (`is_active` dan
  `course.is_active`) dengan `loan_days` terkecil; `None` bila tidak ada.

### 3. Integrasi sirkulasi

- `checkout_item`: setelah kebijakan pinjam ditemukan, `loan_days = min(policy.loan_days,
  reserve.loan_days)` bila ada course reserve aktif untuk item; perhitungan due date tetap memakai
  `calculate_due_date(today, loan_days, holidays)`.
- `renew_loan`: `renewal_days = min(policy.renewal_days, reserve.loan_days)` bila ada course reserve
  aktif; due date baru dihitung dengan `calculate_due_date(today, renewal_days, holidays)`.
- Item tanpa reserve aktif / reserve nonaktif / mata kuliah nonaktif memakai kebijakan normal.

### 4. Halaman staf & publik

| Path | Name | Permission | Metode |
|------|------|------------|--------|
| `/staf/reserve/` | `staff_course_list` | `reserves.view_course` | GET |
| `/staf/reserve/baru/` | `staff_course_create` | `reserves.add_course` | GET/POST |
| `/staf/reserve/<pk>/` | `staff_course_detail` | `reserves.view_course` | GET |
| `/staf/reserve/<pk>/ubah/` | `staff_course_edit` | `reserves.change_course` | GET/POST |
| `/staf/reserve/<course_pk>/tambah/` | `staff_course_reserve_add` | `reserves.change_course` | POST |
| `/staf/reserve/eksemplar/<pk>/hapus/` | `staff_course_reserve_remove` | `reserves.change_course` | POST |
| `/reserve/` | `public_course_reserves` | publik | GET |

- Semua form memakai CSRF token; aksi tambah/hapus dilindungi `@require_POST` (GET → 405).
- Objek tidak ditemukan → 404; tanpa permission/anonim → 403/redirect login staf.
- Tambah eksemplar menerima input barcode eksemplar + lama pinjam (1..30 hari); error ditampilkan
  sebagai pesan flash Bahasa Indonesia.
- Halaman publik hanya menampilkan mata kuliah aktif yang punya minimal satu eksemplar cadangan
  aktif, lengkap dengan status ketersediaan (`Tersedia`/`Dipinjam` dsb.) serta lama pinjam.
- Form & aksi memakai `data-testid`:
  `reserve-course-code-input`, `reserve-course-name-input`, `reserve-course-instructor-input`,
  `reserve-course-department-input`, `reserve-course-semester-input`,
  `reserve-course-active-checkbox`, `reserve-course-submit-button`, `reserve-course-add-link`,
  `reserve-course-detail-link`, `reserve-course-edit-link`, `reserve-item-barcode-input`,
  `reserve-item-loan-days-input`, `reserve-item-add-button`, `reserve-item-remove-button`,
  `reserve-item-row`, `reserve-public-course`, `reserve-public-item`,
  `reserve-public-availability`, `reserves-nav-courses`.

### 5. Permission & peran

- Model `Course` & `CourseReserve` menghasilkan permission default Django (8 codename).
- `core/roles.py` (sudah dari persiapan): `Pustakawan` mendapat seluruh permission app `reserves`;
  `Admin` otomatis semua permission; `Petugas Sirkulasi` tidak mendapat akses (403).

## Langkah Implementasi

- [x] `reserves/models.py` — `Course`, `CourseReserve`, constraints, ordering.
- [x] `reserves/migrations/0001_initial.py` — digenerate via `makemigrations reserves`.
- [x] `reserves/services.py` — `ReserveError`, course CRUD, add/remove reserve item,
      `active_reserve_for_item`, audit.
- [x] `reserves/forms.py` — `CourseForm`, `ReserveItemForm` (label & pesan Indonesia, data-testid).
- [x] `reserves/views.py` + `reserves/urls_extra.py` — halaman staf & publik, permission, CSRF,
      405, 404, pesan flash.
- [x] `reserves/admin.py` — registrasi `Course` & `CourseReserve`.
- [x] `circulation/services.py` — batas `loan_days` course reserve pada `checkout_item` dan
      `renew_loan` (impor lokal `active_reserve_for_item`).
- [x] `templates/staff/_nav_reserves.html`, `templates/staff/reserves_course_list.html`,
      `templates/staff/reserves_course_form.html`, `templates/staff/reserves_course_detail.html`,
      `templates/opac/reserve_list.html`.
- [x] `tests/test_reserves.py` — RED → GREEN.

## Rencana Pengujian (`tests/test_reserves.py`)

1. CRUD course via service + validasi (`code_required`, `name_required`, `duplicate_code`,
   `course_not_found`) + audit `course.create`/`course.update` + ordering.
2. Tambah/hapus reserve item + validasi (`reserve_item_not_found`, `invalid_loan_days`,
   `already_reserved`, `course_not_found`, `reserve_not_found`) + audit `reserve.add` /
   `reserve.remove` (metadata).
3. `active_reserve_for_item`: memilih `loan_days` terkecil, mengabaikan reserve/mata kuliah
   nonaktif, `None` bila tidak ada.
4. Integrasi checkout: kebijakan 7 hari + reserve 2 hari → jatuh tempo 2 hari; item non-reserve
   tetap 7 hari; reserve 20 hari tidak memperpanjang (tetap 7); reserve nonaktif tidak membatasi;
   perpanjangan dibatasi reserve (`min(renewal_days, reserve.loan_days)`).
5. View staf: CRUD course, tambah/hapus eksemplar, validasi & pesan Indonesia, audit, data-testid.
6. Permission: anonim redirect, staf tanpa izin 403, `view_course` read-only (tombol aksi tidak
   tampil), 404 objek tidak ada, 405 metode salah, CSRF 403 tanpa token & sukses dengan token.
7. Halaman publik `/reserve/`: hanya mata kuliah aktif dengan cadangan aktif; status ketersediaan
   ditampilkan; course/item nonaktif tidak muncul.
8. Constraint: unique (course, item), check `loan_days >= 1`, validator `MinValueValidator(1)`,
   `ProtectedError` saat item dihapus, cascade saat course dihapus.
9. Navigasi `_nav_reserves.html` digating `view_course`; peran Pustakawan dapat semua permission
   reserves, Petugas Sirkulasi 403; model terdaftar di admin.

## Verifikasi

- `POSTGRES_DB=libsys_reserves .venv/bin/pytest tests/test_reserves.py -q` → **10 passed**.
- `POSTGRES_DB=libsys_reserves .venv/bin/pytest tests/test_checkout.py tests/test_checkin.py
  tests/test_holds_renewals.py tests/test_hold_expiry.py tests/test_circulation_rules.py
  tests/test_manual_fine.py tests/test_fine_settings.py tests/test_holidays.py -q` → **62 passed**.
- `.venv/bin/ruff check reserves tests/test_reserves.py circulation/services.py` → All checks passed.
- `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_reserves .venv/bin/python
  manage.py check` → no issues.
- `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_reserves .venv/bin/python
  manage.py makemigrations --check --dry-run reserves` → No changes detected.

## Catatan Integrasi

Integrator sudah menambahkan `"reserves"` ke `INSTALLED_APPS` di `libsys/settings.py`,
`libsys/urls.py` sudah memuat `reserves.urls_extra`, `templates/staff/base.html` sudah
meng-`include` `staff/_nav_reserves.html`, dan `core/roles.py` sudah memberi Pustakawan seluruh
permission app `reserves`.

# Rencana Implementasi — Interlibrary Loan / ILL (Workstream W13)

## Ringkasan

Modul Interlibrary Loan (ILL) tahap Phase 3 mencakup pencatatan **permintaan peminjaman koleksi
dari perpustakaan lain (lender)** untuk anggota, siklus status permintaan
(`requested` → `shipped` → `received` → `returned` / `cancelled`), serta halaman staf untuk
mengelola permintaan tersebut. Koleksi ILL bersifat eksternal sehingga tidak ditautkan langsung
ke `Loan` lokal; jejak aktivitas dicatat di `AuditLog`.

## Cakupan

- Model `IllRequest` + migrasi `ill/migrations/0001_initial.py`.
- Service domain `ill/services.py` dengan transaksi atomik, `select_for_update()`, error domain
  `IllError(code)`, validasi waktu, dan audit `core.audit.log_action`.
- Form `ill/forms.py`: form pengajuan (hanya anggota aktif) dan form penerimaan (tanggal jatuh
  tempo).
- Halaman staf: daftar + filter status, form pengajuan, detail dengan tombol aksi per status
  (kirim, terima dengan `due_date`, kembalikan, batal) memakai POST + CSRF.
- Permission Django app `ill` (`view_illrequest`, `add_illrequest`, `change_illrequest`);
  `Pustakawan` & `Admin` mendapat semua permission via `core/roles.py`, `Petugas Sirkulasi`
  tidak mendapat akses.
- Navigasi `templates/staff/_nav_ill.html` digating dengan `perms.ill.view_illrequest`.
- Registrasi admin `IllRequestAdmin` di `ill/admin.py`.
- Test otomatis `tests/test_ill.py`.

## Model Data

### IllRequest

| Field | Tipe | Keterangan |
|-------|------|------------|
| `patron` | FK `patrons.Patron`, `PROTECT`, `related_name="ill_requests"` | Anggota pengaju |
| `title` | `CharField(255)` | Judul koleksi (wajib) |
| `author` | `CharField(255, blank=True)` | Penulis |
| `isbn` | `CharField(32, blank=True)` | ISBN |
| `lender_name` | `CharField(150, blank=True)` | Nama perpustakaan penyedia |
| `status` | `CharField(20, choices)` default `requested` | `requested`/`shipped`/`received`/`returned`/`cancelled` |
| `requested_at` | `DateTimeField(default=timezone.now)` | Waktu permintaan dibuat |
| `shipped_at` | `DateTimeField(null=True, blank=True)` | Waktu dikirim lender |
| `received_at` | `DateTimeField(null=True, blank=True)` | Waktu diterima perpustakaan |
| `due_date` | `DateField(null=True, blank=True)` | Tanggal jatuh tempo pengembalian |
| `returned_at` | `DateTimeField(null=True, blank=True)` | Waktu dikembalikan ke lender |
| `notes` | `TextField(blank=True)` | Catatan petugas |
| `created_by` | FK `auth.User`, `SET_NULL`, null/blank | Petugas pembuat |
| `created_at`, `updated_at` | `DateTimeField(auto_now_add/auto_now)` | Timestamp |

Meta:
- `ordering = ["-created_at", "-id"]` (permintaan terbaru tampil lebih dulu).
- `CheckConstraint` `ill_due_date_requires_received`: `due_date IS NULL OR received_at IS NOT NULL`
  — tanggal jatuh tempo hanya boleh terisi bila koleksi sudah diterima.

Label status Indonesia: Diminta / Dikirim / Diterima / Dikembalikan / Dibatalkan.

## Service Domain (`ill/services.py`)

Semua fungsi memakai `transaction.atomic()`, mengunci baris dengan `select_for_update()`, dan
menerima `now` timezone-aware (naive → `ValueError`; default `timezone.now()`). Tanggal lokal
memakai `timezone.localdate(now)`.

| Fungsi | Transisi | Error | Audit |
|--------|----------|-------|-------|
| `create_request` | buat `requested`, isi `requested_at` | `patron_not_found`, `invalid_title`, `patron_inactive`, `patron_expired`, `patron_restricted` | `ill.create` (metadata `patron_id`, `title`) |
| `mark_shipped` | `requested` → `shipped`, isi `shipped_at` | `request_not_found`, `invalid_status` | `ill.ship` (`previous_status`) |
| `mark_received` | `shipped` → `received`, isi `received_at`, `due_date` | `request_not_found`, `invalid_status`, `invalid_due_date` | `ill.receive` (`due_date`) |
| `mark_returned` | `received` → `returned`, isi `returned_at` | `request_not_found`, `invalid_status` | `ill.return` |
| `cancel_request` | `requested`/`shipped` → `cancelled` | `request_not_found`, `invalid_status` | `ill.cancel` (`previous_status`) |

Aturan validasi:
- `create_request`: judul di-strip dan wajib tidak kosong; anggota harus ada, `is_active`,
  `membership_expires_at >= tanggal lokal hari ini`, dan tidak punya restriksi aktif.
- `mark_received`: `due_date` wajib berupa tanggal valid (boleh string ISO) dan
  `due_date >= tanggal lokal saat diterima`; selain itu `IllError("invalid_due_date")`.
- Transisi di luar tabel di atas ditolak dengan `IllError("invalid_status")` tanpa mengubah data
  ataupun menambah audit.

## Form (`ill/forms.py`)

- `IllRequestForm` (ModelForm `patron`, `title`, `author`, `isbn`, `lender_name`, `notes`):
  queryset anggota hanya `is_active=True`; label & pesan error Bahasa Indonesia; `data-testid`:
  `ill-patron-select`, `ill-title-input`, `ill-author-input`, `ill-isbn-input`,
  `ill-lender-input`, `ill-notes-input`.
- `IllReceiveForm`: `due_date` wajib (widget `type="date"`,
  `data-testid="ill-due-date-input"`).

## Rute & View (`ill/urls_extra.py`, `ill/views.py`)

| Path | Name | Permission | Metode |
|------|------|------------|--------|
| `/staf/ill/` (+ `?status=`) | `staff_ill_list` | `ill.view_illrequest` | GET |
| `/staf/ill/baru/` | `staff_ill_create` | `ill.add_illrequest` | GET, POST |
| `/staf/ill/<pk>/` | `staff_ill_detail` | `ill.view_illrequest` | GET |
| `/staf/ill/<pk>/kirim/` | `staff_ill_ship` | `ill.change_illrequest` | POST |
| `/staf/ill/<pk>/terima/` | `staff_ill_receive` | `ill.change_illrequest` | POST |
| `/staf/ill/<pk>/kembalikan/` | `staff_ill_return` | `ill.change_illrequest` | POST |
| `/staf/ill/<pk>/batal/` | `staff_ill_cancel` | `ill.change_illrequest` | POST |

- Semua view memakai `@staff_permission_required(...)`; aksi memakai `@require_POST`
  (GET → 405, pk tidak ada → 404, tanpa izin/anggota → 403).
- Aksi POST mengembalikan redirect ke detail dengan pesan flash Bahasa Indonesia; error form/domain
  dipetakan lewat `ERROR_MESSAGES`.
- `data-testid` utama: `ill-create-link`, `ill-request-row`, `ill-request-detail-link`,
  `ill-filter-<status>`, `ill-filter-all`, `ill-status`, `ill-ship-button`,
  `ill-receive-button`, `ill-due-date-input`, `ill-return-button`, `ill-cancel-button`,
  `ill-create-submit-button`, `ill-form-error`.

## Template & Navigasi

- `templates/staff/ill_list.html`, `ill_form.html`, `ill_detail.html` (semua memperluas
  `staff/base.html`, label & pesan Bahasa Indonesia, `{% csrf_token %}` pada form POST).
- `templates/staff/_nav_ill.html`: tautan `Permintaan ILL` (`data-testid="ill-nav-requests"`)
  hanya tampil bila `perms.ill.view_illrequest`.

## Test (`tests/test_ill.py`)

- `create_request`: default field, timestamp, audit `ill.create`, validasi `patron_not_found`,
  `invalid_title`, `patron_inactive`, `patron_expired`, `patron_restricted`.
- State machine `ship → receive → return` + timestamp + audit, validasi `due_date`
  (wajib, tanggal lampau, format salah), `receive` dari `requested` ditolak.
- Pembatalan dari `requested`/`shipped`, transisi tidak valid dari `cancelled`/`received`/
  `returned`, `request_not_found` untuk id tidak ada.
- Constraint database `due_date` tanpa `received_at` → `IntegrityError`, FK `PROTECT`,
  ordering, registrasi admin, label status Indonesia.
- View: 403 staf tanpa izin, 403 anggota, 403 staf hanya-lihat pada create/aksi, 404 pk tidak ada,
  405 GET pada aksi, 403 CSRF tanpa token, peran Pustakawan/Admin/Sirkulasi.
- Alur view: daftar kosong, filter status, form create validasi & sukses, detail tombol per status,
  pesan flash Indonesia, filter status tidak dikenal diabaikan.
- Partial navigasi `_nav_ill.html` digating permission.

## Catatan Integrasi

`ill` belum terdaftar di `INSTALLED_APPS` (`libsys/settings.py`) karena berada di luar kepemilikan
workstream ini; integrasi cukup menambahkan `"ill"` ke `INSTALLED_APPS`. Untuk verifikasi lokal
sementara dipakai settings shim di luar repo yang mengimpor `libsys.test_settings` lalu menambah
`"ill"`.

## Verifikasi

```bash
POSTGRES_DB=libsys_ill .venv/bin/pytest tests/test_ill.py
.venv/bin/ruff check ill tests/test_ill.py
DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_ill \
  .venv/bin/python manage.py makemigrations --check --dry-run ill
```

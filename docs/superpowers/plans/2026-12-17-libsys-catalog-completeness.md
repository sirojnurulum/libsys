# LibSys Catalog Staff Completeness Implementation Plan (Workstream W9)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Melengkapi modul katalog untuk staf: CRUD catatan bibliografi dan eksemplar fisik langsung dari panel staf (sebelumnya hanya lewat Django Admin), unggah sampul (cover) dengan penyajian publik di OPAC, audit log untuk seluruh aksi, serta perlindungan penghapusan data yang punya riwayat pinjam.

**Architecture:** Route tambahan diekspor dari `catalog/urls_extra.py` (sudah di-include oleh `libsys/urls.py`) agar tidak mengubah file utama. Form Django (`catalog/forms.py`) memakai label Indonesia dan `data-testid` untuk pengujian. View di `catalog/views.py` memakai `staff_permission_required`, `log_action`, dan `transaction.atomic` mengikuti pola modul `digital`. Model `BibliographicRecord` mendapat field `cover_file`; berkas sampul disajikan publik lewat view `opac_cover`.

**Tech Stack:** Django 5.2, PostgreSQL (SearchVector tetap dipakai di `save()`), Django Templates, Pillow (ImageField), pytest.

## Global Constraints

- UI & pesan Bahasa Indonesia; komentar penjelasan Bahasa Indonesia; identifier/kode English.
- Semua elemen interaktif baru punya `data-testid` stabil dan label aksesibel.
- Jangan commit/push; jangan menyentuh file di luar kepemilikan workstream.
- Test memakai database terpisah (`POSTGRES_DB=libsys_cat`).
- Penghapusan hanya via POST; kegagalan `ProtectedError` ditangkap dan ditampilkan sebagai pesan, bukan 500.
- Berkas sampul lama dihapus saat diganti/dihapus agar tidak yatim; kegagalan penghapusan storage tidak menggagalkan aksi utama.

## Spesifikasi Fungsional (Ringkas)

- **CRUD Bibliografi**: staf dengan `catalog.add/change/delete_bibliographicrecord` dapat menambah, mengubah, dan menghapus judul. Form memuat judul, pengarang, penerbit, tahun terbit, bahasa, ISBN, subjek, DDC, ringkasan, URL sampul, dan unggah sampul. Hapus POST-only; judul yang memiliki item dengan riwayat pinjaman (FK `Loan` PROTECT) ditolak dengan pesan Indonesia.
- **CRUD Eksemplar**: staf dengan `catalog.add/change/delete_item` dapat menambah eksemplar pada judul, mengubah data eksemplar (barcode unik, jenis, lokasi, kondisi, status, harga pengganti dalam sen), dan menghapusnya. Hapus POST-only; eksemplar dengan riwayat pinjaman ditolak dengan pesan Indonesia.
- **Audit**: setiap aksi mencatat `log_action` dengan action `bib_create`, `bib_update`, `bib_delete`, `item_create`, `item_update`, `item_delete` di dalam transaksi (ikut rollback bila delete gagal).
- **Sampul**: field `cover_file = ImageField(upload_to="covers/", blank=True)` pada `BibliographicRecord`. View publik `/katalog/<int:pk>/cover/` menyajikan berkas dengan `FileResponse` dan content type sesuai ekstensi, 404 bila tidak ada; nama file pada header hanya basename. Detail OPAC menampilkan `<img data-testid="opac-cover-image">` hanya bila sampul ada.
- **Navigasi & Indeks**: tautan `Tambah Judul` di indeks katalog (`catalog-bib-add-link`) dan nav `_nav_catalog.html` (`staff-nav-catalog-add`) bergerbang `perms.catalog.add_bibliographicrecord`. Tautan ubah/hapus/tambah eksemplar di indeks bergerbang permission masing-masing.

## Tasks

### Task 1: Test RED CRUD Staf & Sampul

**Files:** `tests/test_catalog_staff.py` (baru)

- [x] Test permission: anonim redirect ke login staf, anggota 403, staf tanpa izin 403, staf hanya-lihat 403 untuk semua endpoint mutasi.
- [x] Test tautan tambah di indeks & nav hanya tampil dengan izin `add_bibliographicrecord`.
- [x] Test CRUD bibliografi: form create (testid input/tombol, label Judul), POST invalid tanpa record, POST valid + audit `bib_create`, tampilan link indeks, form edit terisi, POST edit + audit `bib_update`, hapus GET 405, hapus POST + audit `bib_delete`.
- [x] Test CRUD eksemplar: form create (testid), POST valid terhubung bib + audit `item_create`, barcode duplikat ditolak (200, tanpa record baru), link indeks, form edit, POST edit + audit `item_update`, hapus GET 405, hapus POST + audit `item_delete`.
- [x] Test proteksi hapus: item dan bib dengan riwayat `Loan` menghasilkan pesan "tidak dapat dihapus", data tetap ada, audit delete di-rollback, tanpa 500.
- [x] Test sampul: unggah PNG via `SimpleUploadedFile` tersimpan di `covers/`; view publik mengembalikan content-type `image/png` dan bytes sesuai; header disposisi inline tanpa path folder; detail OPAC menampilkan `opac-cover-image`; tanpa sampul → 404 dan gambar tidak tampil; update tanpa unggah mempertahankan sampul; unggah baru menghapus file lama; hapus judul menghapus file sampul.
- [x] Jalankan test RED sebelum implementasi (7 gagal karena route/field belum ada).

### Task 2: Model, Form, Migration

**Files:** `catalog/models.py`, `catalog/forms.py` (baru), `catalog/migrations/0005_bibliographicrecord_cover_file.py` (baru)

- [x] Tambah `cover_file = models.ImageField(upload_to="covers/", blank=True)` beserta komentar Indonesia.
- [x] Buat `BibliographicRecordForm` dan `ItemForm` dengan label Indonesia dan widget ber-`data-testid` (`catalog-bib-*-input`, `catalog-bib-cover-input`, `catalog-item-*-input`, select, tombol di template).
- [x] Generate migration `0005_bibliographicrecord_cover_file.py` via `manage.py makemigrations catalog`.

### Task 3: View, Route, Audit

**Files:** `catalog/views.py`, `catalog/urls_extra.py`

- [x] `staff_bib_create` (`/staf/katalog/baru/`, izin `add_bibliographicrecord`), `staff_bib_edit` (`/staf/katalog/<pk>/ubah/`, `change_...`), `staff_bib_delete` (`/staf/katalog/<pk>/hapus/`, `delete_...`, POST-only).
- [x] `staff_item_create` (`/staf/katalog/<pk>/eksemplar/baru/`, izin `add_item`), `staff_item_edit` (`/staf/katalog/eksemplar/<pk>/ubah/`, `change_item`), `staff_item_delete` (`/staf/katalog/eksemplar/<pk>/hapus/`, `delete_item`, POST-only).
- [x] Audit `log_action` untuk keenam aksi di dalam `transaction.atomic`; `ProtectedError` ditangkap dengan pesan Indonesia tanpa 500.
- [x] Bersihkan sampul lama saat diganti/dihapus setelah commit/save; kegagalan storage diabaikan (`except OSError`).
- [x] View publik `opac_cover` (`/katalog/<pk>/cover/`) dengan `FileResponse`, content type via `mimetypes`, 404 bila sampul/berkas tidak ada, nama file basename aman.
- [x] Daftarkan semua route di `catalog/urls_extra.py` (nama: `opac_cover`, `staff_bib_create`, `staff_bib_edit`, `staff_bib_delete`, `staff_item_create`, `staff_item_edit`, `staff_item_delete`).

### Task 4: Template

**Files:** `templates/staff/_nav_catalog.html`, `templates/staff/catalog_index.html`, `templates/staff/catalog_form.html` (baru), `templates/staff/item_form.html` (baru), `templates/opac/detail.html`

- [x] Nav `_nav_catalog.html`: tautan `staff-nav-catalog-add` bergerbang `perms.catalog.add_bibliographicrecord`.
- [x] Indeks katalog: pertahankan tautan impor/ekspor dan komentar lama; tambah tautan tambah judul, ubah/hapus judul, tambah/ubah/hapus eksemplar dengan testid dan gating permission.
- [x] Form bibliografi (`Multipart/form-data`) dan form eksemplar (create/edit) dengan tombol `catalog-bib-save-button` / `catalog-item-save-button` serta tautan kembali.
- [x] Detail OPAC: tampilkan `opac-cover-image` hanya bila `record.cover_file` ada.

### Task 5: Verifikasi

- [x] `POSTGRES_DB=libsys_cat .venv/bin/pytest tests/test_catalog_staff.py -q` — 8 passed.
- [x] `POSTGRES_DB=libsys_cat .venv/bin/pytest tests/test_catalog.py tests/test_opac.py tests/test_excel.py -q` — 26 passed.
- [x] `.venv/bin/ruff check` pada file yang disentuh — bersih.
- [x] `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_cat .venv/bin/python manage.py check` — no issues; `makemigrations --check --dry-run` — no changes detected.

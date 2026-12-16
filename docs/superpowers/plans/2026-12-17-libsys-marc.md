# LibSys MARC21 Import/Ekspor & Kendali Authority Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menyediakan pertukaran data katalog standar MARC21 (ISO 2709) bagi staf — impor berkas `.mrc` menjadi `BibliographicRecord`, ekspor seluruh katalog menjadi `.mrc` — serta model `Authority` (kendali heading nama/subjek) dengan CRUD staf, audit, dan permission.

**Architecture:** Parser/encoder MARC21 murni di `catalog/marc.py` memakai pustaka standar Python (tanpa dependency baru): dataclass `MarcRecord`, `parse_marc`, `encode_marc`, `to_bib_fields`, `from_bib`. Model `Authority` ditambahkan di `catalog/models.py` + migrasi `0006_authority.py`. View staf di `catalog/views.py` (route di `catalog/urls_extra.py`, sudah di-include `libsys/urls.py`) memakai `staff_permission_required`, `log_action`, `transaction.atomic`. Form `AuthorityForm` di `catalog/forms.py`. Template baru `templates/staff/marc_import.html`, `authority_list.html`, `authority_form.html`; nav ditambahkan di `templates/staff/_nav_catalog.html`.

**Tech Stack:** Django 5.2, PostgreSQL, Django Templates, pytest, ruff.

## Global Constraints

- UI & pesan Bahasa Indonesia; komentar penjelasan Bahasa Indonesia; identifier/kode English.
- Semua elemen interaktif baru punya `data-testid` stabil dan label aksesibel.
- Jangan commit/push; jangan menyentuh file di luar kepemilikan workstream.
- Test memakai database terpisah (`POSTGRES_DB=libsys_marc`); pytest membuat test DB sendiri.
- Tanpa dependency baru; hanya pustaka standar Python.

## Spesifikasi Fungsional (Ringkas)

- **`catalog/marc.py`:**
  - `MarcError(ValueError)` dengan `code = "invalid_marc"` (`str(exc) == "invalid_marc"`).
  - `MarcRecord(leader="", control_fields: dict[str, str], data_fields: list[tuple[tag, ind1, ind2, list[(code, value)]]])`.
  - `parse_marc(data: bytes) -> list[MarcRecord]`: parse record berurutan berdasarkan leader (panjang record 5 digit posisi 0-4, base address 5 digit posisi 12-16), directory 12 karakter (tag 3, panjang 4, start 5), field kontrol 001-009 tanpa indikator/subfield, delimiter subfield `0x1F`, field terminator `0x1E`, record terminator `0x1D`; validasi batas/truncated/format → `MarcError("invalid_marc")`; decode UTF-8 dengan fallback latin-1.
  - `encode_marc(record) -> bytes`: hitung directory/offset/panjang ASCII, nilai UTF-8, leader 24 karakter valid (default `00000nam a2200000 a 4500`), urut tag.
  - `to_bib_fields(record) -> dict`: title `245 $a+$b` (buang ` /:;` di akhir), author `100 $a` fallback `700`, publisher `264/260 $b`, tahun 4 digit dari `$c`, language `041 $a` (`ind`→Indonesia, `eng`→English, `ara`→Arabic, fallback raw), isbn `020 $a` tanpa qualifier & spasi, ddc `082 $a`, subjects `650 $a` join `"; "`, summary `520 $a`.
  - `from_bib(bib) -> MarcRecord`: leader valid 24 karakter, `001` = pk, `020` isbn, `041` kode bahasa, `082` ddc, `100` author, `245` title, `264` publisher/tahun, `520` summary, `650` subjek dipecah koma/titik koma; roundtrip mempertahankan metadata utama.
- **Model `Authority`:** `heading` (max 255), `heading_type` choices personal/corporate/subject/uniform, `see_also` (blank), `source` (blank), `created_at`, `updated_at`; unique `(heading, heading_type)`; ordering `heading`; terdaftar di admin.
- **View & route (`catalog/urls_extra.py`):**
  - `/staf/katalog/marc/impor/` nama `staff_marc_import`, GET/POST, izin `catalog.add_bibliographicrecord`; upload `.mrc` field `file`, buat `BibliographicRecord` untuk judul non-kosong, lewati ISBN duplikat & judul kosong, hitung created/skipped/errors, audit `catalog.marc_import`.
  - `/staf/katalog/marc/ekspor/` nama `staff_marc_export`, GET, izin `catalog.view_bibliographicrecord`; unduh semua bib sebagai `.mrc` (`application/marc`, `attachment`).
  - `/staf/katalog/authority/` nama `staff_authority_list` (GET list + POST create, `view_authority` + `add_authority`), `/baru/` nama `staff_authority_create` (`add_authority`), `/<pk>/ubah/` nama `staff_authority_edit` (`change_authority`), `/<pk>/hapus/` nama `staff_authority_delete` (`delete_authority`, POST saja → GET 405); audit `authority.create/update/delete`.
- **UI:** data-testid `marc-import-file-input`, `marc-import-submit-button`, `marc-import-error`, `marc-import-result`, `marc-export-link`, `authority-heading-input`, `authority-save-button`, `authority-delete-button`; nav `_nav_catalog.html`: `staff-nav-marc-import` (gating `add_bibliographicrecord`) dan `staff-nav-authority` (gating `view_authority`).

## Tasks

### Task 1: Test RED

**Files:** `tests/test_marc.py` (baru)

- [x] Test encode leader 24 karakter & panjang/base address valid, parse multi-record + roundtrip UTF-8, fallback latin-1 untuk byte non-UTF8.
- [x] Test `MarcError("invalid_marc")` untuk data kosong, leader pendek, panjang bukan angka, record terpotong/truncated, leader tanpa isi.
- [x] Test `to_bib_fields` ekstraksi lengkap, fallback `700`/`260`, bahasa tak dikenal raw, ISBN kotor, field kosong.
- [x] Test `from_bib` leader 24 karakter, `001` pk, tag wajib, pemecahan subjek koma/titik koma, roundtrip metadata.
- [x] Test view impor (permission, form/testid, create + audit, skip duplikat ISBN & judul kosong, file hilang/rusak).
- [x] Test view ekspor (permission, content-type `application/marc`, attachment `.mrc`, parse hasil bytes).
- [x] Test authority (unique constraint + ordering, CRUD + audit, duplikat → error validasi, 404, 405 GET hapus, permission per aksi, route form tambah).
- [x] Test gating nav `staff-nav-marc-import` / `staff-nav-authority` dan registrasi admin.
- [x] Jalankan test RED sebelum implementasi (gagal: `ModuleNotFoundError: catalog.marc`).

### Task 2: Parser/Encoder MARC21

**Files:** `catalog/marc.py` (baru)

- [x] `MarcError`, `MarcRecord`, `parse_marc`, `encode_marc`, `to_bib_fields`, `from_bib` sesuai spesifikasi di atas.

### Task 3: Model Authority, Migrasi, Admin

**Files:** `catalog/models.py` (tambah `Authority` saja), `catalog/migrations/0006_authority.py` (baru), `catalog/admin.py`

- [x] Model `Authority` dengan choices, unique constraint `unique_authority_heading_type`, ordering `heading`.
- [x] Migrasi `0006_authority.py`; `makemigrations catalog --check --dry-run` → no changes.
- [x] Registrasi `AuthorityAdmin` (list_display, list_filter, search_fields).

### Task 4: Form, View, Route, Template, Nav

**Files:** `catalog/forms.py`, `catalog/views.py`, `catalog/urls_extra.py`, `templates/staff/_nav_catalog.html`, `templates/staff/marc_import.html` (baru), `templates/staff/authority_list.html` (baru), `templates/staff/authority_form.html` (baru)

- [x] `AuthorityForm` dengan label Indonesia & data-testid.
- [x] `staff_marc_import`, `staff_marc_export`, `staff_authority_list/create/edit/delete` dengan permission guard, pesan Indonesia, audit, dan `transaction.atomic`.
- [x] Route ditambahkan di `catalog/urls_extra.py` dengan komentar Indonesia.
- [x] Template & nav sesuai kontrak data-testid/gating.

### Task 5: Verifikasi

- [x] `POSTGRES_DB=libsys_marc .venv/bin/pytest tests/test_marc.py -q` — 28 passed.
- [x] `POSTGRES_DB=libsys_marc .venv/bin/pytest tests/test_catalog.py tests/test_catalog_staff.py tests/test_opac.py tests/test_excel.py -q` — 34 passed.
- [x] `.venv/bin/ruff check catalog/marc.py catalog/models.py catalog/views.py catalog/forms.py catalog/urls_extra.py catalog/admin.py catalog/migrations/0006_authority.py tests/test_marc.py` — bersih.
- [x] `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_marc .venv/bin/python manage.py check` — no issues.

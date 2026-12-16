# LibSys Impor Katalog via ISBN Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menyediakan impor judul katalog otomatis bagi staf berdasarkan ISBN: layanan `catalog/isbn.py` memvalidasi ISBN dan mengambil metadata dari Open Library dengan fallback Google Books, lalu view staf membuat `BibliographicRecord`, mencatat audit, dan menolak duplikat.

**Architecture:** Service murni di `catalog/isbn.py` memakai pustaka standar (`urllib.request`, tanpa dependency baru) dengan `opener` yang bisa diinjeksi agar mudah diuji tanpa jaringan. View `staff_isbn_import` di `catalog/views.py` (route di `catalog/urls_extra.py`, sudah di-include oleh `libsys/urls.py`) memakai form `IsbnImportForm` di `catalog/forms.py`, decorator `staff_permission_required("catalog.add_bibliographicrecord")`, `log_action`, dan `transaction.atomic`. Template baru `templates/staff/isbn_import.html` mewarisi `staff/base.html`; tautan nav ditambahkan di `templates/staff/_nav_catalog.html`.

**Tech Stack:** Django 5.2, PostgreSQL (`SearchVector` di `save()`), Django Templates, pytest, ruff.

## Global Constraints

- UI & pesan Bahasa Indonesia; komentar penjelasan Bahasa Indonesia; identifier/kode English.
- Semua elemen interaktif baru punya `data-testid` stabil dan label aksesibel.
- Jangan commit/push; jangan menyentuh file di luar kepemilikan workstream.
- Test memakai database terpisah (`POSTGRES_DB=libsys_isbn`); pytest membuat test DB sendiri.
- Tanpa dependency baru; hanya pustaka standar Python (`urllib.request`, `json`, `re`).

## Spesifikasi Fungsional (Ringkas)

- **Normalisasi ISBN:** `normalize_isbn(value)` membuang spasi/tanda hubung, uppercase `X`, memvalidasi panjang 10/13 dan checksum ISBN-10/ISBN-13; tidak valid → `IsbnLookupError("invalid_isbn")`.
- **Lookup:** `lookup_isbn(isbn, *, opener=..., timeout=5)` mencoba Open Library `https://openlibrary.org/isbn/{isbn}.json` (header User-Agent), lalu fallback Google Books `https://www.googleapis.com/books/v1/volumes?q=isbn:{isbn}` bila gagal/404/judul kosong. Hasil berupa dict `title, author, publisher, publication_year, language, isbn, subjects, summary`. Kedua sumber tanpa judul → `not_found`; error jaringan/timeout/JSON → `lookup_failed`.
- **View staf:** `/staf/katalog/impor-isbn/` nama `staff_isbn_import`, izin `catalog.add_bibliographicrecord`. GET menampilkan form ISBN. POST memvalidasi ISBN, mengecek duplikat `BibliographicRecord.objects.filter(isbn=normalized).exists()` → pesan "ISBN sudah ada di katalog." tanpa membuat record, lalu memanggil `lookup_isbn`, membuat `BibliographicRecord` (tahun terbit di-parse int valid atau null), mencatat audit `catalog.isbn_import` dengan metadata `{"isbn": normalized}`, `messages.success`, dan redirect ke `staff_catalog_index`. Error lookup ditampilkan sebagai pesan Indonesia dengan status 200.
- **UI:** Form ber-`data-testid` `isbn-import-input`, `isbn-import-submit-button`, `isbn-import-error`, `isbn-import-result`; nav `staff-nav-isbn-import` bergerbang `perms.catalog.add_bibliographicrecord`.

## Tasks

### Task 1: Test RED

**Files:** `tests/test_isbn_import.py` (baru)

- [x] Test normalisasi & checksum ISBN-10/ISBN-13 valid dan invalid (termasuk `X`, spasi, tanda hubung).
- [x] Test `lookup_isbn` parse Open Library (authors `name`/`author_name`, publisher list/string, `publish_date`, languages, subjects, description string/dict, isbn) dengan fake response context-manager.
- [x] Test fallback Google Books (404 Open Library, title kosong Open Library), parse `volumeInfo`, `industryIdentifiers`.
- [x] Test kedua sumber kosong → `not_found`; `URLError`/`TimeoutError`/JSON rusak → `lookup_failed`; ISBN invalid tidak memanggil opener.
- [x] Test view: anonim redirect login, member 403, staf tanpa izin 403, staf hanya-lihat 403; GET form & nav gate; sukses membuat bib + audit; duplikat → error tanpa lookup/tanpa record baru; error lookup menampilkan pesan Indonesia; ISBN invalid/kosong ditolak; tahun terbit tidak valid → null.
- [x] Jalankan test RED sebelum implementasi (gagal karena `catalog.isbn` belum ada).

### Task 2: Service ISBN

**Files:** `catalog/isbn.py` (baru)

- [x] `IsbnLookupError(code)` dengan atribut `code`.
- [x] `normalize_isbn` validasi checksum ISBN-10 (`% 11`) dan ISBN-13 (`% 10`).
- [x] `lookup_isbn` dengan opener runtime yang mudah di-monkeypatch, header User-Agent, timeout diteruskan, error ditangkap (`HTTPError`/`URLError`/`TimeoutError`/`OSError`/`ValueError`/`KeyError`/`TypeError`), fallback Google Books, klasifikasi `not_found` vs `lookup_failed`.

### Task 3: Form, View, Route, Template, Nav

**Files:** `catalog/forms.py`, `catalog/views.py`, `catalog/urls_extra.py`, `templates/staff/isbn_import.html` (baru), `templates/staff/_nav_catalog.html`

- [x] `IsbnImportForm` dengan label "ISBN" dan widget `data-testid="isbn-import-input"`.
- [x] View `staff_isbn_import` dengan `@staff_permission_required("catalog.add_bibliographicrecord")`, `@require_http_methods(["GET", "POST"])`, cek duplikat sebelum lookup, parses tahun terbit, create dalam `transaction.atomic`, audit `catalog.isbn_import`, pesan error Indonesia.
- [x] Route `staf/katalog/impor-isbn/` nama `staff_isbn_import` di `catalog/urls_extra.py` (komentar lama dipertahankan).
- [x] Template `staff/isbn_import.html` (extends `staff/base.html`) dengan testid input, submit, error, result.
- [x] Nav `_nav_catalog.html`: tautan `staff-nav-isbn-import` di dalam gating `perms.catalog.add_bibliographicrecord` yang sudah ada.

### Task 4: Verifikasi

- [x] `POSTGRES_DB=libsys_isbn .venv/bin/pytest tests/test_isbn_import.py -q` — 32 passed.
- [x] `POSTGRES_DB=libsys_isbn .venv/bin/pytest tests/test_catalog.py tests/test_catalog_staff.py tests/test_opac.py -q` — 23 passed.
- [x] `.venv/bin/ruff check catalog/isbn.py catalog/views.py catalog/forms.py catalog/urls_extra.py tests/test_isbn_import.py` — bersih.
- [x] `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_isbn .venv/bin/python manage.py check` — no issues.

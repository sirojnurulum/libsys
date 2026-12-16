# LibSys Search, Facet OPAC & Audit Log Viewer Implementation Plan (Workstream W4)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Memperkaya pencarian OPAC dengan facet (pengarang, subjek, tahun, jenis item), menambahkan fallback trigram PostgreSQL ketika full-text search tidak menemukan hasil untuk query salah ketik, dan menyediakan halaman staf untuk melihat audit log dengan filter aksi.

**Architecture:** Semua perubahan terpusat di `catalog` (view OPAC, `search.py`, migration ekstensi `pg_trgm`) dan `core` (view audit log + route via `urls_extra.py`). Template OPAC dan staf diperbarui tanpa mengubah layout milik workstream lain. Pencarian FTS tetap menjadi jalur utama; trigram hanya fallback saat FTS kosong.

**Tech Stack:** Django 5.2, PostgreSQL (`pg_trgm`, `SearchQuery`, `TrigramSimilarity`, `TrigramWordSimilarity`), Django Templates, pytest.

## Global Constraints

- UI Bahasa Indonesia; komentar penjelasan Bahasa Indonesia; identifier/kode English.
- Semua elemen interaktif baru punya `data-testid` stabil dan label aksesibel.
- Jangan commit/push; jangan menyentuh file di luar kepemilikan workstream.
- Test memakai database terpisah (`POSTGRES_DB=libsys_w4`).
- Metadata audit log wajib di-escape (aman XSS).

## Tasks

### Task 1: OPAC Facets

**Files:** `catalog/views.py`, `templates/opac/search.html`, `tests/test_opac.py`

- Tambah query param `author` (exact), `subject` (icontains), `year` (exact), `item_type` (filter item terkait + distinct) yang bisa dikombinasikan dengan `q`, `language`, `available`.
- Context: `authors` (unik terurut, dibatasi), `subjects` (pecah koma/titik koma, dedup, terurut, dibatasi), `years` (desc), `item_types` (`Item.Type.choices`), plus nilai terpilih (`selected_author`, `selected_subject`, `selected_year`, `selected_item_type`).
- Template: select berlabel + testid `opac-author-select`, `opac-subject-select`, `opac-year-select`, `opac-item-type-select`; nilai filter dipertahankan; tautan paginasi membawa seluruh parameter filter.
- Test: opsi facet, tiap filter, kombinasi filter, paginasi mempertahankan facet, duplikasi bib dicegah.

### Task 2: Trigram Fallback (`pg_trgm`)

**Files:** `catalog/migrations/0004_enable_pg_trgm.py`, `catalog/search.py`, `tests/test_catalog.py`

- Migration `TrigramExtension()` di app `catalog`.
- `search_records`: FTS tetap utama; bila FTS kosong untuk query non-kosong, fallback ke kemiripan trigram (judul, plus pengarang/subjek) di atas ambang wajar, urut similarity menurun lalu `id`.
- Test: query typo `"Pythn"` menemukan `"Pemrograman Python Modern"`, record tak mirip tidak ikut, query tak relevan tetap kosong, perilaku FTS lama tidak berubah.

### Task 3: Audit Log Viewer

**Files:** `core/views.py` (tambah view di akhir), `core/urls_extra.py`, `templates/staff/_nav_core.html`, `templates/staff/audit_log.html`, `tests/test_audit_log.py`

- View `staff_audit_log` dengan `@staff_permission_required("core.view_auditlog")`, 100 entri terbaru (`select_related("actor")`, urut `-created_at`, `-id`), filter `action` icontains via query param.
- Route `/staf/audit-log/` nama `staff_audit_log`.
- Template mewarisi `staff/base.html`: tabel testid `audit-log-table`, baris `audit-log-row`, metadata JSON ter-escape, form filter testid `audit-action-input` / `audit-filter-submit-button`.
- Nav `_nav_core.html` bergerbang `perms.core.view_auditlog` dengan testid `staff-nav-audit-log`.
- Test: anonim redirect, member 403, staf tanpa izin 403, staf berizin 200 melihat entri, filter aksi, metadata XSS aman, limit 100, nav bergerbang.

### Task 4: Verifikasi

- `POSTGRES_DB=libsys_w4 .venv/bin/pytest tests/test_opac.py tests/test_catalog.py tests/test_audit_log.py tests/test_core.py -q`
- `.venv/bin/ruff check` pada semua file yang disentuh.
- `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_w4 .venv/bin/python manage.py check` dan `makemigrations --check --dry-run`.

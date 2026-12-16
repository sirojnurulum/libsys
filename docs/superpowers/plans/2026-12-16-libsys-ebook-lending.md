# LibSys E-Book Lending Implementation Plan (Plan 8)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:test-driven-development (or subagent-driven-development). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tambahkan peminjaman e-book (kuota salinan paralel, batas waktu, pengembalian) yang membatasi akses baca/stream e-book berlisensi aktif.

**Architecture:** Model `EbookLicense` (OneToOne `EbookAsset`) dan `EbookLoan` di app `digital`; logika di `digital/lending.py`; view anggota untuk pinjam/kembali; form staf untuk lisensi; integrasi gate di `ebook_read` dan `ebook_stream` tanpa memutus akses e-book tanpa lisensi aktif.

**Tech Stack:** Django 5.2, PostgreSQL, Django Templates; pytest + pytest-django.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md` (§4 alur 6, §5 Fase 2 e-book lending, §6 EbookLicense/EbookLoan, §7 keamanan).

## Global Constraints
- UI/pesan Bahasa Indonesia; kode/identifier English; pertahankan komentar Bahasa Indonesia yang sudah ada.
- Uang tidak relevan; waktu UTC-aware, tampil Asia/Jakarta.
- TDD: test RED dulu, implementasi minimal, GREEN.
- Tanpa commit/push kecuali user meminta.
- E-book tetap hanya dapat dibaca/di-stream dari jaringan dalam perpustakaan dan tanpa unduh.

## Review Focus
1. Kuota salinan paralel & race borrow bersamaan.
2. Loan kedaluwarsa tidak bisa membaca dan tidak menyandera kuota.
3. Gate reader/stream untuk e-book berlisensi aktif; e-book tanpa lisensi aktif tetap seperti sebelumnya.
4. Ownership pengembalian loan (IDOR).
5. Validasi input form lisensi (min 1) & audit.

### Task 1: Models + services + migration
- `EbookLicense`: ebook OneToOne related_name `license`, concurrent_loans (>=1 default 1), loan_days (>=1 default 7), is_active default True, timestamps.
- `EbookLoan`: ebook FK PROTECT related_name `loans`, patron FK PROTECT related_name `ebook_loans`, borrowed_at, due_at, returned_at null, timestamps; partial unique `(ebook, patron)` where returned_at null.
- `digital/lending.py`: `LendingError(code)`, `borrow_ebook`, `return_ebook`, `has_active_loan`, `active_license_for`.
- Tests service + concurrency.

### Task 2: Gate reader/stream + detail/account UI + views/urls
- `ebook_read`/`ebook_stream` cek `active_license_for` dan `has_active_loan`; 403 pesan pinjam dulu bila belum.
- `ebook_detail` context license/active_loan; form pinjam/kembali.
- `member_account` context `ebook_loans` aktif; section e-book dipinjam + tombol kembali.
- URL `/ebook/<pk>/pinjam/` name `ebook_borrow`, `/akun/ebook/<loan_id>/kembali/` name `ebook_return`.
- Tests view/reader/stream.

### Task 3: Staff license form + audit + list link
- `EbookLicenseForm` fields concurrent_loans, loan_days, is_active; validasi min 1.
- View `/staf/ebook/<pk>/lisensi/` name `staff_ebook_license` perm `digital.change_ebookasset`; audit `ebook.license_update`.
- Template `staff/ebook_license_form.html`; link `ebook-license-link` di `staff/ebook_list.html`.
- Tests permission/validasi/audit.

### Final Verification
`pytest -q`, `ruff check .`, `manage.py check`, `makemigrations --check --dry-run`; reviewer independen; fix Critical/Important.

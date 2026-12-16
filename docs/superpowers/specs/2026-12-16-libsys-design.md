# Desain: LibSys — Sistem Perpustakaan Skala Nasional (Satu Lokasi Pusat)

- **Tanggal**: 2026-12-16
- **Repo**: `git@github.com:sirojnurulum/libsys.git` (lisensi MIT)
- **Status**: Disetujui user 2026-12-16; rencana implementasi bertahap dimulai dari `docs/superpowers/plans/2026-12-16-libsys-core-ils.md`

> **Amandemen 2026-12-17:** Fitur kontrol komputer pengunjung/kiosk (workstation, sesi, agen kiosk, booking PC, waitlist, heartbeat/perintah) dihapus dari lingkup produk. Komputer ruang perpustakaan dibiarkan bebas dipakai pengunjung. Semua referensi kiosk di bawah ini bersifat historis dan bukan lagi bagian dari aplikasi.


## 1. Intent & Kenapa

Membangun sistem manajemen perpustakaan (ILS) berbasis web untuk **satu perpustakaan pusat skala nasional** dengan pengguna umum dan petugas perpustakaan. Tujuannya:

1. Menggantikan alur manual/spreadsheet untuk katalog, eksemplar, keanggotaan, sirkulasi, denda, dan laporan dengan aturan operasional yang dijalankan sistem.
2. Memberi pemustaka katalog online (OPAC) yang cepat dan mandiri, termasuk akses koleksi digital e-book.
3. Mengelola komputer publik untuk pengunjung (browsing, OPAC, e-book) dengan sesi yang dikendalikan petugas dari satu dashboard.
4. Menyediakan paritas fitur administrasi terhadap ILS kelas atas (Koha, FOLIO, Evergreen) secara bertahap — dimulai dari inti yang benar daripada banyak modul setengah jadi.

Yang membedakan proyek ini: gabungan **ILS + perpustakaan digital + manajemen workstation publik** dalam satu sistem terintegrasi, dirancang untuk volume tinggi satu gedung (bukan SaaS multi-cabang).

## 2. Goals, Non-Goals, Anti-Goals

### Goals
- Operasi sirkulasi harian yang cepat, dapat diaudit, dan benar secara aturan (kebijakan pinjam per kategori anggota & jenis koleksi, denda, antrean reservasi).
- OPAC publik yang mudah dipakai, mendukung pencarian relevan + facet, ketersediaan real-time, dan aksesibilitas.
- Koleksi digital e-book (PDF/EPUB) dengan kontrol akses dan, di fase berikutnya, batas peminjaman.
- Dashboard petugas untuk memantau dan mengendalikan PC pengunjung (sesi, batas waktu, kunci/buka, restart/logoff, peta status).
- Jejak audit lengkap untuk aksi staf; privasi riwayat baca pemustaka sebagai default aman.
- Deployable on-prem di server lokal gedung (Docker Compose), tanpa ketergantungan cloud wajib.

### Non-Goals (untuk fase yang direncanakan sekarang)
- Multi-cabang, konsorsium, transit antar lokasi, union catalog nasional.
- Program regulasi nasional: legal deposit/serah simpan, bibliografi nasional, agensi ISBN/ISSN/ISMN, web archiving.
- DRM e-book komersial penuh; hanya kontrol akses/watermark dan kuota pinjam sederhana di fase 2.
- Aplikasi mobile native (mulai dari web responsif/PWA).
- Microservices, Kubernetes, event streaming.

### Anti-Goals (jika terjadi, desain dianggap gagal)
- Mencampur metadata judul dengan data eksemplar fisik.
- Aturan pinjam/denda di-hardcode tersebar di UI.
- Petugas mengubah data kritis tanpa audit trail.
- Riwayat baca pemustaka tersimpan/terekspos tanpa opt-in.
- Kontrol PC bergantung pada asumsi jaringan yang sempurna atau agen tanpa autentikasi.
- Berburu fitur dengan membangun semua modul sekaligus sebelum alur inti terbukti.

## 3. Keputusan yang Sudah Diambil

| Keputusan | Pilihan | Alasan |
|---|---|---|
| Bahasa & framework backend | **Python + Django (rilis LTS terbaru saat mulai)** | CRUD relasional berat, admin, auth, permission, migrasi sudah bawaan |
| Database | **PostgreSQL** | Transaksi, constraint, partial index, FTS + `pg_trgm` |
| UI | **Django Templates + HTMX + Alpine.js + Tailwind CSS**, server-rendered | Ringan, tanpa SPA, cukup untuk tabel/form; PWA menyusul |
| Backoffice staf | **Django Admin** dikustomisasi, plus halaman kerja khusus | Hemat effort; sirkulasi & kiosk tetap butuh layar kerja sendiri |
| Pencarian | PostgreSQL FTS + trigram | Cukup untuk fase awal; Meilisearch/Typesense hanya jika terukur kurang |
| Background job | Management command + cron/systemd timer; Celery/Redis belakangan | YAGNI; reminder & laporan tidak butuh queue di fase 1 |
| E-book | PDF/EPUB, viewer di browser (`pdf.js`/`epub.js`), storage S3-compatible atau disk lokal | Tanpa DRM di fase 1; kuota pinjam di fase 2 |
| Kontrol PC pengunjung | **Agen kiosk** (Python service di tiap PC) + dashboard web petugas | Aplikasi web tak bisa kontrol OS; agen native diperlukan |
| Deploy | **Docker Compose** di server lokal (Gunicorn + Nginx + PostgreSQL) | On-prem, mudah dirawat; cloud opsional kemudian |
| Bahasa aplikasi | Bahasa Indonesia (i18n disiapkan) | Pengguna umum & petugas Indonesia |
| Skala lokasi | **Satu lokasi perpustakaan pusat** | Menyederhanakan model cabang; skema tetap siap multi-lokasi nanti |
| Lisensi | MIT (sudah ada di repo) | Dipertahankan |

### Klarifikasi yang Sudah Dijawab (2026-12-16)

1. **Denda, pengali, blokir, hilang/rusak** — Admin punya **halaman pengaturan denda** untuk menentukan nominal denda dan mekanisme pengali hitungannya (tarif harian, pengali, masa tenggang, batas maksimal, ambang blokir, dan restriksi manual). Detail di §4 dan §6.
2. **Pendaftaran & login anggota** — Anggota **didaftarkan oleh petugas** (tidak ada pendaftaran mandiri di fase 1). Login OPAC/anggota memakai nomor anggota atau email + password yang diatur/diaktivasi petugas. OPAC terbuka untuk internet publik (pengunjung tanpa login tetap bisa mencari). Area staf hanya internal.
3. **E-book** — **Tidak boleh diunduh** dan **hanya bisa diakses dari komputer di dalam perpustakaan** (jaringan gedung/PC kiosk). Dibaca streaming di browser oleh anggota yang login; file tanpa URL publik langsung; viewer menonaktifkan unduh/cetak dan memberi watermark identitas anggota.
4. **Privasi riwayat baca** — Mengikuti rekomendasi: riwayat pribadi hanya disimpan jika anggota opt-in; setelah item kembali dan tidak ada denda/tunggakan, kaitan pinjaman ke anggota dianonimkan sehingga laporan agregat tetap jalan. Petugas hanya melihat pinjaman aktif/tunggakan.
5. **Skala** — Mengikuti asumsi rekomendasi: ~500 ribu judul / 1 juta eksemplar, ~200 ribu anggota, ~50 PC kiosk, puncak ~2.000 pengunjung OPAC bersamaan. Target load test mengacu pada angka ini.

## 4. Arsitektur & Modul

Pendekatan: **modular monolith** — satu aplikasi Django dengan batas modul/aplikasi Django yang jelas:

- `catalog` — bibliographic record, eksemplar, authority (fase 3), import.
- `patrons` — anggota, kategori, kebijakan, kartu, privasi.
- `circulation` — loan, hold, fine, payment, kalender libur.
- `digital` — e-book, koleksi digital, akses/loan, viewer.
- `kiosk` — workstation, sesi, kebijakan, agen & perintah, dashboard petugas.
- `notifications` — template & pengiriman email/WhatsApp (job terjadwal).
- `reports` — query agregat, ekspor Excel/PDF, laporan terjadwal.
- `core` — audit log, RBAC, pengaturan sistem, job runner.

Prinsip:
- **Bibliographic record ≠ item.** Judul = metadata; eksemplar = unit fisik dengan barcode, lokasi rak, kondisi, status.
- **Kebijakan data-driven.** `LoanPolicy` per kategori anggota × jenis koleksi (lama pinjam, maks pinjam, maks perpanjangan, denda/hari, masa tenggang, blokir perpanjangan jika ada hold).
- **Idempotensi endpoint scan.** Checkout/check-in menerima kunci idempotensi; duplikat tidak mengubah state.
- **Waktu**: simpan UTC, tampilkan Asia/Jakarta; due date memperhitungkan kalender hari libur.
- **Uang**: integer dalam sen (rupiah), bukan float.
- **Audit log** untuk aksi staf dan perubahan data kritical.
- **RBAC granular**: Admin, Pustakawan (katalog), Petugas Sirkulasi, Petugas Kiosk, Anggota; permission eksplisit (mis. `can_adjust_fines`).
- **Kiosk terpisah dari web publik**: agen berkomunikasi via API terautentikasi (token per perangkat) lewat LAN; dashboard petugas mengirim perintah.

### Alur utama yang wajib benar
1. **Checkout**: validasi anggota aktif, item lendable, tidak diblokir hold/restriksi, **tidak terkena aturan blokir** (total denda tunggakan ≥ ambang atau jumlah item terlambat > batas — ambang dapat dikonfigurasi admin), hitung due date via policy (memperhitungkan hari libur), catat loan, kembalikan respons cepat (< 300 ms target server-side).
2. **Check-in**: tutup loan, hitung denda keterlambatan, picu antrean hold (jika ada), tangani status hilang/rusak. **Anonimisasi privasi**: jika anggota tidak opt-in riwayat dan tidak ada denda/tunggakan, kosongkan kaitan `patron` pada loan setelah return (statistik agregat tetap dihitung dari data yang tersisa).
3. **Perhitungan denda** (dikelola dari halaman pengaturan admin, per kategori anggota × jenis koleksi):
   - Rumus dasar: `denda = min(fine_cap_cents, max(0, hari_terlambat - grace_days) × fine_per_day_cents × fine_multiplier)`.
   - Admin mengatur: nominal tarif harian, **pengali (multiplier)**, masa tenggang, batas maksimal denda, ambang blokir denda, batas jumlah item terlambat, serta default biaya pengganti item hilang/rusak (bisa ditimpa per eksemplar lewat `replacement_price_cents`).
   - Restriksi manual (`PatronRestriction`): alasan, dibuat oleh, tanggal kedaluwarsa; tercatat di audit log.
4. **Hold/reservasi**: antrean di level judul, masa berlaku di rak, notifikasi siap diambil.
5. **Perpanjangan**: cek batas perpanjangan, hold aktif, keterlambatan.
6. **E-book**: petugas upload/terbitkan (file disimpan privat, bukan URL publik); hanya anggota yang login dari **komputer di dalam jaringan perpustakaan** (CIDR jaringan gedung/PC kiosk tepercaya) yang bisa membuka viewer streaming di browser; tombol unduh/cetak dinonaktifkan, tidak ada endpoint unduh untuk publik, dan watermark identitas anggota ditampilkan; fase 2 menambah kuota pinjam paralel & masa pinjam.
7. **Registrasi anggota**: hanya petugas yang membuat akun (data diri, kategori, masa berlaku, kartu QR); petugas mengatur/mengaktifkan password awal atau token aktivasi; anggota login memakai nomor anggota/email + password.
8. **Sesi kiosk**: pengunjung login via kartu/QR atau sesi tamu dari petugas → agen mengunci desktop ke sesi → hitung mundur, petugas bisa perpanjang/pesan/restart → habis waktu auto-lock/logout → sesi berikutnya bersih. Jika server tak terjangkau, agen tetap menegakkan batas waktu lokal dan bisa dibuka oleh admin lokal; status disinkronkan saat koneksi pulih.
9. **Notifikasi**: job terjadwal menghasilkan reminder H-1, keterlambatan, hold-ready, dengan template per jenis & rate limit.

## 5. Cakupan Bertahap

### Fase 1 — Fondasi (MVP)
- Katalog + eksemplar (barcode/QR, lokasi, kondisi, status), import/export Excel, cover.
- Keanggotaan (kategori, kartu QR, masa berlaku, import, **didaftarkan petugas**; login nomor anggota/email + password), petugas & RBAC, audit log.
- Sirkulasi lengkap: pinjam, kembali, perpanjangan, reservasi/hold, denda, kebijakan pinjam, kalender libur, **halaman pengaturan denda di admin** (nominal, pengali, masa tenggang, batas maksimal, ambang blokir, restriksi manual).
- OPAC: pencarian + facet, ketersediaan, halaman akun anggota (riwayat pinjam sesuai opt-in, perpanjang/reservasi); dapat diakses internet publik.
- Laporan dasar: sirkulasi, koleksi, anggota, keterlambatan, denda, buku populer; ekspor Excel/PDF.
- Notifikasi email (reminder/overdue/hold-ready) via job terjadwal; WhatsApp gateway opsional.
- E-book dasar: koleksi, upload PDF/EPUB, viewer streaming di browser, **hanya dari komputer dalam jaringan perpustakaan, tanpa unduh**, kontrol akses + watermark anggota.
- Kiosk dasar: daftar PC & status, sesi pengunjung dengan batas waktu (login kartu/QR atau tamu), kunci/buka layar, restart/logoff/shutdown, peta PC di dashboard petugas, agen Python (Windows service/Linux daemon).
- Deploy Docker Compose, backup database, monitoring dasar (Sentry/log).

### Fase 2 — Kedalaman
- Booking PC + antrean, perpanjangan dengan kuota harian, kebijakan browsing (mode terbatas/whitelist vs browsing umum), kuota cetak (integrasi print server).
- Peminjaman e-book: kuota salinan paralel, batas waktu, watermark; OAI-PMH/Dublin Core untuk repositori sederhana.
- Stock opname dengan scanner; import ISBN/API katalog (Google Books/Open Library); label barcode/QR cetak.
- PWA/offline read-only untuk OPAC; laporan lanjutan & jadwal ekspor; dashboard analitik.
- Pembayaran denda online (hosted page) opsional.

### Fase 3 — Paritas ILS kelas atas
- Acquisitions (vendor, anggaran, PO, penerimaan, faktur), Serials (langganan, check-in, klaim).
- Authority control, MARC21 import/export, Z39.50/SRU copy cataloging.
- ILL/resource sharing; course reserves bila relevan.
- SSO OIDC/SAML/LDAP, SIP2/self-check kiosk, ERM/eHoldings/eUsage (COUNTER).
- Multi-lokasi/cabang & transit (skema sudah disiapkan, fitur menyusul).

### Fase 4 — Program nasional (hanya jika masuk mandat, perlu keputusan terpisah)
- Legal deposit, bibliografi nasional, agensi ISBN/ISSN/ISMN, union catalog, preservasi digital/web archiving.

## 6. Model Data Awal (ringkas)

Entitas inti (semua punya `created_at`/`updated_at`; tambah `organization_id`/`location_id` hanya jika multi-lokasi dibutuhkan kelak — untuk sekarang satu lokasi):

- `BibliographicRecord`: title, author(s), publisher, year, language, isbn/issn, subjects, ddc, summary, cover, metadata JSON (siap MARC).
- `Item`: bib FK, barcode unik, location_code, condition, status (`available`, `on_loan`, `on_hold_shelf`, `in_transit`, `missing`, `lost`, `damaged`, `processing`), `replacement_price_cents` (opsional, menimpa default policy).
- `Patron`: member_no unik, nama, kontak, kategori, status aktif, masa berlaku, `history_retention_opt_in`; pendaftaran oleh petugas (tidak ada self-register fase 1).
- `StaffUser` / role & permission Django; `AuditLog` (aktor, aksi, entitas, metadata JSON, waktu).
- `LoanPolicy`: kategori, item_type, loan_days, max_items, max_renewals, renewal_days, `fine_per_day_cents`, `fine_multiplier` (pengali), `fine_grace_days`, `fine_cap_cents`, `block_fine_threshold_cents`, `block_overdue_count`, default `replacement_price_cents`, `block_renew_on_hold`. Semua dapat diatur lewat halaman pengaturan denda admin (plus Django Admin/validasi).
- `PatronRestriction`: patron, alasan, dibuat_oleh, dibuat_pada, `expires_at`, dicabut_oleh/waktu; tercatat di audit.
- `Loan`: item, patron, checked_out_at, due_at, returned_at (null = terbuka), renewal_count, checkout idempotency key.
- `Hold`: bib, patron, pickup/status, position, expires_at, fulfilled_loan.
- `Fine`: patron, loan, amount_cents, reason, assessed_at, paid_at; `Payment`.
- `Holiday` (kalender libur).
- `EbookAsset`: metadata, file privat (storage non-publik), format PDF/EPUB, `access_scope` (default `in_library_only`), `allow_download=False`; `EbookLicense` (fase 2), `EbookLoan` (fase 2).
- `Setting`/konfigurasi jaringan: daftar CIDR "jaringan dalam perpustakaan" untuk penegakan akses e-book, diatur admin; viewer memakai sesi bertanda tangan berumur pendek tanpa URL file publik.
- `Workstation`: nama, kode, lokasi, agent_token hash, status online, versi agen. `KioskPolicy`: batas waktu default, kuota, mode browsing, idle timeout. `KioskSession`: workstation, patron/guest, mulai, berakhir, status, extension. `AgentCommand`: perintah, status, idempotency, hasil.
- `NotificationLog`: jenis, penerima, status kirim, retry.

Index penting: partial index untuk loan terbuka (`returned_at IS NULL`), hold queue per bib, unique barcode, FTS index katalog.

## 7. Non-Functional Requirements

- **Performa**: operasi scan/checkout/check-in P95 < 300 ms server-side di LAN; halaman OPAC responsif untuk trafik publik tinggi. Target sizing mengacu asumsi §3 (500 ribu judul / 1 juta eksemplar, 200 ribu anggota, 50 PC kiosk, puncak ~2.000 pengunjung OPAC bersamaan); lakukan uji beban dasar sebelum go-live dan naikkan search/worker/cache bila terukur kurang.
- **Ketersediaan**: target operasional jam buka; backup PostgreSQL harian + uji restore; agen kiosk tetap fungsional saat server down sementara.
- **Keamanan**: validasi input di batas trust, CSRF/sesi Django, rate limit login, permission least privilege, token agen disimpan ter-hash, perintah agen ditandatangani/terotorisasi, tidak ada secrets di log, CSP, audit. File e-book tidak pernah dilayani lewat URL/static publik; akses hanya dari CIDR jaringan dalam, viewer menonaktifkan tombol unduh/cetak, watermark identitas anggota.
- **Privasi**: riwayat baca anggota default tidak diekspos/retensi opt-in; data pribadi dibatasi per role.
- **Aksesibilitas**: WCAG 2.1 AA untuk OPAC & halaman publik; target sentuh memadai; keyboard navigable.
- **i18n**: Bahasa Indonesia utama; string siap diterjemahkan.
- **Observability**: structured logging, error tracking, log audit, health check.
- **Maintainability**: modular monolith, kode kerja minimum, dependensi seminimal mungkin.

## 8. Testing & Kualitas

- `pytest` + `pytest-django`; `factory_boy` untuk fixture.
- **Hypothesis** untuk properti aturan pinjam/denda (mis. idempotensi checkout, perhitungan due date melewati hari libur, antrean hold adil).
- Playwright E2E untuk alur kritis: checkout/kembali, OPAC, reservasi, dashboard kiosk/sesi.
- `ruff` + `pyright`/`mypy`; CI GitHub Actions (lint, typecheck, test, migrate check).
- Satu cek runnable untuk logika non-trivial; jangan menambah framework tes di luar yang ada.

## 9. Yang Diserahkan ke Builder (builder's call)

- Versi Django LTS persis & dependensi pihak ketiga (mis. `django-allauth`, `django-axes`, `openpyxl`, `WeasyPrint`, `qrcode`) — pilih yang matang dan minimum.
- Struktur folder/app Django, skema URL, detail serializers/templates, gaya komponen Tailwind.
- Protokol komunikasi agen kiosk (WebSocket vs long-poll/HTTP polling) — pilih yang paling sederhana yang andal di LAN; autentikasi token per perangkat.
- Mekanisme kunci desktop per OS (Windows service, Linux daemon, kebijakan browser kiosk) dan cara reset sesi pengunjung — pilih yang tidak bergantung software berbayar.
- Detail viewer e-book dan storage.
- Format laporan awal & PDF/Excel.
- Strategi seed data demo, migrasi data lama (Excel) — bila ada data nyata nanti.
- Apakah memakai Django Admin untuk sebagian modul atau layar khusus penuh.

## 10. Sumber Riset Fitur & Referensi

- FOLIO features & modules: https://docs.folio.org/docs/about-folio/features
- Koha official (modules, manual): https://koha-community.org/about/ , https://koha-community.org/manual/latest/en/html/tools.html
- SLiMS: https://github.com/slims/slims9_bulian , https://slims.web.id
- Evergreen / perbandingan: https://kohasupport.com/knowledge-base/koha-vs-evergreen
- Libki (kiosk management): https://libki.org/about , http://manual.libki.org/master/libki-manual.html
- Panduan pengembangan LMS: https://thelinuxcode.com/what-a-library-management-system-is-and-what-it-isnt-a-practical-developer-focused-guide
- Tradisi & praktik: InvenioILS (Python/Flask), Calibre (Python)

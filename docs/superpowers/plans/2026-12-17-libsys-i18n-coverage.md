# LibSys i18n Coverage — Indonesia & English

Tanggal: 2026-12-17

## Ringkasan
Melengkapi dukungan multi-bahasa (Bahasa Indonesia default, English) untuk seluruh
template UI yang tersisa di `templates/**`. Template yang sudah ditangani pada sesi
sebelumnya (`base.html`, `offline.html`, `opac/search.html`, `patrons/base.html`,
`patrons/login.html`, `registration/login.html`, `staff/base.html`, `staff/home.html`)
dipertahankan tanpa diubah logikanya.

## Perubahan
- Menambahkan `{% load i18n %}` pada semua template staf, OPAC, e-book, akun anggota,
  dan partial navigasi/form.
- Membungkus teks UI terlihat pengguna (heading, label, tombol, opsi, pesan kosong,
  judul tab, `aria-label`, `alt`) dengan `{% translate %}` / `{% blocktranslate %}`.
  Teks Indonesia tetap dipakai sebagai `msgid`.
- Teks dinamis di atribut (mis. `Hapus hari libur {{ name }}`) memakai
  `{% blocktranslate %}`; tautan "Kembali" pada form memakai konteks
  `navigasi kembali` agar tidak bentrok dengan menu sirkulasi "Kembali" (Check-in).
- Teks `confirm()` pada finalisasi stock opname ikut diterjemahkan.
- `locale/en/LC_MESSAGES/django.po` dan `locale/id/LC_MESSAGES/django.po` disinkronkan
  (442 entri) lalu `.mo` di-compile dengan `msgfmt`.
- Test baru di `tests/test_i18n.py` mencakup 16 halaman staf, 5 halaman publik/login,
  halaman akun anggota, dan smoke test render dua bahasa tanpa error template.
- Komentar Bahasa Indonesia yang sudah ada tidak diubah; tidak ada perubahan URL,
  testid, nama model, atau logika view.

## Verifikasi
- `POSTGRES_DB=libsys_i18n .venv/bin/pytest tests/test_i18n.py -q` → 8 passed.
- `POSTGRES_DB=libsys_i18n .venv/bin/pytest -m 'not e2e' -o addopts='' -q` → lihat hasil run terakhir.
- `ruff check` file Python yang disentuh, `manage check`, `makemigrations --check`.

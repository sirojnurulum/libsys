# Rencana Implementasi — i18n Pesan Python LibSys (W27)

## Ringkasan

Workstream W27 melengkapi internasionalisasi seluruh pesan Python yang terlihat pengguna
(flash message, label/error form, peta error service, subjek/isi notifikasi email &
WhatsApp, output management command, pesan protokol OAI-PMH/SIP2, serta pesan error
impor Excel) memakai `gettext`/`gettext_lazy` Django. Teks Indonesia tetap dipertahankan
sebagai `msgid` agar perilaku default (`LANGUAGE_CODE = "id"`) dan seluruh test lama tidak
berubah. Template, static, settings, URL, dan test e2e W26 tidak disentuh.

## Cakupan

| Modul | Perubahan utama |
|-------|-----------------|
| `core` | Label form login staf (`Nama pengguna`), pesan throttle login middleware, output/help `seed_demo` |
| `circulation` | Form kebijakan denda & hari libur, `ERROR_MESSAGES`, flash checkout/checkin/denda/libur, command `expire_holds`, pilihan status `Hold` |
| `patrons` | Form pendaftaran/login/restriksi, peta error staf & anggota, flash aksi, error impor Excel, pilihan kategori & judul |
| `catalog` | Form bibliografi/eksemplar/authority/ISBN, flash & error map stok opname, impor ISBN/Excel/MARC, pilihan jenis/kondisi/status item |
| `digital` | Error form e-book/lisensi/CIDR, peta error peminjaman e-book, pesan viewer/stream, flash jaringan/lisensi |
| `acquisitions` | Form vendor/PO/baris, `ERROR_MESSAGES`, heading & flash PO/vendor |
| `serials` | Form langganan/terbitan, `ERROR_MESSAGES`, flash & heading, command `claim_serials` |
| `reserves`, `ill`, `erm` | Form, peta error, flash/heading CRUD, pilihan status & metrik |
| `reports` | Judul laporan (`REPORT_TITLES`), header/ringkasan laporan, error format/tanggal, email & output command ekspor terjadwal |
| `notifications` | Subjek/isi notifikasi jatuh tempo, keterlambatan, hold siap diambil; label model; output command email/WhatsApp |
| `oai`, `sip2` | Detail error protokol OAI-PMH, peta error/format pesan/ringkasan SIP2, output & help command server SIP2 |

## Strategi Implementasi

- **TDD RED -> GREEN**: test baru `tests/test_python_i18n.py` memverifikasi terjemahan
  `translation.override("en")`/`"id"`, form, notifikasi (tanpa kirim email nyata),
  output command, serta alur HTTP nyata (`Accept-Language`): error checkout staf, label
  pendaftaran anggota, dan detail error OAI-PMH.
- **Katalog terjemahan**: 496 msgid baru ditambahkan ke `locale/en/LC_MESSAGES/django.po`
  dan `locale/id/LC_MESSAGES/django.po` tanpa menghapus 442 entri lama; kedua `.mo`
  dikompilasi ulang dengan `msgfmt`.
- **Isolasi bahasa test**: fixture di `tests/test_i18n.py` mengembalikan bahasa aktif ke
  `id` setelah tiap test agar bahasa dari request HTTP tidak bocor ke test command.
- **Database uji terpisah**: semua perintah memakai `POSTGRES_DB=libsys_pyi18n`.
- **Kualitas**: `ruff check` pada seluruh file Python yang disentuh lulus; full pytest
  lulus.

## Verifikasi

- `pytest tests/test_python_i18n.py` — lulus.
- Seluruh test regresi utama dan full suite (non-e2e) — lulus.
- `ruff check <file disentuh>` — lulus.
- `makemigrations --check --dry-run` — tidak ada perubahan migrasi.

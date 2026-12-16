# Runbook Restore Drill — LibSys

Runbook operasional untuk **restore drill bulanan**: membuat backup database dengan
`scripts/backup_db.sh`, lalu memulihkannya ke database/stack **disposable** untuk membuktikan
backup benar-benar bisa dipakai. Operasi restore bersifat **destruktif** karena menimpa isi
database tujuan, sehingga hanya boleh dijalankan **manual** oleh operator yang berwenang.

> **Peringatan keras**
>
> - **JANGAN** menjalankan drill ini pada stack atau database **produksi**. Semua restore drill
>   hanya untuk database disposable bernama `libsys_restore_drill` di stack terpisah.
> - **JANGAN** menjalankan `scripts/restore_db.sh` ke `.env.prod` sebagai bagian dari drill.
> - `scripts/restore_db.sh` meminta **konfirmasi manual** dengan mengetik `YA`. Ketik `YA`
>   hanya setelah memverifikasi target adalah container/DB disposable.
> - **JANGAN** menjalankan stack drill di host yang sama dengan stack produksi aktif:
>   `docker-compose.prod.yml` memakai subnet tetap `172.28.0.0/16` sehingga project drill dapat
>   bentrok jaringan dengan produksi. Gunakan host drill/staging terpisah.
> - Drill tidak boleh mengubah data produksi sama sekali. Jika butuh restore produksi sungguhan,
>   itu prosedur insiden terpisah dengan persetujuan eksplisit pemilik sistem.

## 1. Prasyarat

- [ ] Akses ke host drill/staging (bukan host produksi yang sedang melayani) dan repo LibSys.
- [ ] Berkas `.env.prod` tersedia di host sumber backup untuk menjalankan `scripts/backup_db.sh`.
- [ ] Docker + Docker Compose tersedia; stack produksi sumber backup sedang sehat.
- [ ] Ruang disk kosong minimal 3x ukuran backup yang diharapkan.
- [ ] Operator drill dan jendela waktu disepakati; drill rutin dijadwalkan **bulanan**.
- [ ] Salinan berkas backup dipindahkan ke host drill (mis. lewat `scp`/rsync dengan izin 600).

## 2. Membuat Backup

Jalankan di host sumber (tempat stack produksi berjalan). Skrip memakai `.env.prod` dan
`docker-compose.prod.yml` secara default, menulis ke `backups/libsys-<timestamp>.sql.gz`
dengan izin `600`, dan menghapus backup lebih dari `RETENTION_DAYS` (default 14 hari).

```bash
cd /path/ke/perpus
make backup
# atau langsung:
./scripts/backup_db.sh
```

Catat nama berkas hasil, lalu verifikasi integritas arsip dan buat checksum:

```bash
ls -lh backups/libsys-*.sql.gz | tail -3
gzip -t backups/libsys-<timestamp>.sql.gz
shasum -a 256 backups/libsys-<timestamp>.sql.gz > backups/libsys-<timestamp>.sql.gz.sha256
```

Pindahkan berkas backup + checksum ke host drill, lalu verifikasi ulang di sana:

```bash
scp backups/libsys-<timestamp>.sql.gz* operator@host-drill:/path/ke/perpus/backups/
cd /path/ke/perpus
shasum -a 256 -c backups/libsys-<timestamp>.sql.gz.sha256
gzip -t backups/libsys-<timestamp>.sql.gz
chmod 600 backups/libsys-<timestamp>.sql.gz
```

## 3. Restore ke Database Disposable

### 3.1 Siapkan env drill terpisah

Di host drill, buat `.env.drill` dari contoh lalu ubah nilainya. Jangan menyalin kredensial
produksi dan jangan commit berkas ini (`.gitignore` sudah mengabaikan `.env*`).

```bash
cd /path/ke/perpus
cp .env.prod.example .env.drill
chmod 600 .env.drill
```

Nilai wajib di `.env.drill` (sesuaikan sandi secara acak):

```dotenv
POSTGRES_DB=libsys_restore_drill
POSTGRES_USER=libsys_drill
POSTGRES_PASSWORD=<sandi-acak-khusus-drill>
ALLOWED_HOSTS=localhost,127.0.0.1
DEBUG=0
SECRET_KEY=<kunci-acak-panjang-khusus-drill>
```

### 3.2 Jalankan container DB disposable

Gunakan `COMPOSE_PROJECT_NAME=libsys_drill` agar container, volume, dan network terpisah total
dari project produksi:

```bash
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill up -d --wait db
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill ps
```

Pastikan container yang tampil adalah project `libsys_drill` (mis. `libsys_drill-db-1`) dan
volume-nya baru/kosong — **bukan** container produksi.

### 3.3 Jalankan restore (manual, konfirmasi YA)

`scripts/restore_db.sh` melakukan `gzip -t`, meminta konfirmasi ketik `YA`, lalu mem-pipe dump
ke `psql --set ON_ERROR_STOP=1`. Skrip ini membaca `ENV_FILE` dan `COMPOSE_FILE`, serta mengikuti
`COMPOSE_PROJECT_NAME`. Sebelum mengetik `YA`, pastikan target adalah stack drill:

```bash
# Cek target: project harus libsys_drill, env harus .env.drill.
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill ps

COMPOSE_PROJECT_NAME=libsys_drill ENV_FILE=.env.drill \
  ./scripts/restore_db.sh backups/libsys-<timestamp>.sql.gz
```

> Catatan: pesan konfirmasi bawaan skrip berbunyi "ke database produksi?". Pada drill ini
> target sebenarnya adalah container project `libsys_drill` dengan DB `libsys_restore_drill`.
> Jika ragu sedikit pun, batalkan (jawab selain `YA`) dan periksa ulang `ps` + `.env.drill`.
> Path berkas backup relatif terhadap root repo karena skrip melakukan `cd` ke root.

## 4. Verifikasi

### 4.1 Cek migrasi dan jumlah baris tabel

Build image web drill lalu cek migrasi tanpa menjalankan server (harus exit 0):

```bash
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill build web
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill run --rm --no-deps web \
  python manage.py migrate --check
```

Hitung baris tabel kunci dan bandingkan dengan angka sebelum backup/insiden:

```bash
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill exec -T db \
  psql -U libsys_drill -d libsys_restore_drill -v ON_ERROR_STOP=1 -c "
SELECT 'catalog_bibliographicrecord' AS tabel, COUNT(*) AS jumlah FROM catalog_bibliographicrecord
UNION ALL SELECT 'catalog_item', COUNT(*) FROM catalog_item
UNION ALL SELECT 'patrons_patron', COUNT(*) FROM patrons_patron
UNION ALL SELECT 'circulation_loan', COUNT(*) FROM circulation_loan;
"
```

Jalankan juga pemeriksaan Django:

```bash
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill run --rm --no-deps web \
  python manage.py check
```

### 4.2 Jalankan web drill dan cek endpoint

```bash
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill up -d --build --wait web
```

Cek `healthz/`, OPAC `/katalog/`, dan halaman login staf `/staf/login/` dari dalam container web
(port 8000 tidak dipublikasikan ke host, jadi tidak bentrok dengan nginx produksi):

```bash
for url in http://127.0.0.1:8000/healthz/ http://127.0.0.1:8000/katalog/ http://127.0.0.1:8000/staf/login/; do
  docker compose -p libsys_drill \
    -f docker-compose.prod.yml --env-file .env.drill exec -T web \
    python -c "import sys, urllib.request; r = urllib.request.urlopen(sys.argv[1], timeout=5); print(sys.argv[1], r.status)" "$url"
done
```

Semua endpoint harus mengembalikan `200`.

### 4.3 Sample login staf

Gunakan akun uji yang memang ada di backup (jangan menulis sandi ke dokumen, chat, atau riwayat
shell). Isi variabel lingkungan sementara lalu uji login lewat Django test client:

```bash
export DRILL_USER="<akun-staf-uji>"
read -rs DRILL_PASSWORD && export DRILL_PASSWORD
docker compose -p libsys_drill -f docker-compose.prod.yml --env-file .env.drill \
  exec -T -e DRILL_USER="$DRILL_USER" -e DRILL_PASSWORD="$DRILL_PASSWORD" web \
  python manage.py shell -c "
import os
from django.test import Client
c = Client()
r = c.post('/staf/login/', {'username': os.environ['DRILL_USER'], 'password': os.environ['DRILL_PASSWORD']})
print('status login:', r.status_code, 'redirect:', r.headers.get('Location'))
"
unset DRILL_USER DRILL_PASSWORD
```

Login berhasil bila status `302` dan `Location` mengarah ke halaman staf (mis. `/staf/`), bukan
kembali ke `/staf/login/`. Bila perlu, cek juga halaman staf setelah login dengan sesi yang sama.

### 4.4 Opsional: load smoke test

Jika ingin memastikan halaman katalog tetap responsif setelah restore, jalankan load test ringan
dari dalam container web (tanpa jaringan eksternal):

```bash
docker compose -p libsys_drill -f docker-compose.prod.yml --env-file .env.drill \
  exec -T web python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8000/katalog/', timeout=5).status)"
```

## 5. Rollback dan Pembersihan

Jika restore atau verifikasi gagal, **jangan** menyentuh produksi. Untuk mencoba ulang di stack
drill, reset DB disposable (menghapus seluruh data drill):

```bash
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill exec -T db \
  dropdb -U libsys_drill --if-exists libsys_restore_drill
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill exec -T db \
  createdb -U libsys_drill libsys_restore_drill
```

Setelah drill selesai (atau gagal), bersihkan seluruh jejak stack drill dan berkas env:

```bash
# Pastikan hanya project libsys_drill yang dihentikan sebelum menghapus volume.
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill ps
COMPOSE_PROJECT_NAME=libsys_drill docker compose \
  -f docker-compose.prod.yml --env-file .env.drill down -v --remove-orphans
rm -f .env.drill
```

> **JANGAN** menjalankan `down -v` dengan `.env.prod` atau tanpa `COMPOSE_PROJECT_NAME=libsys_drill`:
> perintah itu bisa menghapus volume data produksi. Hapus berkas backup lama hanya sesuai
> kebijakan retensi (default 14 hari).

Jika restore drill menemukan backup rusak/tidak lengkap, catat temuan, simpan log kegagalan, dan
eskalasi sebagai insiden; jalankan backup baru lalu ulangi drill dengan berkas backup baru.

## 6. Jadwal Rekomendasi

- **Bulanan** — lakukan restore drill satu kali setiap bulan (mis. tanggal kerja pertama) di host
  drill/staging, selama kurang lebih 30–60 menit.
- **Tambahan** — setelah migrasi skema besar, upgrade PostgreSQL/Django, perubahan prosedur
  backup, atau sebelum perubahan infrastruktur penting.
- **Rotasi backup** — pertahankan minimal 14 hari backup harian (sesuai `RETENTION_DAYS` di
  `scripts/backup_db.sh`), dan simpan minimal satu backup bulanan di lokasi terpisah.
- **Monitoring** — pastikan job backup harian berjalan dan beri peringatan bila berkas backup
  terbaru tidak bertambah atau gagal `gzip -t`.

## 7. Checklist Bukti

Simpan log/keluaran perintah di folder bukti (mis. `backups/drill-<tanggal>/`) dan isi checklist:

- [ ] Tanggal, jam mulai/selesai, nama operator, dan host drill dicatat.
- [ ] Nama berkas backup, ukuran, timestamp, dan hasil `shasum -a 256 -c` cocok.
- [ ] `gzip -t` berhasil atas berkas backup.
- [ ] `.env.drill` memakai `POSTGRES_DB=libsys_restore_drill` dan project `libsys_drill`.
- [ ] `COMPOSE_PROJECT_NAME=libsys_drill ... ps` menunjukkan container drill, bukan produksi.
- [ ] Output `./scripts/restore_db.sh` menunjukkan "Restore selesai." tanpa error.
- [ ] `python manage.py migrate --check` exit 0; `python manage.py check` tanpa error.
- [ ] Jumlah baris tabel kunci dicatat dan sesuai ekspektasi.
- [ ] `/healthz/`, `/katalog/`, `/staf/login/` mengembalikan HTTP 200.
- [ ] Sample login staf berhasil (status 302 ke halaman staf).
- [ ] `down -v` project `libsys_drill` selesai; `.env.drill` dihapus.
- [ ] Catatan masalah/temuan dan tindak lanjut ditulis; jika backup gagal diverifikasi, eskalasi
      dicatat.

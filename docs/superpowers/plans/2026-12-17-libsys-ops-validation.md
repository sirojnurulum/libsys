# Rencana Implementasi — Validasi Operasional: Load Test Tool & Restore Drill Runbook (Workstream W19)

## Ringkasan

Workstream W19 menambahkan dua artefak validasi operasional yang ringan dan tidak menambah
dependensi baru:

1. **`scripts/load_test.py`** — alat load smoke test GET berbasis stdlib Python untuk mengukur
   latensi dan tingkat kegagalan endpoint LibSys (default `/katalog/`).
2. **`scripts/restore_drill.md`** — runbook restore drill bulanan berbahasa Indonesia yang
   memakai skrip backup/restore yang sudah ada (`scripts/backup_db.sh`, `scripts/restore_db.sh`)
   dan memulihkan ke database disposable `libsys_restore_drill` di stack terpisah.

Keduanya diverifikasi dengan test otomatis murni (unit + subprocess + server HTTP lokal stdlib)
tanpa membutuhkan database atau jaringan eksternal.

## Cakupan

- Buat `scripts/load_test.py` (executable, stdlib saja, komentar Bahasa Indonesia).
- Buat `scripts/restore_drill.md` (runbook operasional Bahasa Indonesia).
- Buat `tests/test_ops_scripts.py` (kontrak test TDD RED → GREEN).
- Tambah target Makefile `load-test` beserta variabel `BASE_URL`, `LOAD_REQUESTS`,
  `LOAD_CONCURRENCY`, entri `.PHONY`, dan baris `help`.
- Dokumen rencana ini.

Di luar cakupan (tidak disentuh): `libsys/**`, `catalog/**`, `notifications/**`,
`scripts/backup_db.sh`, `scripts/restore_db.sh`, `deploy/**`, dan file lain di luar daftar
kepemilikan. Tidak ada commit/push.

## Spesifikasi Fungsional Ringkas (FSD)

### F-01 Load Test CLI (`scripts/load_test.py`)

**Tujuan:** mengukur respons GET paralel secara cepat dan deterministik untuk smoke test
performa dasar (bukan benchmark beban penuh).

| Parameter | Default | Validasi | Keterangan |
|-----------|---------|----------|------------|
| `--base-url` | `http://127.0.0.1:8000` | string | URL dasar server |
| `--path` | `/katalog/` | string | Endpoint GET yang diuji |
| `--requests` | `20` | bilangan bulat > 0 | Total request |
| `--concurrency` | `4` | bilangan bulat > 0 | Jumlah worker paralel |
| `--timeout` | `10` | bilangan positif (detik) | Timeout per request |
| `--json` | nonaktif | flag | Cetak ringkasan JSON |

**Proses:**

1. Parser memvalidasi argumen positif; argumen tidak valid (0, negatif, bukan angka) → argparse
   error dan exit code non-nol.
2. URL dibentuk dari `base_url.rstrip("/") + "/" + path.lstrip("/")`.
3. `ThreadPoolExecutor(max_workers=concurrency)` menjalankan `--requests` GET via
   `urllib.request.urlopen`, mencatat latensi per request dengan `time.perf_counter()` (ms).
4. Status HTTP 4xx/5xx (`HTTPError`) dicatat sebagai status gagal (bukan exception);
   error transport (`URLError`, `HTTPException`, `OSError`, `ValueError`) dicatat sebagai status
   `None` (gagal).
5. Hasil dihitung oleh `summarize(latencies, statuses)`:
   - `total`: jumlah request
   - `success`: jumlah status 2xx
   - `failed`: `total - success`
   - `error_rate`: persentase gagal (dibulatkan 2 desimal)
   - `p50_ms`, `p95_ms`, `max_ms`: latensi ms (dibulatkan 2 desimal)

**Output:**

- Tanpa `--json`: ringkasan Bahasa Indonesia berisi Total, Sukses (2xx), Gagal, Error rate %,
  Latensi p50/p95/maks (ms).
- Dengan `--json`: objek JSON dengan tepat kunci `total`, `success`, `failed`, `error_rate`,
  `p50_ms`, `p95_ms`, `max_ms`.

**Kebijakan exit code (terdokumentasi di `--help`):** `0` bila semua request berhasil 2xx;
`1` bila ada request gagal atau error transport.

**Fungsi yang diuji langsung:**

- `percentile(values, p)` — interpolasi linear; daftar kosong → `0.0`; `p` di luar 0–100 →
  `ValueError`.
- `summarize(latencies, statuses)` — agregasi hitungan dan statistik latensi.
- `run_load(base_url, path, requests, concurrency, timeout)` — orkestrasi paralel + ringkasan.

### F-02 Runbook Restore Drill (`scripts/restore_drill.md`)

Runbook berisi bagian bernomor untuk operator:

1. **Prasyarat** — host drill terpisah, `.env.prod`, Docker/Compose, ruang disk, jadwal.
2. **Membuat Backup** — `./scripts/backup_db.sh` (`make backup`), `gzip -t`, checksum SHA-256,
   transfer ke host drill.
3. **Restore ke Database Disposable** — buat `.env.drill` dengan
   `POSTGRES_DB=libsys_restore_drill` dan `POSTGRES_USER=libsys_drill`; jalankan stack DB dengan
   `COMPOSE_PROJECT_NAME=libsys_drill`; jalankan
   `COMPOSE_PROJECT_NAME=libsys_drill ENV_FILE=.env.drill ./scripts/restore_db.sh <backup>` dan
   konfirmasi manual `YA` hanya untuk target disposable. Peringatan destruktif dan larangan
   menjalankan pada produksi ditampilkan jelas.
4. **Verifikasi** — `manage.py migrate --check`, `manage.py check`, hitungan baris
   `catalog_bibliographicrecord`, `catalog_item`, `patrons_patron`, `circulation_loan`; endpoint
   `/healthz/`, `/katalog/`, `/staf/login/` harus 200; sample login staf via Django test client
   (302 ke halaman staf); opsi cek katalog dari container web.
5. **Rollback dan Pembersihan** — `dropdb`/`createdb` untuk reset DB disposable; `down -v`
   hanya dengan `COMPOSE_PROJECT_NAME=libsys_drill`; hapus `.env.drill`; eskalasi bila backup
   rusak.
6. **Jadwal** — restore drill bulanan, tambahan setelah migrasi besar/upgrade, retensi backup 14
   hari.
7. **Checklist Bukti** — daftar `- [ ]` untuk bukti operator, checksum, output restore,
   verifikasi, dan pembersihan.

**Batasan keamanan:** runbook tidak mengotomasi mutasi database; semua restore dijalankan
manual oleh operator dengan konfirmasi eksplisit. Stack drill tidak boleh berjalan di host yang
sama dengan stack produksi aktif karena subnet tetap `172.28.0.0/16` pada
`docker-compose.prod.yml` dapat bentrok; hal ini dicatat di runbook.

### F-03 Makefile Target

```makefile
BASE_URL ?= http://127.0.0.1:8000
LOAD_REQUESTS ?= 20
LOAD_CONCURRENCY ?= 4
```

Target `load-test` memanggil:

```bash
$(PYTHON) scripts/load_test.py --base-url $(BASE_URL) --requests $(LOAD_REQUESTS) --concurrency $(LOAD_CONCURRENCY)
```

`load-test` ditambahkan ke `.PHONY` dan baris `help`.

## Rencana Langkah (TDD)

1. **RED** — tulis `tests/test_ops_scripts.py` lebih dulu:
   - `percentile` edge case (kosong, tunggal, min/maks, median, p95, `p` invalid).
   - `summarize` hitungan sukses/gagal/error rate + p50/p95/max dan input kosong.
   - Skrip executable (bit `+x`, shebang `#!/usr/bin/env python3`).
   - CLI `--help` memuat semua opsi, default, dan kebijakan "Kode keluar".
   - Argumen tidak valid (`--requests 0/-1/abc`, `--concurrency 0/-2`, `--timeout 0/-5/abc`)
     exit non-nol dengan pesan error.
   - Server `http.server.ThreadingHTTPServer` lokal di thread: `run_load` langsung (6 request,
     concurrency 2), CLI `--json` (10 request, concurrency 2, cek field JSON dan jumlah request
     yang diterima server), output teks Bahasa Indonesia, dan exit code `1` untuk path 404.
   - Runbook memuat bagian dan perintah kunci.
   - Makefile memuat variabel, `.PHONY`, target, bantuan, dan perintah `make -n load-test`.
2. **GREEN** — implementasi `scripts/load_test.py`, `scripts/restore_drill.md`, dan perubahan
   Makefile, lalu jalankan `pytest tests/test_ops_scripts.py`.
3. **Verifikasi** — jalankan test terkait ops/deploy yang ada, ruff untuk file tersentuh, dan
   smoke manual CLI terhadap server lokal.
4. **Dokumentasi** — rencana ini (termasuk spesifikasi fungsional ringkas di atas).

## Verifikasi

```bash
.venv/bin/python -m pytest tests/test_ops_scripts.py -q
.venv/bin/python -m pytest tests/test_ops_scripts.py tests/test_deploy_config.py -q
.venv/bin/python -m ruff check scripts/load_test.py tests/test_ops_scripts.py
.venv/bin/python scripts/load_test.py --help
make help
make -n load-test
```

Tidak ada test yang membutuhkan database, PostgreSQL, atau jaringan eksternal.

## Risiko & Catatan Operasional

- **Restore bersifat destruktif** — runbook menegaskan larangan pada produksi dan konfirmasi
  manual `YA`; operator tetap wajib memeriksa `ps`/`.env.drill` sebelum konfirmasi.
- **Bentrok subnet Compose** — `docker-compose.prod.yml` memakai subnet tetap
  `172.28.0.0/16`; stack drill harus di host terpisah (didokumentasikan di runbook).
- **Load test bukan benchmark penuh** — hanya smoke latensi endpoint GET; jangan dijalankan
  saat beban puncak produksi.
- **Tanpa dependensi baru** — seluruh alat memakai standard library Python.
- **Kepemilikan file** — perubahan dibatasi pada `scripts/load_test.py`,
  `scripts/restore_drill.md`, `tests/test_ops_scripts.py`, `Makefile`, dan dokumen ini.

## Checklist Penyelesaian

- [ ] Test ditulis lebih dulu dan gagal (RED) sebelum implementasi.
- [ ] `scripts/load_test.py` executable, stdlib saja, komentar Bahasa Indonesia.
- [ ] `scripts/restore_drill.md` lengkap dengan peringatan, langkah, verifikasi, rollback,
      jadwal bulanan, dan checklist bukti.
- [ ] Target Makefile `load-test` + variabel + help + `.PHONY`.
- [ ] `tests/test_ops_scripts.py` lulus (GREEN).
- [ ] Ruff bersih untuk file Python yang disentuh.
- [ ] Tidak ada commit/push dan tidak ada file di luar kepemilikan yang diubah.

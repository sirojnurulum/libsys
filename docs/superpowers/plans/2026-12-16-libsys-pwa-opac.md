# LibSys PWA / Offline OPAC Implementation Plan (Plan 10)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:test-driven-development. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Menyediakan manifest PWA, service worker, ikon, banner offline, dan halaman fallback offline agar OPAC `/katalog/` dapat dibuka ulang secara terbatas saat jaringan terputus, tanpa pernah meng-cache area privat.

**Architecture:** View Django di `core/views.py` melayani `/manifest.webmanifest`, `/sw.js` (dengan `Service-Worker-Allowed: /`), dan `/offline/`. Aset statis berada di `static/manifest.webmanifest`, `static/js/sw.js`, `static/js/app.js`, `static/icons/`. Service worker hanya melakukan precache aset publik, network-first untuk navigasi `/katalog/`, cache-first untuk `/static/`, dan melewati semua path privat.

**Tech Stack:** Django templates/views, static files, Service Worker API, Web App Manifest, Pillow untuk ikon, pytest.

**Spec:** `docs/superpowers/specs/2026-12-16-libsys-design.md` (Fase 2: PWA/offline read-only untuk OPAC).

## Global Constraints

- UI Bahasa Indonesia; kode/komentar identifier English, komentar penjelasan Bahasa Indonesia.
- Path privat TIDAK BOLEH di-cache atau di-intercept fallback offline: `/staf/`, `/admin/`, `/api/`, `/akun/`, `/masuk/`, `/keluar/`, `/ebook/`, `/private-media/`.
- Service worker hanya untuk GET same-origin.
- Tidak commit/push kecuali user meminta.
- Semua file baru diberi komentar Bahasa Indonesia yang menjelaskan alur.

## Tasks

### Task 1: Tests RED
- [ ] Tulis `tests/test_pwa.py` untuk manifest, service worker headers, halaman offline, referensi aset di base template, ikon PNG 192/512, dan aturan cache service worker.

### Task 2: Implementasi
- [ ] Buat `static/manifest.webmanifest`, `static/js/app.js`, `static/js/sw.js`, `static/icons/icon-192.png`, `static/icons/icon-512.png`, `templates/offline.html`.
- [ ] Tambah view `pwa_manifest`, `service_worker`, `offline_page` di `core/views.py`; route di `libsys/urls.py`.
- [ ] Update `templates/base.html` dengan link manifest, theme-color, banner offline, dan script app.js.

### Task 3: Verifikasi
- [ ] `pytest tests/test_pwa.py -q` GREEN; full `pytest -q`; `ruff check .`; `manage.py check`; `makemigrations --check --dry-run`.
- [ ] Reviewer independen + fix Critical/Important TDD; laporan Bahasa Indonesia tanpa commit/push.

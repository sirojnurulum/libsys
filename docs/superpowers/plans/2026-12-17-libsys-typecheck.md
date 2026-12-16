# Rencana Implementasi — Type Checking dengan Pyright + CI (Workstream W24)

## Ringkasan

Menambahkan pemeriksaan tipe statis **Pyright** (mode `basic`) untuk kode aplikasi Django
memakai **django-stubs**, lalu menjalankannya di CI. Cakupan pemeriksaan adalah seluruh app
aplikasi dan `libsys`; migrasi, test, `.venv`, dan `static` dikecualikan. Tujuannya menangkap
bug tipe (atribut salah, nilai `None` tak dijaga, argumen salah) sebelum review, tanpa
melemahkan aturan pemeriksaan secara global.

## Cakupan File

- `pyproject.toml`: konfigurasi `[tool.pyright]` (`include`, `exclude`, `venvPath`/`venv`,
  `pythonVersion = "3.13"`, `typeCheckingMode = "basic"`).
- `requirements-dev.txt`: menambah `django-stubs` dan `django-stubs-ext` (range `>=6.1,<7`).
- `.github/workflows/ci.yml`: langkah `Type check (Pyright)` setelah lint; CI memakai venv
  `.venv` agar cocok dengan `venvPath`/`venv` di pyproject.
- Model dan modul aplikasi (`*.py`): anotasi tipe untuk relasi balik, kolom FK `*_id`,
  `get_FOO_display`, serta perbaikan narrowing `Optional`/`None`.
- Dokumen rencana ini.

## Pendekatan

Django-stubs tidak menyediakan plugin untuk Pyright, sehingga beberapa konstruksi dinamis
Django tidak terdeteksi otomatis:

1. **Relasi balik** (mis. `PurchaseOrder.lines`) dan **kolom FK** (mis. `order_id`):
   ditambahkan sebagai anotasi atribut kelas (hanya anotasi, tanpa assignment, sehingga
   tidak mengubah perilaku runtime). Untuk relasi balik memakai
   `RelatedManager[...]` di dalam `if TYPE_CHECKING:`.
2. **Method `get_FOO_display`**: ditambahkan sebagai stub `def get_..._display(self) -> str: ...`
   di dalam `if TYPE_CHECKING:`.
3. **Form `clean()`**: hasil `super().clean()` bisa `None` menurut stub; dipakai `or {}`.
4. **`ModelForm.save()`**: `self._save_m2m()` diganti `self.save_m2m()` (method yang sama
   yang disetel Django saat `save(commit=False)`).
5. **Field form**: akses `queryset`/`empty_label` setelah memastikan `isinstance(...,
   forms.ModelChoiceField)`.
6. **Auto-increment `id`**: pakai `.pk` agar tidak bergantung pada atribut `id` yang tidak
   diketik django-stubs.
7. **Nilai `Optional`**: `assert ... is not None`, penjagaan `or ""`, atau variabel yang
   sudah di-narrow (mis. `clean_received`) alih-alih atribut model yang nullable.
8. **Atribut dinamis hasil `annotate()`** (mis. `total_items`, `open_loans`): pengecualian
   bertarget `# pyright: ignore[reportAttributeAccessIssue]` pada baris terkait.
9. **Kompatibilitas SDK**: parameter `send_default_pii` pada `sentry_sdk.init` (masih dipakai
   SDK 2.x dan diuji di test) diberi `# type: ignore[call-arg]` karena stub sentry-sdk 3.x
   belum mendefinisikannya.
10. **Atribut tampilan `AuditLog.metadata_json`**: dianotasi di model agar assignment di view
    sah secara tipe.

Tidak ada aturan pemeriksaan yang dimatikan global; `typeCheckingMode` tetap `basic`.

## Verifikasi

- `.venv/bin/pyright` → 0 error.
- `.venv/bin/ruff check .` → semua lulus.
- `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_type .venv/bin/python manage.py check`.
- `DEBUG=1 SECRET_KEY=dev-insecure-dev-only POSTGRES_DB=libsys_type .venv/bin/python manage.py makemigrations --check --dry-run` → No changes.
- `POSTGRES_DB=libsys_type DEBUG=1 SECRET_KEY=dev-insecure-dev-only .venv/bin/pytest -m 'not e2e' -o addopts=''` → baseline lulus.

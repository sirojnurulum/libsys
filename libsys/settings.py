# Modul pengaturan Django untuk proyek libsys (sistem perpustakaan).
# Semua nilai penting dibaca dari environment variable agar aman di produksi.
import os  # Digunakan untuk membaca environment variable.
from pathlib import Path  # Digunakan untuk menghitung path direktori proyek.

# Akar direktori proyek: folder yang berisi manage.py (dua level di atas file ini).
BASE_DIR = Path(__file__).resolve().parent.parent


def env(name: str, default: str | None = None) -> str:
    """Ambil environment variable; bila tidak ada pakai default; bila default juga None -> error."""
    value = os.environ.get(name)  # Baca nilai env berdasarkan nama.
    if value is not None:  # Env ada (termasuk string kosong) -> pakai nilainya.
        return value
    if default is not None:  # Env tidak ada dan ada default -> pakai default.
        return default
    # Env tidak ada dan tidak ada default -> gagal keras saat startup.
    raise RuntimeError(f"Missing required environment variable: {name}")


# Mode debug aktif hanya jika env DEBUG bernilai persis "1".
DEBUG = env("DEBUG", "0") == "1"
# Secret key: saat DEBUG pakai nilai dev bawaan (tidak aman), saat produksi wajib dari env (default kosong).
SECRET_KEY = env("SECRET_KEY", "dev-insecure-secret-key" if DEBUG else "")
# Validasi tambahan secret key hanya saat bukan DEBUG (produksi).
if not DEBUG:
    # Daftar kata yang menandakan nilai placeholder/tidak aman.
    insecure_markers = ("dev-insecure", "ganti-dengan", "change-me", "placeholder", "insecure")
    # Tolak jika secret key terlalu pendek (< 50 karakter) atau mengandung penanda tidak aman.
    if (
        len(SECRET_KEY.strip()) < 50
        or any(marker in SECRET_KEY.lower() for marker in insecure_markers)
    ):
        # Gagal saat startup agar secret key lemah tidak dipakai di produksi.
        raise RuntimeError(
            "SECRET_KEY wajib diisi dengan nilai acak kuat minimal 50 karakter saat DEBUG=0."
        )
# Daftar host yang diizinkan, dipisah koma dari env, di-strip dan entri kosong dibuang.
ALLOWED_HOSTS = [h.strip() for h in env("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
# Origin tepercaya untuk CSRF (misal domain HTTPS di belakang proxy); dipisah koma dan dibersihkan.
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in env("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]
# Jika di belakang reverse proxy TLS, percayai header X-Forwarded-Proto untuk menentukan HTTPS.
if env("TRUST_PROXY_SSL", "0") == "1":
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
# Cookie sesi hanya dikirim lewat HTTPS bila env diaktifkan.
SESSION_COOKIE_SECURE = env("SESSION_COOKIE_SECURE", "0") == "1"
# Cookie CSRF hanya dikirim lewat HTTPS bila env diaktifkan.
CSRF_COOKIE_SECURE = env("CSRF_COOKIE_SECURE", "0") == "1"
# Paksa redirect semua request HTTP ke HTTPS bila env diaktifkan.
SECURE_SSL_REDIRECT = env("SECURE_SSL_REDIRECT", "0") == "1"
# Kebijakan referrer: kirim origin saat lintas situs, path penuh hanya same-origin.
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

# Tingkat log aplikasi dari env; huruf kecil diubah ke besar dan nilainya divalidasi.
LOG_LEVEL = env("LOG_LEVEL", "INFO").strip().upper()
if LOG_LEVEL not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
    raise RuntimeError(
        "LOG_LEVEL harus salah satu dari DEBUG, INFO, WARNING, ERROR, atau CRITICAL."
    )
# Konfigurasi logging terstruktur: satu baris per log berisi waktu, level, logger, pesan.
LOGGING = {
    "version": 1,
    # Logger bawaan Django tidak dimatikan agar pesan error tetap terlihat.
    "disable_existing_loggers": False,
    "formatters": {
        "structured": {
            "format": "%(asctime)s %(levelname)s %(name)s %(message)s",
            "datefmt": "%Y-%m-%dT%H:%M:%S%z",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "structured",
        },
    },
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    # Logger aplikasi Django dan core memakai level dan handler yang sama.
    "loggers": {
        "django": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
        "core": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False},
    },
}

# Aplikasi Django yang aktif: bawaan admin/auth/session + aplikasi domain perpustakaan.
INSTALLED_APPS = [
    "django.contrib.admin",  # Panel admin Django.
    "django.contrib.auth",  # Sistem user, grup, dan permission.
    "django.contrib.contenttypes",  # Model content type untuk permission generik.
    "django.contrib.sessions",  # Penyimpanan sesi login.
    "django.contrib.messages",  # Pesan flash antar request.
    "django.contrib.staticfiles",  # Pengelolaan file statis.
    "core",  # Aplikasi inti: peran, audit, login staf, health check.
    "catalog",  # Katalog bibliografi, eksemplar, impor/ekspor, stock opname.
    "reports",  # Dasbor dan laporan.
    "notifications",  # Log notifikasi.
    "digital",  # Ebook dan jaringan.
    "patrons",  # Data anggota, restriksi, denda, kartu.
    "circulation",  # Sirkulasi pinjam/kembali dan kebijakan denda.
    "oai",  # Endpoint OAI-PMH untuk panen metadata katalog.
    "acquisitions",  # Pengadaan koleksi: vendor, pesanan pembelian, penerimaan.
    "serials",  # Modul serials/langganan majalah.
    "reserves",  # Modul course reserves.
    "ill",  # Modul interlibrary loan.
    "sip2",  # Modul sip2.
    "erm",  # Modul erm.
]

# Urutan middleware yang memproses setiap request dari atas ke bawah.
MIDDLEWARE = [
    # Tambahkan header keamanan default pada semua response (tanpa menimpa yang sudah ada).
    "core.middleware.SecurityHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",  # Header keamanan (SSL, HSTS, dll).
    "django.contrib.sessions.middleware.SessionMiddleware",  # Memuat sesi user.
    # Menentukan bahasa aktif dari cookie/sesi/header Accept-Language.
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",  # Normalisasi URL, dsb.
    "django.middleware.csrf.CsrfViewMiddleware",  # Proteksi CSRF untuk request mutasi.
    "django.contrib.auth.middleware.AuthenticationMiddleware",  # Menempelkan user ke request.
    "django.contrib.messages.middleware.MessageMiddleware",  # Menyediakan pesan flash.
    "django.middleware.clickjacking.XFrameOptionsMiddleware",  # Proteksi clickjacking.
    # Batasi percobaan login gagal per IP + path (pelengkap rate limit Nginx).
    "core.middleware.LoginRateLimitMiddleware",
]

# Cache lokal per proses untuk rate limit login; belum butuh Redis pada fase ini.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "libsys-locmem",
    },
}

# Root URL conf: semua routing utama didefinisikan di libsys/urls.py.
ROOT_URLCONF = "libsys.urls"
# Titik masuk WSGI untuk server aplikasi.
WSGI_APPLICATION = "libsys.wsgi.application"

# Konfigurasi mesin template Django.
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",  # Backend template Django.
        "DIRS": [BASE_DIR / "templates"],  # Folder template tingkat proyek.
        "APP_DIRS": True,  # Aktifkan pencarian folder templates di tiap app.
        "OPTIONS": {
            # Context processor yang otomatis menambah variabel ke tiap template.
            "context_processors": [
                "django.template.context_processors.request",  # Menyediakan objek request.
                "django.contrib.auth.context_processors.auth",  # Menyediakan user/permission.
                "django.contrib.messages.context_processors.messages",  # Menyediakan pesan flash.
            ],
        },
    },
]

# Database utama: PostgreSQL lewat env (default kredensial dev lokal).
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",  # Pakai backend PostgreSQL.
        "NAME": env("POSTGRES_DB", "libsys"),  # Nama database.
        "USER": env("POSTGRES_USER", "libsys"),  # User database.
        "PASSWORD": env("POSTGRES_PASSWORD", "libsys"),  # Password database.
        "HOST": env("POSTGRES_HOST", "localhost"),  # Host database.
        "PORT": env("POSTGRES_PORT", "5432"),  # Port database.
    }
}

# Validator password: minimal 8 karakter, bukan password umum, dan bukan angka semua.
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 8},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Bahasa default aplikasi: Indonesia.
LANGUAGE_CODE = "id"
# Bahasa yang tersedia di UI (default Indonesia, English tersedia).
LANGUAGES = [
    ("id", "Bahasa Indonesia"),
    ("en", "English"),
]
# Lokasi berkas terjemahan (.po/.mo).
LOCALE_PATHS = [BASE_DIR / "locale"]
# Zona waktu Indonesia Barat.
TIME_ZONE = "Asia/Jakarta"
# Aktifkan internasionalisasi.
USE_I18N = True
# Simpan datetime dengan timezone-aware di database.
USE_TZ = True

# URL publik file statis.
STATIC_URL = "static/"
# Folder tujuan collectstatic saat deploy.
STATIC_ROOT = BASE_DIR / "staticfiles"
# Folder penyimpanan file media privat (bukan di bawah static).
MEDIA_ROOT = BASE_DIR / "private_media"
# URL untuk mengakses file media privat.
MEDIA_URL = "/private-media/"
# Daftar CIDR proxy yang dipercaya (untuk membaca IP klien dari header proxy).
TRUSTED_PROXY_CIDRS = env("TRUSTED_PROXY_CIDRS", "127.0.0.1/32,::1/128")
# Folder sumber file statis milik proyek.
STATICFILES_DIRS = [BASE_DIR / "static"]

# Field primary key default untuk semua model: BigAutoField (integer besar auto increment).
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# URL halaman login anggota.
LOGIN_URL = "/masuk/"
# Tujuan redirect setelah anggota login.
LOGIN_REDIRECT_URL = "/akun/"
# Tujuan redirect setelah logout.
LOGOUT_REDIRECT_URL = "/katalog/"
# URL login khusus staf.
STAFF_LOGIN_URL = "/staf/login/"
# Batas percobaan login gagal per IP + path dalam satu jendela (env, default 20).
LOGIN_RATE_LIMIT_ATTEMPTS = int(env("LOGIN_RATE_LIMIT_ATTEMPTS", "20"))
# Jendela waktu perhitungan percobaan login gagal dalam detik.
LOGIN_RATE_LIMIT_WINDOW = 300
# Batas harian notifikasi per penerima + jenis (0 = tanpa batas).
NOTIFICATION_DAILY_LIMIT = int(env("NOTIFICATION_DAILY_LIMIT", "0"))
# Lama hari buku ditahan di rak hold (baca dari env, default 3).
HOLD_SHELF_DAYS = int(env("HOLD_SHELF_DAYS", "3"))
# Batas ukuran unggahan ebook dalam byte (env, default 20 MB).
EBOOK_MAX_UPLOAD_BYTES = int(env("EBOOK_MAX_UPLOAD_BYTES", str(20 * 1024 * 1024)))
# Alamat pengirim email default.
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "libsys@localhost")
# Backend email: default cetak ke console (cocok untuk dev).
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
# Identitas repositori OAI-PMH dan ukuran halaman panen metadata.
OAI_REPOSITORY_NAME = env("OAI_REPOSITORY_NAME", "LibSys Library")
OAI_ADMIN_EMAIL = env("OAI_ADMIN_EMAIL", "admin@example.org")
OAI_PAGE_SIZE = int(env("OAI_PAGE_SIZE", "50"))
# Host SMTP.
EMAIL_HOST = env("EMAIL_HOST", "localhost")
# Port SMTP.
EMAIL_PORT = int(env("EMAIL_PORT", "25"))
# Username SMTP.
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
# Password SMTP.
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
# Aktifkan TLS untuk SMTP bila env bernilai "1".
EMAIL_USE_TLS = env("EMAIL_USE_TLS", "0") == "1"
# Aktifkan SSL untuk SMTP bila env bernilai "1".
EMAIL_USE_SSL = env("EMAIL_USE_SSL", "0") == "1"
# Monitoring error opsional (Sentry): biarkan SENTRY_DSN kosong untuk menonaktifkan.
SENTRY_DSN = env("SENTRY_DSN", "")
SENTRY_ENVIRONMENT = env("SENTRY_ENVIRONMENT", "development")
SENTRY_TRACES_SAMPLE_RATE = env("SENTRY_TRACES_SAMPLE_RATE", "0.0")
# Inisialisasi Sentry di akhir file (modul monitoring tidak mengimpor settings,
# jadi tidak ada impor melingkar). DSN default kosong -> startup tidak berbuat apa-apa.
from .monitoring import configure_sentry

configure_sentry(
    dsn=SENTRY_DSN,
    environment=SENTRY_ENVIRONMENT,
    traces_sample_rate=SENTRY_TRACES_SAMPLE_RATE,
)


# Middleware header keamanan dan pembatasan percobaan login untuk LibSys.
from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse
from django.utils.translation import gettext as _

# Path login yang dibatasi percobaan POST-nya (anggota, staf, dan admin Django).
LOGIN_PATHS = frozenset({"/masuk/", "/staf/login/", "/admin/login/"})
# Content-Security-Policy default: script hanya dari origin sendiri, style inline
# diizinkan karena template yang ada memakai atribut style inline.
DEFAULT_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; "
    "frame-src 'self'; "
    "frame-ancestors 'self'; "
    "object-src 'none'; "
    "base-uri 'self'"
)
# Header keamanan default yang dipasang bila view belum menyetelnya.
DEFAULT_SECURITY_HEADERS = {
    "Content-Security-Policy": DEFAULT_CSP,
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "strict-origin-when-cross-origin",
}


class SecurityHeadersMiddleware:
    """Tambahkan header keamanan default tanpa menimpa header yang sudah diset view."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Ambil response dari view lalu lengkapi header yang belum ada.
        response = self.get_response(request)
        for header, value in DEFAULT_SECURITY_HEADERS.items():
            # Header yang sudah diset view (mis. CSP khusus stream e-book) dibiarkan.
            if header not in response:
                response[header] = value
        return response


def _client_ip(request) -> str:
    """Tentukan IP klien memakai helper proxy tepercaya, fallback ke REMOTE_ADDR."""
    # Fallback dasar dari koneksi langsung bila helper tidak tersedia.
    remote = (request.META.get("REMOTE_ADDR") or "").strip() or "unknown"
    # Coba impor helper digital.access agar konsisten dengan deteksi IP e-book.
    try:
        from digital.access import client_ip
    except ImportError:
        return remote
    try:
        ip = client_ip(request)
    except (AttributeError, TypeError, ValueError):
        # Gagal menghitung IP -> pakai REMOTE_ADDR agar request tidak error.
        return remote
    return ip or remote


class LoginRateLimitMiddleware:
    """Batasi percobaan login gagal per IP + path dengan Django cache."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Hanya POST ke halaman login yang dihitung.
        if request.method != "POST" or request.path not in LOGIN_PATHS:
            return self.get_response(request)
        # Baca batas & jendela saat request agar override_settings pada test berlaku.
        limit = int(getattr(settings, "LOGIN_RATE_LIMIT_ATTEMPTS", 20) or 20)
        window = int(getattr(settings, "LOGIN_RATE_LIMIT_WINDOW", 300) or 300)
        key = f"login-rate-limit:{_client_ip(request)}:{request.path}"
        attempts = int(cache.get(key, 0) or 0)
        # Batas sudah tercapai -> tolak sebelum view memproses login berikutnya.
        if attempts >= limit:
            response = HttpResponse(
                _("Terlalu banyak percobaan login. Coba lagi beberapa menit lagi."),
                status=429,
                content_type="text/plain; charset=utf-8",
            )
            response["Retry-After"] = str(window)
            return response
        response = self.get_response(request)
        if response.status_code == 302:
            # Login berhasil (redirect) -> reset hitungan percobaan gagal.
            cache.delete(key)
        elif response.status_code == 200:
            # Login gagal (form ditampilkan ulang) -> tambah hitungan dalam jendela.
            cache.set(key, attempts + 1, timeout=window)
        return response

# Decorator untuk membatasi akses view hanya untuk staf yang berwenang.
from functools import wraps

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


def staff_required(view_func):
    """Batasi view: user harus login dan berstatus is_staff."""
    # Pertahankan metadata fungsi view asli.
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):
        # Jika belum login, arahkan ke halaman login staf dengan parameter next.
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path(), settings.STAFF_LOGIN_URL)
        # Jika sudah login tapi bukan staf, tolak dengan 403.
        if not request.user.is_staff:
            raise PermissionDenied
        # Semua syarat lolos: jalankan view asli.
        return view_func(request, *args, **kwargs)

    # Kembalikan fungsi pembungkus.
    return wrapper


def staff_permission_required(perm: str):
    """Factory decorator: view hanya boleh diakses staf yang memiliki permission tertentu."""
    def decorator(view_func):
        # Lapisan staff_required dulu (login + is_staff), lalu cek permission spesifik.
        @staff_required
        @wraps(view_func)
        def wrapper(request, *args, **kwargs):
            # Tolak dengan 403 bila user tidak punya permission yang diminta.
            if not request.user.has_perm(perm):
                raise PermissionDenied
            # Permission terpenuhi: jalankan view asli.
            return view_func(request, *args, **kwargs)

        # Kembalikan view yang sudah dibungkus.
        return wrapper

    # Kembalikan decorator yang siap dipakai sebagai @staff_permission_required("app.codename").
    return decorator

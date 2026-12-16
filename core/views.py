# View inti: health check, login staf, dan beranda staf.
from django.contrib.auth.views import LoginView
from django.db import DatabaseError, connection
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse

from .decorators import staff_required


def healthz(request):
    """Health check: pastikan koneksi database hidup dengan query SELECT 1."""
    try:
        # Buka cursor dan jalankan query ringan untuk menguji koneksi DB.
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    # Jika database error, kembalikan status 503 agar monitoring tahu sistem tidak sehat.
    except DatabaseError:
        return JsonResponse({"status": "error"}, status=503)
    # Jika sukses, kembalikan status 200 dengan body ok.
    return JsonResponse({"status": "ok"})


class StaffLoginView(LoginView):
    """Halaman login khusus staf, memakai template login yang sama."""
    template_name = "registration/login.html"

    def get_default_redirect_url(self):
        # Setelah login berhasil, staf diarahkan ke halaman beranda staf.
        return reverse("staff_home")


@staff_required
def staff_home(request):
    """Beranda area staf; hanya bisa diakses setelah lolos cek staff_required."""
    # Render template beranda staf.
    return render(request, "staff/home.html")

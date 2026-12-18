# View inti: health check, login staf, dan beranda staf.
from pathlib import Path as FilePath

from django import forms
from django.conf import settings
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.db import DatabaseError, connection
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from .decorators import staff_permission_required, staff_required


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


# Form login staf: widget diberi data-testid agar stabil untuk pengujian E2E.
class StaffLoginForm(AuthenticationForm):
    username = forms.CharField(
        label=_("Nama pengguna"),
        widget=forms.TextInput(attrs={"data-testid": "staff-login-username-input"}),
    )
    password = forms.CharField(
        label=_("Password"),
        strip=False,
        widget=forms.PasswordInput(attrs={"data-testid": "staff-login-password-input"}),
    )


class StaffLoginView(LoginView):
    """Halaman login khusus staf, memakai template login yang sama."""
    template_name = "registration/login.html"
    form_class = StaffLoginForm

    def get_default_redirect_url(self):
        # Setelah login berhasil, staf diarahkan ke halaman beranda staf.
        return reverse("staff_home")


@staff_required
def staff_home(request):
    """Beranda area staf; hanya bisa diakses setelah lolos cek staff_required."""
    # Render template beranda staf.
    return render(request, "staff/home.html")


# Sajikan manifest PWA dari berkas statis dengan content-type standar.
def pwa_manifest(request):
    path = FilePath(settings.BASE_DIR) / "static" / "manifest.webmanifest"
    # Manifest tidak boleh di-cache terlalu lama agar update instalasi terbaca.
    response = HttpResponse(path.read_bytes(), content_type="application/manifest+json")
    response["Cache-Control"] = "no-cache"
    return response


# Sajikan service worker dari root scope dengan header khusus SW dan tanpa cache.
def service_worker(request):
    path = FilePath(settings.BASE_DIR) / "static" / "js" / "sw.js"
    response = HttpResponse(path.read_bytes(), content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response


# Halaman fallback offline untuk navigasi yang tidak tersedia di cache.
def offline_page(request):
    return render(request, "offline.html")


# Halaman staf untuk melihat jejak audit (100 entri terbaru) dengan filter aksi.
@staff_permission_required("core.view_auditlog")
def staff_audit_log(request):
    # Import lokal agar penambahan view di akhir file tidak mengubah impor bagian atas.
    import json

    from .models import AuditLog

    # Ambil filter aksi (icontains) dari query string dan rapikan.
    action = request.GET.get("action", "").strip()
    # Query entri terbaru; select_related actor mencegah N+1 saat menampilkan nama pelaku.
    entries_qs = AuditLog.objects.select_related("actor").order_by("-created_at", "-id")
    if action:
        entries_qs = entries_qs.filter(action__icontains=action)
    # Batasi ke 100 entri terbaru agar halaman tetap ringan.
    entries = list(entries_qs[:100])
    # Sertakan representasi JSON metadata (di-escape otomatis oleh template).
    for entry in entries:
        # Isi atribut tampilan sementara untuk template.
        entry.metadata_json = json.dumps(entry.metadata, ensure_ascii=False)
    # Render template; sediakan alias logs agar konsisten dengan halaman log lain.
    return render(
        request,
        "staff/audit_log.html",
        {"entries": entries, "logs": entries, "action": action},
    )

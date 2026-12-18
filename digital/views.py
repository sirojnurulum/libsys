from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from core.audit import log_action
from core.decorators import staff_permission_required

from .forms import EbookForm, EbookLicenseForm, NetworkForm
from .models import AllowedNetwork, EbookAsset, EbookLicense, EbookLoan


# Daftar e-book di panel staf (butuh permission lihat e-book).
@staff_permission_required("digital.view_ebookasset")
def staff_ebook_list(request):
    return render(
        request,
        "staff/ebook_list.html",
        {"ebooks": EbookAsset.objects.all().order_by("title", "id")},
    )


# Form tambah e-book baru oleh staf.
@staff_permission_required("digital.add_ebookasset")
def staff_ebook_create(request):
    # Inisialisasi form dengan data POST/file jika ada.
    form = EbookForm(request.POST or None, request.FILES or None)
    # Proses hanya jika method POST dan validasi form lolos.
    if request.method == "POST" and form.is_valid():
        # Simpan belum ke DB agar field yang di-set server bisa diisi dulu.
        asset = form.save(commit=False)
        asset.uploaded_by = request.user
        # Paksa scope akses hanya di perpustakaan dan unduh dimatikan.
        asset.access_scope = EbookAsset.AccessScope.IN_LIBRARY_ONLY
        asset.allow_download = False
        asset.save()
        # Catat audit pembuatan e-book.
        log_action(actor=request.user, action="ebook.create", entity=asset)
        messages.success(request, _("E-book berhasil ditambahkan."))
        return redirect("staff_ebook_list")
    return render(
        request, "staff/ebook_form.html", {"form": form, "is_create": True}
    )


# Form edit e-book yang sudah ada.
@staff_permission_required("digital.change_ebookasset")
def staff_ebook_edit(request, pk: int):
    # Ambil asset atau 404.
    asset = get_object_or_404(EbookAsset, pk=pk)
    # Simpan info file lama untuk dihapus jika file diganti.
    old_name = asset.file.name if asset.file else ""
    old_storage = asset.file.storage if asset.file else None
    form = EbookForm(request.POST or None, request.FILES or None, instance=asset)
    if request.method == "POST" and form.is_valid():
        asset = form.save(commit=False)
        # Kembalikan paksa pengaturan akses ke default aman.
        asset.access_scope = EbookAsset.AccessScope.IN_LIBRARY_ONLY
        asset.allow_download = False
        asset.save()
        # Jika nama file berubah (file diganti), hapus file lama dari storage.
        if old_name and old_storage and asset.file.name != old_name:
            try:
                old_storage.delete(old_name)
            except OSError:
                # Abaikan error file lama yang mungkin sudah tidak ada.
                pass
        # Catat audit update beserta daftar field yang berubah.
        log_action(
            actor=request.user,
            action="ebook.update",
            entity=asset,
            metadata={"changed": form.changed_data},
        )
        messages.success(request, _("E-book berhasil diperbarui."))
        return redirect("staff_ebook_list")
    return render(
        request, "staff/ebook_form.html", {"form": form, "is_create": False, "asset": asset}
    )


# Hapus e-book (hanya via POST).
@staff_permission_required("digital.delete_ebookasset")
@require_POST
def staff_ebook_delete(request, pk: int):
    asset = get_object_or_404(EbookAsset, pk=pk)
    # Riwayat pinjaman dilindungi FK PROTECT: tolak sebelum menyentuh file/audit.
    if asset.loans.exists():
        messages.error(
            request, _("E-book tidak dapat dihapus karena memiliki riwayat peminjaman.")
        )
        return redirect("staff_ebook_list")
    file_name = asset.file.name if asset.file else ""
    storage = asset.file.storage if asset.file else None
    try:
        with transaction.atomic():
            # Audit di dalam transaksi: ikut rollback bila delete gagal.
            log_action(
                actor=request.user,
                action="ebook.delete",
                entity=asset,
                metadata={"title": asset.title},
            )
            asset.delete()
    except ProtectedError:
        messages.error(
            request, _("E-book tidak dapat dihapus karena memiliki riwayat peminjaman.")
        )
        return redirect("staff_ebook_list")
    # File fisik baru dihapus setelah transaksi DB commit agar tidak yatim.
    if file_name and storage:
        try:
            storage.delete(file_name)
        except OSError:
            pass
    messages.success(request, _("E-book berhasil dihapus."))
    return redirect("staff_ebook_list")


# Daftar jaringan yang diizinkan mengakses e-book.
@staff_permission_required("digital.view_allowednetwork")
def staff_network_list(request):
    return render(
        request,
        "staff/network_list.html",
        {"networks": AllowedNetwork.objects.all().order_by("cidr")},
    )


# Form tambah jaringan baru.
@staff_permission_required("digital.add_allowednetwork")
def staff_network_create(request):
    form = NetworkForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        network = form.save()
        # Catat audit pembuatan jaringan beserta label & CIDR.
        log_action(
            actor=request.user,
            action="network.create",
            entity=network,
            metadata={"label": network.label, "cidr": network.cidr},
        )
        messages.success(request, _("Jaringan berhasil ditambahkan."))
        return redirect("staff_network_list")
    return render(request, "staff/network_form.html", {"form": form})


# Hapus jaringan (hanya via POST).
@staff_permission_required("digital.delete_allowednetwork")
@require_POST
def staff_network_delete(request, pk: int):
    network = get_object_or_404(AllowedNetwork, pk=pk)
    # Catat audit sebelum jaringan dihapus.
    log_action(
        actor=request.user,
        action="network.delete",
        entity=network,
        metadata={"label": network.label, "cidr": network.cidr},
    )
    network.delete()
    messages.success(request, _("Jaringan berhasil dihapus."))
    return redirect("staff_network_list")


import os
from urllib.parse import quote

from django.contrib.auth.decorators import login_required
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import ProtectedError
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.urls import reverse
from django.utils import timezone

from .access import client_ip, is_in_library_network, patron_is_eligible
from .epub import EpubError, extract_epub_text
from .lending import LendingError, borrow_ebook, has_active_loan, return_ebook

# Salt dan masa berlaku token stream PDF (detik).
STREAM_TOKEN_SALT = "ebook-stream"
STREAM_TOKEN_MAX_AGE = 300

LENDING_ERROR_MESSAGES = {
    "ebook_not_found": _("E-book tidak ditemukan atau belum diterbitkan."),
    "patron_not_found": _("Anggota tidak ditemukan."),
    "patron_inactive": _("Akun anggota tidak aktif."),
    "patron_expired": _("Masa berlaku keanggotaan sudah habis."),
    "patron_restricted": _("Anggota sedang dibatasi."),
    "license_unavailable": _("Lisensi e-book sedang tidak aktif."),
    "already_borrowed": _("Anda sudah meminjam e-book ini."),
    "no_copies_available": _("Semua salinan e-book sedang dipinjam. Coba lagi nanti."),
    "loan_not_found": _("Pinjaman e-book tidak ditemukan."),
}


def _lending_error_message(code: str) -> str:
    return str(LENDING_ERROR_MESSAGES.get(code, gettext("Terjadi kesalahan: %(code)s") % {"code": code}))


# Katalog publik: hanya e-book berstatus published.
def ebook_list(request):
    ebooks = EbookAsset.objects.filter(is_published=True).order_by("title", "id")
    return render(request, "ebook/list.html", {"ebooks": ebooks})


# Detail e-book publik; 404 bila belum dipublikasikan.
def ebook_detail(request, pk: int):
    asset = get_object_or_404(EbookAsset, pk=pk, is_published=True)
    # Lisensi aktif menentukan apakah e-book butuh dipinjam sebelum dibaca.
    license_obj = EbookLicense.objects.filter(ebook=asset).first()
    patron = (
        getattr(request.user, "patron", None) if request.user.is_authenticated else None
    )
    active_loan = None
    if patron is not None:
        active_loan = EbookLoan.objects.filter(
            ebook=asset,
            patron=patron,
            returned_at__isnull=True,
            due_at__gt=timezone.now(),
        ).first()
    return render(
        request,
        "ebook/detail.html",
        {"asset": asset, "license": license_obj, "active_loan": active_loan},
    )


# Halaman baca e-book: validasi anggota, jaringan perpustakaan, lalu siapkan viewer.
@login_required
def ebook_read(request, pk: int):
    # Hanya user yang memiliki objek patron (anggota) yang boleh membaca.
    patron = getattr(request.user, "patron", None)
    if patron is None:
        raise PermissionDenied
    # E-book harus ada dan sudah dipublikasikan.
    asset = get_object_or_404(EbookAsset, pk=pk, is_published=True)
    # Cek IP klien berada di jaringan perpustakaan yang diizinkan.
    if not is_in_library_network(client_ip(request)):
        return render(
            request,
            "ebook/viewer.html",
            {
                "asset": asset,
                "patron": patron,
                "error": _("E-book hanya dapat diakses dari komputer di dalam perpustakaan."),
                "stream_url": None,
                "chapters": [],
            },
            status=403,
        )
    # Cek keanggotaan aktif dan belum kedaluwarsa.
    if not patron_is_eligible(patron):
        return render(
            request,
            "ebook/viewer.html",
            {
                "asset": asset,
                "patron": patron,
                "error": _("Keanggotaan tidak aktif atau masa berlaku sudah habis."),
                "stream_url": None,
                "chapters": [],
            },
            status=403,
        )
    # E-book yang punya baris lisensi wajib lisensi aktif dan pinjaman aktif.
    license_row = EbookLicense.objects.filter(ebook=asset).first()
    if license_row is not None:
        error_message = None
        if not license_row.is_active:
            error_message = _("Lisensi e-book sedang tidak aktif.")
        elif not has_active_loan(asset, patron):
            error_message = _("Pinjam e-book terlebih dahulu sebelum membacanya.")
        if error_message:
            return render(
                request,
                "ebook/viewer.html",
                {
                    "asset": asset,
                    "patron": patron,
                    "error": error_message,
                    "stream_url": None,
                    "chapters": [],
                },
                status=403,
            )
    # Konteks default viewer (sukses tanpa error, belum ada konten).
    context = {
        "asset": asset,
        "patron": patron,
        "error": None,
        "stream_url": None,
        "chapters": [],
    }
    if asset.format == EbookAsset.Format.PDF:
        # PDF: buat token bertanda tangan berisi ebook_id + user_id dan URL stream ber-token.
        token = signing.dumps(
            {"ebook_id": asset.pk, "user_id": request.user.pk},
            salt=STREAM_TOKEN_SALT,
        )
        context["stream_url"] = f"{reverse('ebook_stream', args=[asset.pk])}?token={quote(token)}"
    else:
        # EPUB: ekstrak teks per bab dari file lalu kirim ke viewer.
        try:
            with asset.file.open("rb") as file_obj:
                context["chapters"] = extract_epub_text(file_obj)
        except (EpubError, OSError):
            context["error"] = _("Berkas e-book tidak dapat dibaca.")
    return render(request, "ebook/viewer.html", context)


# Endpoint streaming file e-book dengan kontrol token, akun, keanggotaan, dan jaringan.
def ebook_stream(request, pk: int):
    # Ambil token dari query string.
    token = request.GET.get("token", "")
    try:
        # Verifikasi tanda tangan token, salt, dan masa berlaku.
        payload = signing.loads(
            token, salt=STREAM_TOKEN_SALT, max_age=STREAM_TOKEN_MAX_AGE
        )
    except (signing.BadSignature, signing.SignatureExpired):
        return HttpResponseForbidden(_("Tautan e-book tidak valid atau kedaluwarsa."))
    # Pastikan payload berbentuk dict dan ditujukan untuk ebook pk ini.
    if not isinstance(payload, dict) or payload.get("ebook_id") != pk:
        return HttpResponseForbidden(_("Tautan e-book tidak valid."))
    # Token hanya boleh dipakai oleh akun user yang sama saat token dibuat.
    if not request.user.is_authenticated or request.user.pk != payload.get("user_id"):
        return HttpResponseForbidden(_("Tautan e-book bukan untuk akun ini."))
    # Pastikan user adalah anggota (punya patron).
    patron = getattr(request.user, "patron", None)
    if patron is None:
        return HttpResponseForbidden(_("Hanya anggota yang dapat membaca e-book."))
    # Cek keanggotaan masih aktif dan berlaku.
    if not patron_is_eligible(patron):
        return HttpResponseForbidden(_("Keanggotaan tidak aktif atau masa berlaku sudah habis."))
    # Cek akses berasal dari jaringan perpustakaan.
    if not is_in_library_network(client_ip(request)):
        return HttpResponseForbidden(
            _("E-book hanya dapat diakses dari komputer di dalam perpustakaan.")
        )
    # E-book harus masih ada dan sudah dipublikasikan.
    asset = EbookAsset.objects.filter(pk=pk, is_published=True).first()
    if asset is None:
        return HttpResponseForbidden(_("E-book tidak tersedia."))
    # Bila ada baris lisensi: lisensi harus aktif dan anggota punya pinjaman aktif.
    license_row = EbookLicense.objects.filter(ebook=asset).first()
    if license_row is not None:
        if not license_row.is_active:
            return HttpResponseForbidden(_("Lisensi e-book sedang tidak aktif."))
        if not has_active_loan(asset, patron):
            return HttpResponseForbidden(
                _("Pinjam e-book terlebih dahulu sebelum membacanya.")
            )
    # Tidak ada file tersimpan -> 404.
    if not asset.file:
        raise Http404
    # Tentukan MIME type sesuai format.
    content_type = (
        "application/pdf"
        if asset.format == EbookAsset.Format.PDF
        else "application/epub+zip"
    )
    # Buka file; jika hilang di storage kembalikan 404.
    try:
        file_handle = asset.file.open("rb")
    except FileNotFoundError as exc:
        raise Http404 from exc
    # Nama file untuk header Content-Disposition (hanya basename, hindari path traversal).
    filename = os.path.basename(asset.file.name or "")
    response = FileResponse(
        file_handle,
        content_type=content_type,
        as_attachment=False,
        filename=filename,
    )
    # Header keamanan: jangan di-cache, cegah sniffing, batasi framing ke origin sendiri.
    response["Cache-Control"] = "private, no-store"
    response["X-Content-Type-Options"] = "nosniff"
    response["X-Frame-Options"] = "SAMEORIGIN"
    response["Content-Security-Policy"] = "frame-ancestors 'self'"
    return response


# Aksi POST anggota meminjam e-book berlisensi.
@login_required
@require_POST
def ebook_borrow(request, pk: int):
    patron = getattr(request.user, "patron", None)
    if patron is None:
        raise PermissionDenied
    asset = get_object_or_404(EbookAsset, pk=pk, is_published=True)
    try:
        borrow_ebook(ebook_id=asset.pk, patron=patron, actor=request.user)
    except LendingError as exc:
        messages.error(request, _lending_error_message(exc.code))
    else:
        messages.success(request, _("E-book berhasil dipinjam."))
    return redirect("ebook_detail", pk=asset.pk)


# Aksi POST anggota mengembalikan e-book miliknya sendiri.
@login_required
@require_POST
def ebook_return(request, loan_id: int):
    patron = getattr(request.user, "patron", None)
    if patron is None:
        raise PermissionDenied
    loan = EbookLoan.objects.filter(pk=loan_id, patron=patron).first()
    if loan is None:
        # Pinjaman teranonimkan (patron NULL) yang sudah dikembalikan tetap dianggap idempoten.
        loan = get_object_or_404(
            EbookLoan, pk=loan_id, patron__isnull=True, returned_at__isnull=False
        )
    if loan.returned_at is not None:
        messages.info(request, _("E-book sudah dikembalikan."))
        return redirect("member_account")
    try:
        return_ebook(loan_id=loan.pk, patron=patron, now=timezone.now())
    except LendingError as exc:
        messages.error(request, _lending_error_message(exc.code))
    else:
        messages.success(request, _("E-book berhasil dikembalikan."))
    return redirect("member_account")


# Halaman staf untuk mengatur lisensi e-book (kuota salinan & lama pinjam).
@staff_permission_required("digital.change_ebookasset")
def staff_ebook_license(request, pk: int):
    ebook = get_object_or_404(EbookAsset, pk=pk)
    existing = EbookLicense.objects.filter(ebook=ebook).first()
    created = existing is None
    # GET/invalid POST tidak boleh menyimpan lisensi default secara diam-diam.
    license_obj = existing if existing is not None else EbookLicense(ebook=ebook)
    form = EbookLicenseForm(request.POST or None, instance=license_obj)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        log_action(
            actor=request.user,
            action="ebook.license_update",
            entity=ebook,
            metadata={
                "created": created,
                "changed": form.changed_data,
                "concurrent_loans": saved.concurrent_loans,
                "loan_days": saved.loan_days,
                "is_active": saved.is_active,
            },
        )
        messages.success(request, _("Lisensi e-book berhasil disimpan."))
        return redirect("staff_ebook_list")
    return render(
        request,
        "staff/ebook_license_form.html",
        {"form": form, "ebook": ebook, "license": existing},
    )

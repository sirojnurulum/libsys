# View modul ILL: daftar/filter permintaan, form pengajuan, detail, dan aksi transisi status.
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from core.decorators import staff_permission_required

from .forms import IllReceiveForm, IllRequestForm
from .models import IllRequest
from .services import (
    IllError,
    cancel_request,
    create_request,
    mark_received,
    mark_returned,
    mark_shipped,
)

# Pemetaan kode error domain (IllError.code) -> pesan Bahasa Indonesia untuk pengguna.
ERROR_MESSAGES = {
    "patron_not_found": _("Anggota tidak ditemukan."),
    "patron_inactive": _("Anggota tidak aktif."),
    "patron_expired": _("Masa berlaku keanggotaan sudah habis."),
    "patron_restricted": _("Anggota sedang terkena restriksi."),
    "invalid_title": _("Judul permintaan ILL wajib diisi."),
    "request_not_found": _("Permintaan ILL tidak ditemukan."),
    "invalid_status": _("Status permintaan ILL tidak mengizinkan aksi ini."),
    "invalid_due_date": _("Tanggal jatuh tempo tidak valid atau sudah lewat."),
}


def _error_message(code: str) -> str:
    # Ambil pesan dari peta; kode tak dikenal -> pesan generik + kode.
    return str(ERROR_MESSAGES.get(code, gettext("Terjadi kesalahan: %(code)s") % {"code": code}))


def _redirect_detail(pk):
    # Helper redirect ke halaman detail permintaan ILL.
    return redirect(reverse("staff_ill_detail", args=[pk]))


# Daftar seluruh permintaan ILL dengan filter status opsional (?status=...).
@staff_permission_required("ill.view_illrequest")
def staff_ill_list(request):
    requests = IllRequest.objects.select_related("patron", "created_by").order_by(
        "-created_at", "-id"
    )
    valid_statuses = {choice[0] for choice in IllRequest.Status.choices}
    current_status = request.GET.get("status", "").strip()
    if current_status not in valid_statuses:
        current_status = ""
    if current_status:
        requests = requests.filter(status=current_status)
    return render(
        request,
        "staff/ill_list.html",
        {
            "requests": requests,
            "statuses": IllRequest.Status.choices,
            "current_status": current_status,
        },
    )


# Form pengajuan permintaan ILL baru.
@staff_permission_required("ill.add_illrequest")
def staff_ill_create(request):
    form = IllRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            ill_request = create_request(
                patron_id=data["patron"].pk,
                title=data["title"],
                author=data.get("author") or "",
                isbn=data.get("isbn") or "",
                lender_name=data.get("lender_name") or "",
                notes=data.get("notes") or "",
                actor=request.user,
            )
        except IllError as exc:
            form.add_error(None, _error_message(exc.code))
        else:
            messages.success(request, _("Permintaan ILL berhasil dibuat."))
            return _redirect_detail(ill_request.pk)
    return render(
        request,
        "staff/ill_form.html",
        {"form": form, "heading": _("Buat Permintaan ILL"), "back_url": "/staf/ill/"},
    )


# Detail permintaan ILL beserta tombol aksi sesuai status saat ini.
@staff_permission_required("ill.view_illrequest")
def staff_ill_detail(request, pk: int):
    ill_request = get_object_or_404(
        IllRequest.objects.select_related("patron", "created_by"), pk=pk
    )
    return render(
        request,
        "staff/ill_detail.html",
        {"ill": ill_request, "receive_form": IllReceiveForm()},
    )


# Tandai permintaan requested sebagai dikirim oleh lender.
@staff_permission_required("ill.change_illrequest")
@require_POST
def staff_ill_ship(request, pk: int):
    get_object_or_404(IllRequest, pk=pk)
    try:
        mark_shipped(pk, actor=request.user)
    except IllError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, _("Permintaan ILL ditandai dikirim."))
    return _redirect_detail(pk)


# Tandai permintaan shipped sebagai diterima dengan tanggal jatuh tempo.
@staff_permission_required("ill.change_illrequest")
@require_POST
def staff_ill_receive(request, pk: int):
    get_object_or_404(IllRequest, pk=pk)
    form = IllReceiveForm(request.POST)
    if not form.is_valid():
        first_error = next(iter(form.errors.values()))[0]
        messages.error(request, str(first_error))
        return _redirect_detail(pk)
    try:
        mark_received(pk, actor=request.user, due_date=form.cleaned_data["due_date"])
    except IllError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, _("Permintaan ILL ditandai diterima."))
    return _redirect_detail(pk)


# Tandai permintaan received sebagai dikembalikan ke lender.
@staff_permission_required("ill.change_illrequest")
@require_POST
def staff_ill_return(request, pk: int):
    get_object_or_404(IllRequest, pk=pk)
    try:
        mark_returned(pk, actor=request.user)
    except IllError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, _("Permintaan ILL ditandai dikembalikan."))
    return _redirect_detail(pk)


# Batalkan permintaan berstatus requested atau shipped.
@staff_permission_required("ill.change_illrequest")
@require_POST
def staff_ill_cancel(request, pk: int):
    get_object_or_404(IllRequest, pk=pk)
    try:
        cancel_request(pk, actor=request.user)
    except IllError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, _("Permintaan ILL dibatalkan."))
    return _redirect_detail(pk)

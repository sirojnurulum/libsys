# View modul serials: kelola langganan terbitan berkala, terbitan, dan aksi klaim.
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.decorators import staff_permission_required

from .forms import SerialIssueForm, SerialSubscriptionForm
from .models import SerialIssue, SerialSubscription
from .services import (
    SerialError,
    add_issue,
    claim_overdue_issues,
    create_subscription,
    receive_issue,
    skip_issue,
    update_subscription,
)

# Pemetaan kode error domain (SerialError.code) -> pesan Bahasa Indonesia untuk pengguna.
ERROR_MESSAGES = {
    "bib_not_found": "Bibliografi tidak ditemukan.",
    "invalid_frequency": "Frekuensi tidak valid.",
    "start_date_required": "Tanggal mulai wajib diisi.",
    "invalid_start_date": "Tanggal mulai tidak valid.",
    "invalid_end_date": "Tanggal akhir tidak valid.",
    "invalid_date_range": "Tanggal akhir tidak boleh sebelum tanggal mulai.",
    "invalid_claim_after_days": "Batas klaim tidak boleh negatif.",
    "subscription_not_found": "Langganan terbitan tidak ditemukan.",
    "subscription_inactive": "Langganan terbitan tidak aktif.",
    "subscription_ended": "Langganan terbitan sudah berakhir.",
    "expected_date_required": "Tanggal perkiraan wajib diisi.",
    "invalid_expected_date": "Tanggal perkiraan tidak valid.",
    "duplicate_issue": "Terbitan dengan volume dan nomor ini sudah ada.",
    "issue_not_found": "Terbitan tidak ditemukan.",
    "invalid_status": "Status terbitan tidak mengizinkan aksi ini.",
    "invalid_received_date": "Tanggal terima tidak valid.",
}

# URL halaman daftar langganan terbitan (dipakai untuk redirect & tautan kembali).
LIST_URL = "/staf/serials/"


def _error_message(code: str) -> str:
    # Ambil pesan dari peta; kode tak dikenal -> pesan generik + kode.
    return ERROR_MESSAGES.get(code, f"Terjadi kesalahan: {code}")


def _redirect_detail(pk):
    # Helper redirect ke halaman detail langganan terbitan.
    return redirect("staff_serial_detail", pk=pk)


# Daftar seluruh langganan terbitan berkala.
@staff_permission_required("serials.view_serialsubscription")
def staff_serial_list(request):
    subscriptions = SerialSubscription.objects.select_related("bib").order_by("-created_at", "-id")
    return render(
        request,
        "staff/serials_subscription_list.html",
        {"subscriptions": subscriptions},
    )


# Form tambah langganan terbitan baru.
@staff_permission_required("serials.add_serialsubscription")
def staff_serial_create(request):
    form = SerialSubscriptionForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            create_subscription(
                actor=request.user,
                bib_id=data["bib"].pk,
                vendor_name=data.get("vendor_name") or "",
                issn=data.get("issn") or "",
                frequency=data["frequency"],
                start_date=data["start_date"],
                end_date=data.get("end_date"),
                claim_after_days=data["claim_after_days"],
                is_active=data.get("is_active", False),
                notes=data.get("notes") or "",
            )
        except SerialError as exc:
            form.add_error(None, _error_message(exc.code))
        else:
            messages.success(request, "Langganan terbitan berhasil ditambahkan.")
            return redirect("staff_serial_list")
    return render(
        request,
        "staff/serials_subscription_form.html",
        {
            "form": form,
            "heading": "Tambah Langganan Terbitan",
            "back_url": LIST_URL,
        },
    )


# Form ubah langganan terbitan yang sudah ada.
@staff_permission_required("serials.change_serialsubscription")
def staff_serial_edit(request, pk: int):
    subscription = get_object_or_404(SerialSubscription, pk=pk)
    form = SerialSubscriptionForm(request.POST or None, instance=subscription)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            update_subscription(
                subscription.pk,
                actor=request.user,
                bib_id=data["bib"].pk,
                vendor_name=data.get("vendor_name") or "",
                issn=data.get("issn") or "",
                frequency=data["frequency"],
                start_date=data["start_date"],
                end_date=data.get("end_date"),
                claim_after_days=data["claim_after_days"],
                is_active=data.get("is_active", False),
                notes=data.get("notes") or "",
            )
        except SerialError as exc:
            form.add_error(None, _error_message(exc.code))
        else:
            messages.success(request, "Langganan terbitan berhasil diperbarui.")
            return redirect("staff_serial_list")
    return render(
        request,
        "staff/serials_subscription_form.html",
        {
            "form": form,
            "heading": "Ubah Langganan Terbitan",
            "subscription": subscription,
            "back_url": f"/staf/serials/{subscription.pk}/",
        },
    )


# Detail langganan terbitan beserta daftar terbitan dan form tambah terbitan.
@staff_permission_required("serials.view_serialsubscription")
def staff_serial_detail(request, pk: int):
    subscription = get_object_or_404(SerialSubscription.objects.select_related("bib"), pk=pk)
    issues = subscription.issues.select_related("subscription").order_by("expected_date", "id")
    return render(
        request,
        "staff/serials_subscription_detail.html",
        {
            "subscription": subscription,
            "issues": issues,
            "issue_form": SerialIssueForm(),
            "back_url": LIST_URL,
        },
    )


# Tambah satu terbitan pada langganan (POST dari halaman detail).
@staff_permission_required("serials.change_serialsubscription")
@require_POST
def staff_serial_issue_add(request, pk: int):
    subscription = get_object_or_404(SerialSubscription, pk=pk)
    form = SerialIssueForm(request.POST)
    if form.is_valid():
        data = form.cleaned_data
        try:
            add_issue(
                subscription.pk,
                actor=request.user,
                volume=data.get("volume") or "",
                issue_number=data.get("issue_number") or "",
                expected_date=data["expected_date"],
                notes=data.get("notes") or "",
            )
        except SerialError as exc:
            messages.error(request, _error_message(exc.code))
        else:
            messages.success(request, "Terbitan berhasil ditambahkan.")
    else:
        # Tampilkan error validasi form pertama dalam Bahasa Indonesia.
        first_error = next(iter(form.errors.values()))[0]
        messages.error(request, str(first_error))
    return _redirect_detail(subscription.pk)


# Tandai terbitan sudah diterima (POST).
@staff_permission_required("serials.change_serialsubscription")
@require_POST
def staff_serial_issue_receive(request, issue_pk: int):
    issue = get_object_or_404(SerialIssue.objects.select_related("subscription"), pk=issue_pk)
    subscription_id = issue.subscription_id
    try:
        receive_issue(issue.pk, actor=request.user)
    except SerialError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, "Terbitan ditandai sudah diterima.")
    return _redirect_detail(subscription_id)


# Lewati terbitan (tidak akan diterima) (POST).
@staff_permission_required("serials.change_serialsubscription")
@require_POST
def staff_serial_issue_skip(request, issue_pk: int):
    issue = get_object_or_404(SerialIssue.objects.select_related("subscription"), pk=issue_pk)
    subscription_id = issue.subscription_id
    try:
        skip_issue(issue.pk, actor=request.user)
    except SerialError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, "Terbitan dilewati.")
    return _redirect_detail(subscription_id)


# Tandai semua terbitan terlambat sebagai klaim (POST dari halaman daftar).
@staff_permission_required("serials.change_serialsubscription")
@require_POST
def staff_serial_claim_all(request):
    count = claim_overdue_issues(actor=request.user)
    messages.success(request, f"{count} terbitan ditandai sebagai klaim.")
    return redirect("staff_serial_list")

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from core.decorators import staff_permission_required

from .forms import MemberLoginForm, PatronRegistrationForm, RestrictionForm


class MemberLoginView(LoginView):
    template_name = "patrons/login.html"
    form_class = MemberLoginForm
    redirect_authenticated_user = True


@staff_permission_required("patrons.add_patron")
def staff_register_patron(request):
    if request.method == "POST":
        form = PatronRegistrationForm(request.POST, actor=request.user)
        if form.is_valid():
            try:
                patron = form.save()
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, f"Anggota {patron.member_no} berhasil didaftarkan.")
                return redirect(reverse("staff_home"))
    else:
        form = PatronRegistrationForm()
    return render(request, "patrons/staff_register.html", {"form": form})


from django.utils import timezone
from django.views.decorators.http import require_POST

from circulation.models import Fine, Hold, Loan
from circulation.services import (
    CirculationError,
    add_restriction,
    place_hold,
    renew_loan,
    revoke_restriction,
    settle_fine,
)
from core.decorators import staff_permission_required

from .models import Patron, PatronRestriction


@staff_permission_required("patrons.view_patron")
def staff_patron_detail(request, member_no: str):
    patron = get_object_or_404(Patron, member_no=member_no)
    context = {
        "patron": patron,
        "active_loans": Loan.objects.filter(
            patron=patron, returned_at__isnull=True
        ).select_related("item__bib").order_by("due_at"),
        "outstanding_fines": Fine.objects.filter(
            patron=patron, paid_at__isnull=True
        ).select_related("loan__item__bib").order_by("assessed_at"),
        "active_restrictions": PatronRestriction.objects.filter(
            patron=patron, revoked_at__isnull=True
        ).order_by("created_at"),
        "restriction_form": RestrictionForm(),
    }
    return render(request, "staff/patron_detail.html", context)


def _service_error_message(code: str) -> str:
    messages_map = {
        "fine_already_paid": "Denda sudah dilunasi.",
        "invalid_fine_amount": "Nominal denda tidak valid.",
        "restriction_reason_required": "Alasan restriksi wajib diisi.",
        "patron_not_found": "Anggota tidak ditemukan.",
        "restriction_not_found": "Restriksi tidak ditemukan.",
        "fine_not_found": "Denda tidak ditemukan.",
    }
    return messages_map.get(code, f"Terjadi kesalahan: {code}")


@staff_permission_required("patrons.change_patron")
@require_POST
def staff_add_restriction(request, member_no: str):
    patron = get_object_or_404(Patron, member_no=member_no)
    form = RestrictionForm(request.POST)
    if form.is_valid():
        try:
            add_restriction(
                patron_id=patron.id,
                reason=form.cleaned_data["reason"],
                actor=request.user,
                expires_at=form.cleaned_data["expires_at"],
            )
        except CirculationError as exc:
            messages.error(request, _service_error_message(exc.code))
        else:
            messages.success(request, "Restriksi berhasil ditambahkan.")
    else:
        messages.error(request, "Data restriksi tidak valid.")
    return redirect("staff_patron_detail", member_no=patron.member_no)


@staff_permission_required("patrons.change_patron")
@require_POST
def staff_revoke_restriction(request, member_no: str, pk: int):
    patron = get_object_or_404(Patron, member_no=member_no)
    restriction = get_object_or_404(PatronRestriction, pk=pk, patron=patron)
    try:
        revoke_restriction(restriction_id=restriction.pk, actor=request.user)
    except CirculationError as exc:
        messages.error(request, _service_error_message(exc.code))
    else:
        messages.success(request, "Restriksi berhasil dicabut.")
    return redirect("staff_patron_detail", member_no=patron.member_no)


@staff_permission_required("circulation.change_fine")
@require_POST
def staff_settle_fine(request, member_no: str, pk: int):
    patron = get_object_or_404(Patron, member_no=member_no)
    fine = get_object_or_404(Fine, pk=pk, patron=patron)
    try:
        settle_fine(fine_id=fine.pk, actor=request.user, now=timezone.now())
    except CirculationError as exc:
        messages.error(request, _service_error_message(exc.code))
    else:
        messages.success(request, "Denda berhasil dilunasi.")
    return redirect("staff_patron_detail", member_no=patron.member_no)


@login_required
def member_account(request):
    patron = getattr(request.user, "patron", None)
    if patron is None:
        raise PermissionDenied
    active_loans = Loan.objects.filter(
        patron=patron, returned_at__isnull=True
    ).select_related("item__bib").order_by("due_at")
    history = (
        Loan.objects.filter(patron=patron, returned_at__isnull=False)
        .select_related("item__bib").order_by("-returned_at")
        if patron.history_retention_opt_in
        else Loan.objects.none()
    )
    outstanding_fines = Fine.objects.filter(patron=patron, paid_at__isnull=True)
    active_holds = Hold.objects.filter(
        patron=patron, status__in=("pending", "ready")
    ).select_related("bib")
    return render(
        request,
        "patrons/account.html",
        {
            "patron": patron,
            "active_loans": active_loans,
            "history": history,
            "outstanding_fines": outstanding_fines,
            "active_holds": active_holds,
        },
    )


def _member_error_message(code: str) -> str:
    messages_map = {
        "loan_not_found": "Pinjaman tidak ditemukan.",
        "loan_returned": "Pinjaman sudah dikembalikan.",
        "patron_missing": "Data anggota tidak ditemukan.",
        "loan_overdue": "Pinjaman terlambat tidak dapat diperpanjang.",
        "policy_missing": "Kebijakan pinjam belum diatur.",
        "renewal_limit": "Batas perpanjangan telah tercapai.",
        "patron_inactive": "Akun anggota tidak aktif.",
        "patron_expired": "Masa berlaku keanggotaan telah berakhir.",
        "patron_restricted": "Akun anggota sedang dibatasi.",
        "renew_blocked_hold": "Buku sedang menunggu anggota lain.",
        "bib_not_found": "Judul tidak ditemukan.",
        "duplicate_hold": "Anda sudah memiliki reservasi aktif untuk judul ini.",
    }
    return messages_map.get(code, f"Terjadi kesalahan: {code}")


@login_required
@require_POST
def account_renew(request, loan_id: int):
    patron = getattr(request.user, "patron", None)
    if patron is None:
        raise PermissionDenied
    loan = get_object_or_404(Loan, pk=loan_id, patron=patron, returned_at__isnull=True)
    try:
        renew_loan(loan_id=loan.pk, actor=request.user, now=timezone.now())
    except CirculationError as exc:
        messages.error(request, _member_error_message(exc.code))
    else:
        messages.success(request, "Pinjaman berhasil diperpanjang.")
    return redirect("member_account")


@login_required
@require_POST
def account_reserve(request, bib_id: int):
    patron = getattr(request.user, "patron", None)
    if patron is None:
        raise PermissionDenied
    try:
        place_hold(bib_id=bib_id, patron=patron)
    except CirculationError as exc:
        messages.error(request, _member_error_message(exc.code))
        return redirect("member_account")
    messages.success(request, "Reservasi berhasil dibuat.")
    return redirect("opac_detail", pk=bib_id)


from zipfile import BadZipFile

from django.http import HttpResponse
from openpyxl.utils.exceptions import InvalidFileException

from .excel import export_patrons_workbook, import_patrons_workbook


@staff_permission_required("patrons.can_export_patrons")
def patron_export(request):
    data = export_patrons_workbook().getvalue()
    response = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="anggota-libsys.xlsx"'
    return response


@staff_permission_required("patrons.add_patron")
def patron_import(request):
    context = {
        "heading": "Impor Anggota Excel",
        "form_action": request.path,
        "result": None,
        "error": None,
        "back_url": "/staf/",
        "show_items": False,
        "created_label": "Anggota baru",
    }
    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            context["error"] = "Pilih berkas Excel terlebih dahulu."
        else:
            try:
                result = import_patrons_workbook(upload, actor=request.user)
            except (InvalidFileException, BadZipFile, KeyError, ValueError) as exc:
                context["error"] = f"Gagal membaca berkas Excel: {exc}"
            else:
                context["result"] = {
                    "created": result.created,
                    "items": 0,
                    "skipped": result.skipped,
                    "errors": result.errors,
                }
                messages.success(request, "Impor anggota selesai.")
    return render(request, "staff/import_excel.html", context)


from django.http import HttpResponse as QrHttpResponse

from core.qr import svg_for


@staff_permission_required("patrons.view_patron")
def staff_patron_card(request, member_no: str):
    patron = get_object_or_404(Patron, member_no=member_no)
    return render(request, "staff/patron_card.html", {"patron": patron})


@staff_permission_required("patrons.view_patron")
def staff_patron_qr(request, member_no: str):
    patron = get_object_or_404(Patron, member_no=member_no)
    return QrHttpResponse(svg_for(patron.member_no), content_type="image/svg+xml")

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from core.decorators import staff_permission_required

from .forms import MemberLoginForm, PatronRegistrationForm, RestrictionForm


class MemberLoginView(LoginView):
    # Halaman login anggota memakai form kustom MemberLoginForm (nomor anggota atau email)
    template_name = "patrons/login.html"
    form_class = MemberLoginForm
    redirect_authenticated_user = True  # user yang sudah login langsung dialihkan


@staff_permission_required("patrons.add_patron")
def staff_register_patron(request):
    # Halaman petugas untuk mendaftarkan anggota baru
    if request.method == "POST":
        # actor=request.user diteruskan untuk audit log pendaftaran
        form = PatronRegistrationForm(request.POST, actor=request.user)
        if form.is_valid():
            try:
                patron = form.save()
            except ValidationError as exc:
                # Error validasi dari service (mis. duplikasi) ditaruh sebagai error non-field
                form.add_error(None, exc)
            else:
                # Sukses: notifikasi & kembali ke beranda staf
                messages.success(
                    request,
                    gettext("Anggota %(member_no)s berhasil didaftarkan.")
                    % {"member_no": patron.member_no},
                )
                return redirect(reverse("staff_home"))
    else:
        form = PatronRegistrationForm()
    return render(request, "patrons/staff_register.html", {"form": form})


from django.utils import timezone
from django.views.decorators.http import require_POST

from circulation.hold_jobs import cancel_hold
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
from digital.models import EbookLoan

from .models import Patron, PatronRestriction


@staff_permission_required("patrons.view_patron")
def staff_patron_detail(request, member_no: str):
    # Halaman detail anggota untuk petugas: menampilkan pinjaman aktif, denda belum lunas,
    # restriksi aktif, dan form untuk menambah restriksi baru.
    patron = get_object_or_404(Patron, member_no=member_no)
    context = {
        "patron": patron,
        # Pinjaman yang masih terbuka, urut jatuh tempo terdekat
        "active_loans": Loan.objects.filter(
            patron=patron, returned_at__isnull=True
        ).select_related("item__bib").order_by("due_at"),
        # Denda yang belum dibayar, urut waktu penetapan
        "outstanding_fines": Fine.objects.filter(
            patron=patron, paid_at__isnull=True
        ).select_related("loan__item__bib").order_by("assessed_at"),
        # Restriksi yang belum dicabut
        "active_restrictions": PatronRestriction.objects.filter(
            patron=patron, revoked_at__isnull=True
        ).order_by("created_at"),
        "restriction_form": RestrictionForm(),
    }
    return render(request, "staff/patron_detail.html", context)


def _service_error_message(code: str) -> str:
    # Pemetaan kode error service sirkulasi -> pesan Indonesia untuk petugas
    messages_map = {
        "fine_already_paid": _("Denda sudah dilunasi."),
        "invalid_fine_amount": _("Nominal denda tidak valid."),
        "restriction_reason_required": _("Alasan restriksi wajib diisi."),
        "patron_not_found": _("Anggota tidak ditemukan."),
        "restriction_not_found": _("Restriksi tidak ditemukan."),
        "fine_not_found": _("Denda tidak ditemukan."),
    }
    return str(messages_map.get(code, gettext("Terjadi kesalahan: %(code)s") % {"code": code}))


@staff_permission_required("patrons.change_patron")
@require_POST
def staff_add_restriction(request, member_no: str):
    # Aksi POST petugas: menambah restriksi pada anggota
    patron = get_object_or_404(Patron, member_no=member_no)
    form = RestrictionForm(request.POST)
    if form.is_valid():
        try:
            # Delegasi ke service circulation.add_restriction (validasi & audit log ada di sana)
            add_restriction(
                patron_id=patron.pk,
                reason=form.cleaned_data["reason"],
                actor=request.user,
                expires_at=form.cleaned_data["expires_at"],
            )
        except CirculationError as exc:
            messages.error(request, _service_error_message(exc.code))
        else:
            messages.success(request, _("Restriksi berhasil ditambahkan."))
    else:
        messages.error(request, _("Data restriksi tidak valid."))
    return redirect("staff_patron_detail", member_no=patron.member_no)


@staff_permission_required("patrons.change_patron")
@require_POST
def staff_revoke_restriction(request, member_no: str, pk: int):
    # Aksi POST petugas: mencabut restriksi milik anggota tertentu
    patron = get_object_or_404(Patron, member_no=member_no)
    # Pastikan restriksi yang dicabut memang milik anggota ini (cegah akses lintas anggota)
    restriction = get_object_or_404(PatronRestriction, pk=pk, patron=patron)
    try:
        revoke_restriction(restriction_id=restriction.pk, actor=request.user)
    except CirculationError as exc:
        messages.error(request, _service_error_message(exc.code))
    else:
        messages.success(request, _("Restriksi berhasil dicabut."))
    return redirect("staff_patron_detail", member_no=patron.member_no)


@staff_permission_required("circulation.change_fine")
@require_POST
def staff_settle_fine(request, member_no: str, pk: int):
    # Aksi POST petugas: melunasi denda milik anggota tertentu
    patron = get_object_or_404(Patron, member_no=member_no)
    # Pastikan denda yang dilunasi memang milik anggota ini
    fine = get_object_or_404(Fine, pk=pk, patron=patron)
    try:
        # Delegasi ke service settle_fine (membuat Payment, menandai lunas, anonimisasi bila perlu)
        settle_fine(fine_id=fine.pk, actor=request.user, now=timezone.now())
    except CirculationError as exc:
        messages.error(request, _service_error_message(exc.code))
    else:
        messages.success(request, _("Denda berhasil dilunasi."))
    return redirect("staff_patron_detail", member_no=patron.member_no)


@login_required
def member_account(request):
    # Halaman akun anggota: pinjaman aktif, riwayat (hanya jika opt-in), denda, reservasi, e-book.
    patron = getattr(request.user, "patron", None)
    if patron is None:
        # User yang login tapi bukan anggota -> tolak akses
        raise PermissionDenied
    # Pinjaman aktif diurutkan berdasarkan jatuh tempo terdekat
    active_loans = Loan.objects.filter(
        patron=patron, returned_at__isnull=True
    ).select_related("item__bib").order_by("due_at")
    # PRIVASI: riwayat pinjam hanya ditampilkan bila anggota memilih menyimpan riwayat (opt-in)
    history = (
        Loan.objects.filter(patron=patron, returned_at__isnull=False)
        .select_related("item__bib").order_by("-returned_at")
        if patron.history_retention_opt_in
        else Loan.objects.none()
    )
    # Denda yang belum lunas
    outstanding_fines = Fine.objects.filter(patron=patron, paid_at__isnull=True)
    # Reservasi aktif anggota (status pending atau ready)
    active_holds = Hold.objects.filter(
        patron=patron, status__in=("pending", "ready")
    ).select_related("bib")
    # Pinjaman e-book aktif milik anggota untuk ditampilkan di halaman akun.
    ebook_loans = EbookLoan.objects.filter(
        patron=patron, returned_at__isnull=True, due_at__gt=timezone.now()
    ).select_related("ebook").order_by("due_at")
    return render(
        request,
        "patrons/account.html",
        {
            "patron": patron,
            "active_loans": active_loans,
            "history": history,
            "outstanding_fines": outstanding_fines,
            "active_holds": active_holds,
            "ebook_loans": ebook_loans,
        },
    )


def _member_error_message(code: str) -> str:
    # Pemetaan kode error service sirkulasi -> pesan Indonesia untuk anggota
    messages_map = {
        "loan_not_found": _("Pinjaman tidak ditemukan."),
        "loan_returned": _("Pinjaman sudah dikembalikan."),
        "patron_missing": _("Data anggota tidak ditemukan."),
        "loan_overdue": _("Pinjaman terlambat tidak dapat diperpanjang."),
        "policy_missing": _("Kebijakan pinjam belum diatur."),
        "renewal_limit": _("Batas perpanjangan telah tercapai."),
        "patron_inactive": _("Akun anggota tidak aktif."),
        "patron_expired": _("Masa berlaku keanggotaan telah berakhir."),
        "patron_restricted": _("Akun anggota sedang dibatasi."),
        "renew_blocked_hold": _("Buku sedang menunggu anggota lain."),
        "bib_not_found": _("Judul tidak ditemukan."),
        "duplicate_hold": _("Anda sudah memiliki reservasi aktif untuk judul ini."),
        "hold_not_found": _("Reservasi tidak ditemukan."),
        "hold_not_cancellable": _("Reservasi tidak dapat dibatalkan."),
    }
    return str(messages_map.get(code, gettext("Terjadi kesalahan: %(code)s") % {"code": code}))


@login_required
@require_POST
def account_renew(request, loan_id: int):
    # Aksi POST anggota: memperpanjang pinjaman miliknya sendiri
    patron = getattr(request.user, "patron", None)
    if patron is None:
        raise PermissionDenied
    # Filter patron=patron memastikan anggota hanya bisa memperpanjang pinjamannya sendiri
    loan = get_object_or_404(Loan, pk=loan_id, patron=patron, returned_at__isnull=True)
    try:
        renew_loan(loan_id=loan.pk, actor=request.user, now=timezone.now())
    except CirculationError as exc:
        messages.error(request, _member_error_message(exc.code))
    else:
        messages.success(request, _("Pinjaman berhasil diperpanjang."))
    return redirect("member_account")


@login_required
@require_POST
def account_reserve(request, bib_id: int):
    # Aksi POST anggota: membuat reservasi (hold) untuk sebuah judul
    patron = getattr(request.user, "patron", None)
    if patron is None:
        raise PermissionDenied
    try:
        place_hold(bib_id=bib_id, patron=patron, actor=request.user)
    except CirculationError as exc:
        # Gagal -> tampilkan pesan dan kembali ke halaman akun
        messages.error(request, _member_error_message(exc.code))
        return redirect("member_account")
    messages.success(request, _("Reservasi berhasil dibuat."))
    # Sukses -> kembali ke halaman detail judul (OPAC)
    return redirect("opac_detail", pk=bib_id)


@login_required
@require_POST
def member_cancel_hold(request, pk: int):
    # Aksi POST anggota: membatalkan reservasi (hold) miliknya sendiri.
    patron = getattr(request.user, "patron", None)
    if patron is None:
        # User yang login tapi bukan anggota -> tolak akses.
        raise PermissionDenied
    # Filter patron=patron memastikan anggota hanya bisa membatalkan hold miliknya (lain -> 404).
    hold = get_object_or_404(Hold, pk=pk, patron=patron)
    try:
        cancel_hold(hold_id=hold.pk, patron=patron, actor=request.user, now=timezone.now())
    except CirculationError as exc:
        messages.error(request, _member_error_message(exc.code))
    else:
        messages.success(request, _("Reservasi berhasil dibatalkan."))
    return redirect("member_account")


from zipfile import BadZipFile

from django.http import HttpResponse
from openpyxl.utils.exceptions import InvalidFileException

from .excel import export_patrons_workbook, import_patrons_workbook


@staff_permission_required("patrons.can_export_patrons")
def patron_export(request):
    # Unduh seluruh data anggota sebagai file Excel (.xlsx)
    # getvalue() mengambil isi BytesIO hasil pembuatan workbook
    data = export_patrons_workbook().getvalue()
    response = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    # Header agar browser mengunduh sebagai lampiran dengan nama file tetap
    response["Content-Disposition"] = 'attachment; filename="anggota-libsys.xlsx"'
    return response


@staff_permission_required("patrons.add_patron")
def patron_import(request):
    # Halaman impor data anggota dari file Excel yang diunggah
    context = {
        "heading": _("Impor Anggota Excel"),
        "form_action": request.path,
        "result": None,
        "error": None,
        "back_url": "/staf/",
        "show_items": False,
        "created_label": _("Anggota baru"),
    }
    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            context["error"] = _("Pilih berkas Excel terlebih dahulu.")
        else:
            try:
                # Proses impor baris per baris (baris gagal dilewati, dicatat di result.errors)
                result = import_patrons_workbook(upload, actor=request.user)
            except (InvalidFileException, BadZipFile, KeyError, ValueError) as exc:
                # Error tingkat file (format rusak/kolom wajib hilang) -> tampilkan pesan gagal
                context["error"] = gettext("Gagal membaca berkas Excel: %(error)s") % {"error": exc}
            else:
                # Siapkan ringkasan hasil impor untuk ditampilkan di halaman
                context["result"] = {
                    "created": result.created,
                    "items": 0,
                    "skipped": result.skipped,
                    "errors": result.errors,
                }
                messages.success(request, _("Impor anggota selesai."))
    return render(request, "staff/import_excel.html", context)


from django.http import HttpResponse as QrHttpResponse

from core.qr import svg_for


@staff_permission_required("patrons.view_patron")
def staff_patron_card(request, member_no: str):
    # Halaman kartu anggota (untuk dicetak) berdasarkan nomor anggota
    patron = get_object_or_404(Patron, member_no=member_no)
    return render(request, "staff/patron_card.html", {"patron": patron})


@staff_permission_required("patrons.view_patron")
def staff_patron_qr(request, member_no: str):
    # Endpoint yang mengembalikan gambar QR (SVG) berisi nomor anggota
    patron = get_object_or_404(Patron, member_no=member_no)
    return QrHttpResponse(svg_for(patron.member_no), content_type="image/svg+xml")

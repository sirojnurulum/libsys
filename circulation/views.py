from uuid import uuid4

from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from catalog.models import Item
from core.decorators import staff_permission_required

from .services import CirculationError, checkin_item, checkout_item

# Pemetaan kode error domain (CirculationError.code) -> pesan Bahasa Indonesia untuk pengguna
ERROR_MESSAGES = {
    "item_not_found": _("Eksemplar tidak ditemukan."),
    "patron_not_found": _("Anggota tidak ditemukan."),
    "patron_inactive": _("Akun anggota tidak aktif."),
    "patron_expired": _("Masa berlaku keanggotaan sudah habis."),
    "patron_restricted": _("Anggota sedang dibatasi."),
    "policy_missing": _("Kebijakan pinjam untuk kategori dan jenis koleksi ini belum ada."),
    "fines_blocked": _("Anggota diblokir karena tunggakan denda."),
    "overdue_blocked": _("Anggota diblokir karena terlalu banyak pinjaman terlambat."),
    "max_items": _("Batas jumlah pinjaman anggota sudah tercapai."),
    "item_unavailable": _("Eksemplar tidak tersedia."),
    "item_on_hold": _("Eksemplar ini sedang dititipkan untuk anggota lain."),
    "no_open_loan": _("Tidak ada pinjaman terbuka untuk eksemplar ini."),
    "loan_not_found": _("Pinjaman tidak ditemukan."),
    "loan_returned": _("Pinjaman sudah dikembalikan."),
    "loan_overdue": _("Pinjaman terlambat tidak dapat diperpanjang."),
    "patron_missing": _("Data anggota untuk pinjaman ini tidak tersedia."),
    "renewal_limit": _("Batas perpanjangan sudah tercapai."),
    "renew_blocked_hold": _("Tidak dapat diperpanjang karena ada reservasi lain."),
    "duplicate_hold": _("Anda sudah memiliki reservasi aktif untuk judul ini."),
    "bib_not_found": _("Judul tidak ditemukan."),
    "idempotency_key_required": _("Kunci idempotensi wajib diisi."),
    "idempotency_conflict": _("Kunci idempotensi sudah dipakai untuk transaksi lain."),
    "invalid_condition": _("Kondisi pengembalian tidak valid."),
    "invalid_fine_amount": _("Nominal denda tidak valid."),
}


def _error_message(code: str) -> str:
    # Ambil pesan dari peta; jika kode tidak dikenal, tampilkan pesan generik + kode
    return str(ERROR_MESSAGES.get(code, gettext("Terjadi kesalahan: %(code)s") % {"code": code}))


@staff_permission_required("circulation.add_loan")
def staff_checkout(request):
    # Halaman petugas untuk mencatat peminjaman berdasarkan nomor anggota & barcode eksemplar.
    # idempotency_key baru (UUID) disiapkan per form untuk mencegah double-submit
    context = {
        "idempotency_key": str(uuid4()),
        "member": "",
        "barcode": "",
        "loan": None,
        "error": None,
    }
    if request.method == "POST":
        # Ambil input form dan bersihkan spasi
        member = request.POST.get("member", "").strip()
        barcode = request.POST.get("barcode", "").strip()
        # Pakai kunci idempotensi dari form (hidden field) atau buat baru bila tidak ada
        idempotency_key = request.POST.get("idempotency_key") or str(uuid4())
        context.update({"idempotency_key": idempotency_key, "member": member, "barcode": barcode})
        # Cari eksemplar berdasarkan barcode
        item = Item.objects.filter(barcode=barcode).first()
        if item is None:
            context["error"] = _("Eksemplar tidak ditemukan.")
        else:
            try:
                # Delegasikan seluruh logika bisnis ke service checkout_item
                loan = checkout_item(
                    item_id=item.pk,
                    member_no=member,
                    actor=request.user,
                    idempotency_key=idempotency_key,
                )
            except CirculationError as exc:
                # Error domain -> tampilkan pesan yang dipetakan, form tetap diisi ulang
                context["error"] = _error_message(exc.code)
            else:
                # Sukses: simpan hasil pinjaman untuk ditampilkan
                context["loan"] = loan
                # Rotasi kunci idempotensi agar submit berikutnya adalah transaksi baru
                context["idempotency_key"] = str(uuid4())
                messages.success(
                    request,
                    gettext("Pinjam berhasil: %(title)s. Jatuh tempo %(due)s.")
                    % {"title": item.bib.title, "due": f"{loan.due_at:%d-%m-%Y}"},
                )
    return render(request, "staff/circulation_checkout.html", context)


@staff_permission_required("circulation.change_loan")
def staff_checkin(request):
    # Halaman petugas untuk mencatat pengembalian eksemplar berdasarkan barcode.
    # idempotency_key baru (UUID) disiapkan per form untuk mencegah double-submit
    context = {
        "idempotency_key": str(uuid4()),
        "barcode": "",
        "return_condition": "good",
        "result": None,
        "error": None,
    }
    if request.method == "POST":
        barcode = request.POST.get("barcode", "").strip()
        # Kondisi fisik saat kembali: default "good" bila field tidak dikirim
        return_condition = request.POST.get("return_condition") or "good"
        idempotency_key = request.POST.get("idempotency_key") or str(uuid4())
        context.update(
            {
                "idempotency_key": idempotency_key,
                "barcode": barcode,
                "return_condition": return_condition,
            }
        )
        item = Item.objects.filter(barcode=barcode).first()
        if item is None:
            context["error"] = _("Eksemplar tidak ditemukan.")
        else:
            try:
                # Delegasikan logika pengembalian (termasuk hitung denda & reservasi berikutnya) ke service
                result = checkin_item(
                    item_id=item.pk,
                    actor=request.user,
                    idempotency_key=idempotency_key,
                    condition=return_condition,
                )
            except CirculationError as exc:
                context["error"] = _error_message(exc.code)
            else:
                context["result"] = result
                # Rotasi kunci idempotensi untuk transaksi berikutnya
                context["idempotency_key"] = str(uuid4())
                if result.fine is not None:
                    # Denda ada -> format nominal sen menjadi rupiah di pesan;
                    # bedakan label denda keterlambatan vs denda pengganti (hilang/rusak)
                    label = (
                        gettext("keterlambatan")
                        if result.fine.reason == "late"
                        else gettext("pengganti")
                    )
                    message = gettext("Kembali dicatat. Denda %(label)s: %(amount)s.") % {
                        "label": label,
                        "amount": rupiah(result.fine.amount_cents),
                    }
                else:
                    message = _("Kembali dicatat. Tidak ada denda.")
                messages.success(request, message)
    return render(request, "staff/circulation_checkin.html", context)


from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST

from core.audit import log_action
from patrons.models import Patron

from .forms import FinePolicyForm, HolidayForm
from .models import Holiday, LoanPolicy
from .services import assess_manual_fine
from .templatetags.rupiah import rupiah


@staff_permission_required("circulation.can_adjust_fines")
def fine_policy_list(request):
    # Daftar seluruh kebijakan pinjam/denda, diurutkan per kategori & jenis koleksi
    return render(
        request,
        "staff/fine_policy_list.html",
        {"policies": LoanPolicy.objects.order_by("patron_category", "item_type")},
    )


def _fine_policy_form_view(request, *, pk: int | None):
    # Helper bersama untuk form create (pk None) dan edit (pk terisi) kebijakan denda.
    is_create = pk is None
    instance = None if is_create else get_object_or_404(LoanPolicy, pk=pk)
    if request.method == "POST":
        form = FinePolicyForm(request.POST, instance=instance)
        if form.is_valid():
            policy = form.save()
            # Audit log: catat aksi create/update beserta field yang berubah (changed_data)
            log_action(
                actor=request.user,
                action="loanpolicy.create" if is_create else "loanpolicy.update",
                entity=policy,
                metadata={"changed": form.changed_data},
            )
            messages.success(request, _("Kebijakan denda berhasil disimpan."))
            return redirect("fine_policy_list")
    else:
        form = FinePolicyForm(instance=instance)
    return render(
        request,
        "staff/fine_policy_form.html",
        {"form": form, "is_create": is_create, "policy": instance},
    )


@staff_permission_required("circulation.can_adjust_fines")
def fine_policy_create(request):
    # Tampilan form untuk membuat kebijakan denda baru
    return _fine_policy_form_view(request, pk=None)


@staff_permission_required("circulation.can_adjust_fines")
def fine_policy_edit(request, pk: int):
    # Tampilan form untuk mengubah kebijakan denda yang sudah ada
    return _fine_policy_form_view(request, pk=pk)


@staff_permission_required("circulation.change_fine")
@require_POST
def staff_add_manual_fine(request, member_no: str):
    # Aksi POST petugas: menambahkan denda manual pada anggota tertentu
    patron = get_object_or_404(Patron, member_no=member_no)
    raw_amount = (request.POST.get("amount_rupiah") or "").strip()
    try:
        # Nominal diinput dalam rupiah bulat; konversi ke sen dilakukan setelah validasi
        amount_rupiah = int(raw_amount)
    except ValueError:
        amount_rupiah = 0
    if amount_rupiah <= 0:
        messages.error(request, _("Nominal denda tidak valid."))
        return redirect("staff_patron_detail", member_no=patron.member_no)
    try:
        # Delegasi ke service assess_manual_fine (validasi, lock anggota, audit fine.create)
        fine = assess_manual_fine(
            patron_id=patron.pk, amount_cents=amount_rupiah * 100, actor=request.user
        )
    except CirculationError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(
            request,
            gettext("Denda manual %(amount)s berhasil ditambahkan.")
            % {"amount": rupiah(fine.amount_cents)},
        )
    return redirect("staff_patron_detail", member_no=patron.member_no)


@staff_permission_required("circulation.can_adjust_fines")
def staff_holiday_list(request):
    # Halaman petugas untuk melihat daftar hari libur dan menambah hari libur baru
    if request.method == "POST":
        form = HolidayForm(request.POST)
        if form.is_valid():
            holiday = form.save()
            # Audit log penambahan hari libur beserta tanggal & namanya
            log_action(
                actor=request.user,
                action="holiday.create",
                entity=holiday,
                metadata={"date": holiday.date.isoformat(), "name": holiday.name},
            )
            messages.success(request, _("Hari libur berhasil ditambahkan."))
            return redirect("staff_holiday_list")
    else:
        form = HolidayForm()
    return render(
        request,
        "staff/holiday_list.html",
        {"holidays": Holiday.objects.order_by("date"), "form": form},
    )


@staff_permission_required("circulation.can_adjust_fines")
@require_POST
def staff_holiday_delete(request, pk: int):
    # Aksi POST petugas: menghapus satu hari libur berdasarkan pk
    holiday = get_object_or_404(Holiday, pk=pk)
    # Simpan metadata sebelum record dihapus untuk dicatat di audit
    metadata = {"date": holiday.date.isoformat(), "name": holiday.name}
    # Audit log penghapusan hari libur (entity_id tetap tersimpan sebagai string)
    log_action(actor=request.user, action="holiday.delete", entity=holiday, metadata=metadata)
    holiday.delete()
    messages.success(request, _("Hari libur berhasil dihapus."))
    return redirect("staff_holiday_list")

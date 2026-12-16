from uuid import uuid4

from django.contrib import messages
from django.shortcuts import redirect, render

from catalog.models import Item
from core.decorators import staff_permission_required

from .services import CirculationError, checkin_item, checkout_item

# Pemetaan kode error domain (CirculationError.code) -> pesan Bahasa Indonesia untuk pengguna
ERROR_MESSAGES = {
    "item_not_found": "Eksemplar tidak ditemukan.",
    "patron_not_found": "Anggota tidak ditemukan.",
    "patron_inactive": "Akun anggota tidak aktif.",
    "patron_expired": "Masa berlaku keanggotaan sudah habis.",
    "patron_restricted": "Anggota sedang dibatasi.",
    "policy_missing": "Kebijakan pinjam untuk kategori dan jenis koleksi ini belum ada.",
    "fines_blocked": "Anggota diblokir karena tunggakan denda.",
    "overdue_blocked": "Anggota diblokir karena terlalu banyak pinjaman terlambat.",
    "max_items": "Batas jumlah pinjaman anggota sudah tercapai.",
    "item_unavailable": "Eksemplar tidak tersedia.",
    "item_on_hold": "Eksemplar ini sedang dititipkan untuk anggota lain.",
    "no_open_loan": "Tidak ada pinjaman terbuka untuk eksemplar ini.",
    "loan_not_found": "Pinjaman tidak ditemukan.",
    "loan_returned": "Pinjaman sudah dikembalikan.",
    "loan_overdue": "Pinjaman terlambat tidak dapat diperpanjang.",
    "patron_missing": "Data anggota untuk pinjaman ini tidak tersedia.",
    "renewal_limit": "Batas perpanjangan sudah tercapai.",
    "renew_blocked_hold": "Tidak dapat diperpanjang karena ada reservasi lain.",
    "duplicate_hold": "Anda sudah memiliki reservasi aktif untuk judul ini.",
    "bib_not_found": "Judul tidak ditemukan.",
    "idempotency_key_required": "Kunci idempotensi wajib diisi.",
    "idempotency_conflict": "Kunci idempotensi sudah dipakai untuk transaksi lain.",
}


def _error_message(code: str) -> str:
    # Ambil pesan dari peta; jika kode tidak dikenal, tampilkan pesan generik + kode
    return ERROR_MESSAGES.get(code, f"Terjadi kesalahan: {code}")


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
            context["error"] = "Eksemplar tidak ditemukan."
        else:
            try:
                # Delegasikan seluruh logika bisnis ke service checkout_item
                loan = checkout_item(
                    item_id=item.id,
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
                    f"Pinjam berhasil: {item.bib.title}. Jatuh tempo {loan.due_at:%d-%m-%Y}.",
                )
    return render(request, "staff/circulation_checkout.html", context)


@staff_permission_required("circulation.change_loan")
def staff_checkin(request):
    # Halaman petugas untuk mencatat pengembalian eksemplar berdasarkan barcode.
    # idempotency_key baru (UUID) disiapkan per form untuk mencegah double-submit
    context = {
        "idempotency_key": str(uuid4()),
        "barcode": "",
        "result": None,
        "error": None,
    }
    if request.method == "POST":
        barcode = request.POST.get("barcode", "").strip()
        idempotency_key = request.POST.get("idempotency_key") or str(uuid4())
        context.update({"idempotency_key": idempotency_key, "barcode": barcode})
        item = Item.objects.filter(barcode=barcode).first()
        if item is None:
            context["error"] = "Eksemplar tidak ditemukan."
        else:
            try:
                # Delegasikan logika pengembalian (termasuk hitung denda & reservasi berikutnya) ke service
                result = checkin_item(
                    item_id=item.id,
                    actor=request.user,
                    idempotency_key=idempotency_key,
                )
            except CirculationError as exc:
                context["error"] = _error_message(exc.code)
            else:
                context["result"] = result
                # Rotasi kunci idempotensi untuk transaksi berikutnya
                context["idempotency_key"] = str(uuid4())
                if result.fine is not None:
                    # Denda ada -> format nominal sen menjadi rupiah di pesan
                    message = (
                        "Kembali dicatat. Denda keterlambatan: "
                        f"{rupiah(result.fine.amount_cents)}."
                    )
                else:
                    message = "Kembali dicatat. Tidak ada denda."
                messages.success(request, message)
    return render(request, "staff/circulation_checkin.html", context)


from django.shortcuts import get_object_or_404

from core.audit import log_action

from .forms import FinePolicyForm
from .models import LoanPolicy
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
            messages.success(request, "Kebijakan denda berhasil disimpan.")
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

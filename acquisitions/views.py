# View modul akuisisi: kelola vendor, pesanan pembelian, baris, dan penerimaan item.
from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from core.audit import log_action
from core.decorators import staff_permission_required

from .forms import PurchaseOrderForm, PurchaseOrderLineForm, VendorForm
from .models import PurchaseOrder, PurchaseOrderLine, Vendor
from .services import (
    AcquisitionError,
    add_line,
    cancel_order,
    create_purchase_order,
    mark_ordered,
    receive_order,
    remove_line,
    update_purchase_order,
)

# Pemetaan kode error domain (AcquisitionError.code) -> pesan Bahasa Indonesia untuk pengguna.
ERROR_MESSAGES = {
    "order_not_found": _("Pesanan pembelian tidak ditemukan."),
    "line_not_found": _("Baris pesanan tidak ditemukan."),
    "vendor_not_found": _("Vendor tidak ditemukan."),
    "duplicate_number": _("Nomor pesanan sudah dipakai."),
    "number_required": _("Nomor pesanan wajib diisi."),
    "invalid_status": _("Status pesanan tidak mengizinkan aksi ini."),
    "title_required": _("Judul baris pesanan wajib diisi."),
    "invalid_quantity": _("Jumlah harus minimal 1."),
    "invalid_price": _("Harga satuan tidak boleh negatif."),
    "bib_not_found": _("Judul katalog tidak ditemukan."),
}


def _error_message(code: str) -> str:
    # Ambil pesan dari peta; kode tak dikenal -> pesan generik + kode.
    return str(ERROR_MESSAGES.get(code, gettext("Terjadi kesalahan: %(code)s") % {"code": code}))


def _redirect_po_detail(pk):
    # Helper redirect ke halaman detail pesanan pembelian.
    return redirect(reverse("staff_po_detail", args=[pk]))


# Daftar semua vendor pengadaan.
@staff_permission_required("acquisitions.view_vendor")
def staff_vendor_list(request):
    vendors = Vendor.objects.order_by("name", "id")
    return render(request, "staff/acquisitions_vendor_list.html", {"vendors": vendors})


# Form tambah vendor baru.
@staff_permission_required("acquisitions.add_vendor")
def staff_vendor_create(request):
    form = VendorForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        vendor = form.save()
        log_action(
            actor=request.user,
            action="vendor.create",
            entity=vendor,
            metadata={"name": vendor.name},
        )
        messages.success(request, _("Vendor berhasil ditambahkan."))
        return redirect("staff_vendor_list")
    return render(
        request,
        "staff/acquisitions_vendor_form.html",
        {"form": form, "heading": _("Tambah Vendor"), "back_url": "/staf/akuisisi/vendor/"},
    )


# Form ubah data vendor yang sudah ada.
@staff_permission_required("acquisitions.change_vendor")
def staff_vendor_edit(request, pk: int):
    vendor = get_object_or_404(Vendor, pk=pk)
    form = VendorForm(request.POST or None, instance=vendor)
    if request.method == "POST" and form.is_valid():
        vendor = form.save()
        log_action(
            actor=request.user,
            action="vendor.update",
            entity=vendor,
            metadata={"name": vendor.name},
        )
        messages.success(request, _("Vendor berhasil diperbarui."))
        return redirect("staff_vendor_list")
    return render(
        request,
        "staff/acquisitions_vendor_form.html",
        {
            "form": form,
            "heading": _("Ubah Vendor"),
            "vendor": vendor,
            "back_url": "/staf/akuisisi/vendor/",
        },
    )


# Daftar seluruh pesanan pembelian.
@staff_permission_required("acquisitions.view_purchaseorder")
def staff_po_list(request):
    orders = (
        PurchaseOrder.objects.select_related("vendor")
        .prefetch_related("lines")
        .order_by("-created_at", "-id")
    )
    return render(request, "staff/acquisitions_po_list.html", {"orders": orders})


# Form buat pesanan pembelian baru (status draf).
@staff_permission_required("acquisitions.add_purchaseorder")
def staff_po_create(request):
    form = PurchaseOrderForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            order = create_purchase_order(
                actor=request.user,
                vendor_id=data["vendor"].pk,
                number=data["number"],
                order_date=data["order_date"],
                expected_date=data.get("expected_date"),
                notes=data.get("notes") or "",
            )
        except AcquisitionError as exc:
            form.add_error(None, _error_message(exc.code))
        else:
            messages.success(request, gettext("Pesanan %(number)s berhasil dibuat.") % {"number": order.number})
            return _redirect_po_detail(order.pk)
    return render(
        request,
        "staff/acquisitions_po_form.html",
        {"form": form, "heading": _("Buat Pesanan Pembelian"), "back_url": "/staf/akuisisi/pesanan/"},
    )


# Form ubah pesanan pembelian (hanya untuk status draf).
@staff_permission_required("acquisitions.change_purchaseorder")
def staff_po_edit(request, pk: int):
    order = get_object_or_404(PurchaseOrder, pk=pk)
    if order.status != PurchaseOrder.Status.DRAFT:
        # Pesanan non-draf tidak dapat diubah; kembalikan ke detail dengan pesan error.
        messages.error(request, _error_message("invalid_status"))
        return _redirect_po_detail(order.pk)
    form = PurchaseOrderForm(request.POST or None, instance=order)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            order = update_purchase_order(
                order.pk,
                actor=request.user,
                vendor_id=data["vendor"].pk,
                number=data["number"],
                order_date=data["order_date"],
                expected_date=data.get("expected_date"),
                notes=data.get("notes") or "",
            )
        except AcquisitionError as exc:
            form.add_error(None, _error_message(exc.code))
        else:
            messages.success(request, gettext("Pesanan %(number)s berhasil diperbarui.") % {"number": order.number})
            return _redirect_po_detail(order.pk)
    return render(
        request,
        "staff/acquisitions_po_form.html",
        {
            "form": form,
            "heading": gettext("Ubah Pesanan %(number)s") % {"number": order.number},
            "order": order,
            "back_url": f"/staf/akuisisi/pesanan/{order.pk}/",
        },
    )


# Detail pesanan pembelian beserta baris dan form tambah baris.
@staff_permission_required("acquisitions.view_purchaseorder")
def staff_po_detail(request, pk: int):
    order = get_object_or_404(
        PurchaseOrder.objects.select_related(
            "vendor", "created_by", "ordered_by", "received_by"
        ),
        pk=pk,
    )
    lines = order.lines.select_related("bib").order_by("id")
    return render(
        request,
        "staff/acquisitions_po_detail.html",
        {
            "order": order,
            "lines": lines,
            "line_form": PurchaseOrderLineForm(),
            "is_draft": order.status == PurchaseOrder.Status.DRAFT,
        },
    )


# Tambah satu baris judul ke pesanan draf.
@staff_permission_required("acquisitions.change_purchaseorder")
@require_POST
def staff_po_line_add(request, pk: int):
    order = get_object_or_404(PurchaseOrder, pk=pk)
    form = PurchaseOrderLineForm(request.POST)
    if form.is_valid():
        data = form.cleaned_data
        try:
            add_line(
                order.pk,
                actor=request.user,
                title=data["title"],
                isbn=data.get("isbn") or "",
                quantity=data["quantity"],
                unit_price_cents=data["unit_price_rupiah"] * 100,
            )
        except AcquisitionError as exc:
            messages.error(request, _error_message(exc.code))
        else:
            messages.success(request, _("Baris pesanan berhasil ditambahkan."))
    else:
        # Tampilkan error validasi form pertama dalam Bahasa Indonesia.
        first_error = next(iter(form.errors.values()))[0]
        messages.error(request, str(first_error))
    return _redirect_po_detail(order.pk)


# Hapus satu baris judul dari pesanan draf.
@staff_permission_required("acquisitions.change_purchaseorder")
@require_POST
def staff_po_line_remove(request, line_pk: int):
    line = get_object_or_404(PurchaseOrderLine, pk=line_pk)
    order_id = line.order_id
    try:
        remove_line(line.pk, actor=request.user)
    except AcquisitionError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, _("Baris pesanan berhasil dihapus."))
    return _redirect_po_detail(order_id)


# Tandai pesanan draf sebagai sudah dipesan ke vendor.
@staff_permission_required("acquisitions.change_purchaseorder")
@require_POST
def staff_po_order(request, pk: int):
    order = get_object_or_404(PurchaseOrder, pk=pk)
    try:
        mark_ordered(order.pk, request.user)
    except AcquisitionError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, gettext("Pesanan %(number)s ditandai sudah dipesan.") % {"number": order.number})
    return _redirect_po_detail(order.pk)


# Terima pesanan yang sudah dipesan: buat eksemplar & bibliografi otomatis.
@staff_permission_required("acquisitions.change_purchaseorder")
@require_POST
def staff_po_receive(request, pk: int):
    order = get_object_or_404(PurchaseOrder, pk=pk)
    try:
        received = receive_order(order.pk, request.user)
    except AcquisitionError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(
            request,
            gettext("Pesanan %(number)s diterima; eksemplar koleksi telah dibuat.") % {"number": received.number},
        )
    return _redirect_po_detail(order.pk)


# Batalkan pesanan berstatus draf atau dipesan.
@staff_permission_required("acquisitions.change_purchaseorder")
@require_POST
def staff_po_cancel(request, pk: int):
    order = get_object_or_404(PurchaseOrder, pk=pk)
    try:
        cancel_order(order.pk, request.user)
    except AcquisitionError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, gettext("Pesanan %(number)s dibatalkan.") % {"number": order.number})
    return _redirect_po_detail(order.pk)

# Layanan domain modul akuisisi: alur pesanan pembelian, penerimaan item, dan audit.
import re

from django.db import transaction
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from core.audit import log_action

from .models import PurchaseOrder, PurchaseOrderLine, Vendor


class AcquisitionError(Exception):
    # Error domain akuisisi; membawa kode (code) yang dipetakan ke pesan Indonesia di view.
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _validate_line_values(*, title: str, quantity, unit_price_cents) -> tuple[str, int, int]:
    # Validasi field baris pesanan: judul wajib, jumlah >= 1, harga satuan >= 0.
    clean_title = (title or "").strip()
    if not clean_title:
        raise AcquisitionError("title_required")
    try:
        quantity = int(quantity)
    except (TypeError, ValueError):
        raise AcquisitionError("invalid_quantity") from None
    if quantity < 1:
        raise AcquisitionError("invalid_quantity")
    try:
        unit_price_cents = int(unit_price_cents)
    except (TypeError, ValueError):
        raise AcquisitionError("invalid_price") from None
    if unit_price_cents < 0:
        raise AcquisitionError("invalid_price")
    return clean_title, quantity, unit_price_cents


def _resolve_bib_or_raise(bib_id):
    # Ambil bibliografi katalog bila bib_id diisi; lempar error domain bila tidak ada.
    if bib_id is None:
        return None
    bib = BibliographicRecord.objects.filter(pk=bib_id).first()
    if bib is None:
        raise AcquisitionError("bib_not_found")
    return bib


def _locked_order(order_id) -> PurchaseOrder:
    # Kunci baris pesanan (SELECT ... FOR UPDATE) untuk mencegah perubahan bersamaan.
    order = PurchaseOrder.objects.select_for_update().filter(pk=order_id).first()
    if order is None:
        raise AcquisitionError("order_not_found")
    return order


def _require_draft(order: PurchaseOrder) -> None:
    # Operasi ubah/tambah/hapus baris hanya boleh saat pesanan berstatus draf.
    if order.status != PurchaseOrder.Status.DRAFT:
        raise AcquisitionError("invalid_status")


def create_purchase_order(
    *,
    actor,
    vendor_id,
    number: str,
    order_date=None,
    expected_date=None,
    notes: str = "",
) -> PurchaseOrder:
    # Buat pesanan pembelian baru berstatus draf beserta jejak audit.
    clean_number = (number or "").strip()
    if not clean_number:
        raise AcquisitionError("number_required")
    with transaction.atomic():
        vendor = Vendor.objects.filter(pk=vendor_id).first()
        if vendor is None:
            raise AcquisitionError("vendor_not_found")
        if PurchaseOrder.objects.filter(number=clean_number).exists():
            raise AcquisitionError("duplicate_number")
        order = PurchaseOrder.objects.create(
            vendor=vendor,
            number=clean_number,
            status=PurchaseOrder.Status.DRAFT,
            order_date=order_date or timezone.localdate(),
            expected_date=expected_date,
            notes=notes or "",
            created_by=actor,
        )
        log_action(
            actor=actor,
            action="purchase_order.create",
            entity=order,
            metadata={"number": order.number, "vendor_id": vendor.pk},
        )
    return order


def update_purchase_order(
    order_id,
    *,
    actor,
    vendor_id,
    number: str,
    order_date=None,
    expected_date=None,
    notes: str = "",
) -> PurchaseOrder:
    # Ubah data pesanan hanya saat masih draf; tercatat audit purchase_order.update.
    clean_number = (number or "").strip()
    if not clean_number:
        raise AcquisitionError("number_required")
    with transaction.atomic():
        order = _locked_order(order_id)
        _require_draft(order)
        vendor = Vendor.objects.filter(pk=vendor_id).first()
        if vendor is None:
            raise AcquisitionError("vendor_not_found")
        if PurchaseOrder.objects.filter(number=clean_number).exclude(pk=order.pk).exists():
            raise AcquisitionError("duplicate_number")
        order.vendor = vendor
        order.number = clean_number
        order.order_date = order_date or order.order_date
        order.expected_date = expected_date
        order.notes = notes or ""
        order.save()
        log_action(
            actor=actor,
            action="purchase_order.update",
            entity=order,
            metadata={"number": order.number, "vendor_id": vendor.pk},
        )
    return order


def add_line(
    order_id,
    *,
    actor,
    title: str,
    isbn: str = "",
    quantity=1,
    unit_price_cents=0,
    bib_id=None,
) -> PurchaseOrderLine:
    # Tambah baris judul ke pesanan draf beserta audit purchase_order.line_add.
    clean_title, quantity, unit_price_cents = _validate_line_values(
        title=title, quantity=quantity, unit_price_cents=unit_price_cents
    )
    with transaction.atomic():
        order = _locked_order(order_id)
        _require_draft(order)
        bib = _resolve_bib_or_raise(bib_id)
        line = PurchaseOrderLine.objects.create(
            order=order,
            bib=bib,
            title=clean_title,
            isbn=(isbn or "").strip(),
            quantity=quantity,
            unit_price_cents=unit_price_cents,
        )
        log_action(
            actor=actor,
            action="purchase_order.line_add",
            entity=order,
            metadata={
                "line_id": line.pk,
                "title": line.title,
                "quantity": line.quantity,
                "unit_price_cents": line.unit_price_cents,
            },
        )
    return line


def update_line(
    line_id,
    *,
    actor,
    title=None,
    isbn=None,
    quantity=None,
    unit_price_cents=None,
    bib_id=None,
) -> PurchaseOrderLine:
    # Ubah baris pesanan draf; argumen None berarti nilai lama dipertahankan.
    with transaction.atomic():
        line = PurchaseOrderLine.objects.filter(pk=line_id).first()
        if line is None:
            raise AcquisitionError("line_not_found")
        order = _locked_order(line.order_id)
        _require_draft(order)
        # Ambil ulang baris setelah order dikunci agar data konsisten.
        line = PurchaseOrderLine.objects.select_for_update().get(pk=line_id)
        new_title = line.title if title is None else title
        new_isbn = line.isbn if isbn is None else isbn
        new_quantity = line.quantity if quantity is None else quantity
        new_price = line.unit_price_cents if unit_price_cents is None else unit_price_cents
        clean_title, clean_quantity, clean_price = _validate_line_values(
            title=new_title, quantity=new_quantity, unit_price_cents=new_price
        )
        if bib_id is not None:
            line.bib = _resolve_bib_or_raise(bib_id)
        line.title = clean_title
        line.isbn = (new_isbn or "").strip()
        line.quantity = clean_quantity
        line.unit_price_cents = clean_price
        line.save()
        log_action(
            actor=actor,
            action="purchase_order.line_update",
            entity=order,
            metadata={
                "line_id": line.pk,
                "title": line.title,
                "quantity": line.quantity,
                "unit_price_cents": line.unit_price_cents,
            },
        )
    return line


def remove_line(line_id, *, actor) -> PurchaseOrder:
    # Hapus baris pesanan draf beserta audit purchase_order.line_remove.
    with transaction.atomic():
        line = PurchaseOrderLine.objects.filter(pk=line_id).first()
        if line is None:
            raise AcquisitionError("line_not_found")
        order = _locked_order(line.order_id)
        _require_draft(order)
        line = PurchaseOrderLine.objects.get(pk=line_id)
        metadata = {
            "line_id": line.pk,
            "title": line.title,
            "quantity": line.quantity,
            "unit_price_cents": line.unit_price_cents,
        }
        line.delete()
        log_action(
            actor=actor,
            action="purchase_order.line_remove",
            entity=order,
            metadata=metadata,
        )
    return order


def mark_ordered(order_id, actor) -> PurchaseOrder:
    # Ubah status draf -> dipesan; mencatat petugas pemesan dan audit purchase_order.order.
    with transaction.atomic():
        order = _locked_order(order_id)
        _require_draft(order)
        order.status = PurchaseOrder.Status.ORDERED
        order.ordered_by = actor
        order.save()
        lines = list(order.lines.all())
        metadata = {
            "number": order.number,
            "line_count": len(lines),
            "total_cents": sum(line.line_total_cents for line in lines),
        }
        log_action(
            actor=actor,
            action="purchase_order.order",
            entity=order,
            metadata=metadata,
        )
    return order


def _barcode_for(order: PurchaseOrder, line: PurchaseOrderLine, index: int) -> str:
    # Bentuk barcode deterministik "PO-<nomor>-<id baris>-<urutan>" lalu pastikan unik.
    raw = f"PO-{order.number}-{line.pk}-{index}"
    base = re.sub(r"\s+", "-", raw)[:50]
    candidate = base
    counter = 0
    while Item.objects.filter(barcode=candidate).exists():
        counter += 1
        candidate = f"{base}-{counter}"
    return candidate


def _find_or_create_bib(line: PurchaseOrderLine) -> tuple[BibliographicRecord, bool]:
    # Cari bibliografi berdasarkan ISBN (bila ada) atau judul; buat baru bila belum ada.
    isbn = (line.isbn or "").strip()
    if isbn:
        bib = BibliographicRecord.objects.filter(isbn=isbn).order_by("id").first()
        if bib is not None:
            return bib, False
        bib = BibliographicRecord.objects.create(title=line.title, isbn=isbn)
        return bib, True
    title = line.title.strip()
    bib = BibliographicRecord.objects.filter(title__iexact=title).order_by("id").first()
    if bib is not None:
        return bib, False
    bib = BibliographicRecord.objects.create(title=title)
    return bib, True


def receive_order(order_id, actor, now=None) -> PurchaseOrder:
    # Terima pesanan berstatus ordered: tandai baris diterima, buat item & bibliografi.
    # Guard status mencegah penerimaan ulang membuat item/bibliografi ganda.
    with transaction.atomic():
        order = _locked_order(order_id)
        if order.status != PurchaseOrder.Status.ORDERED:
            raise AcquisitionError("invalid_status")
        lines = list(order.lines.select_related("bib").order_by("id"))
        items_created = 0
        bibs_created = 0
        for line in lines:
            if line.bib_id:
                bib = line.bib
            else:
                bib, created = _find_or_create_bib(line)
                if created:
                    bibs_created += 1
            line.bib = bib
            line.received_quantity = line.quantity
            line.save(update_fields=["bib", "received_quantity"])
            for index in range(1, line.quantity + 1):
                Item.objects.create(
                    bib=bib,
                    barcode=_barcode_for(order, line, index),
                    item_type=Item.Type.BOOK,
                    status=Item.Status.AVAILABLE,
                )
                items_created += 1
        order.status = PurchaseOrder.Status.RECEIVED
        order.received_by = actor
        order.save()
        received_at = now or timezone.now()
        log_action(
            actor=actor,
            action="purchase_order.receive",
            entity=order,
            metadata={
                "number": order.number,
                "lines": len(lines),
                "items_created": items_created,
                "bibs_created": bibs_created,
                "received_at": received_at.isoformat(),
            },
        )
    return order


def cancel_order(order_id, actor) -> PurchaseOrder:
    # Batalkan pesanan berstatus draf atau dipesan; tercatat audit purchase_order.cancel.
    with transaction.atomic():
        order = _locked_order(order_id)
        if order.status not in (
            PurchaseOrder.Status.DRAFT,
            PurchaseOrder.Status.ORDERED,
        ):
            raise AcquisitionError("invalid_status")
        previous_status = order.status
        order.status = PurchaseOrder.Status.CANCELLED
        order.save()
        log_action(
            actor=actor,
            action="purchase_order.cancel",
            entity=order,
            metadata={"number": order.number, "previous_status": previous_status},
        )
    return order

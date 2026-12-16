# Layanan job reservasi (hold): kedaluwarsa otomatis dan pembatalan oleh anggota.
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from catalog.models import Item
from core.audit import log_action

from .models import Hold
from .services import CirculationError, _validate_now


def _release_pickup_item(*, hold: Hold, today, actor=None) -> None:
    # Lepaskan eksemplar yang dititipkan (pickup_item) untuk hold yang kedaluwarsa/dibatalkan.
    # Bila item sedang di rak titipan: berikan ke reservasi PENDING berikutnya, atau
    # kembalikan item ke status tersedia bila tidak ada antrean.
    if hold.pickup_item_id is None:
        return
    item = (
        Item.objects.select_for_update()
        .filter(pk=hold.pickup_item_id)
        .first()
    )
    if item is None or item.status != Item.Status.ON_HOLD_SHELF:
        return
    # Cari reservasi PENDING berikutnya untuk judul yang sama (urutan adil: position lalu id).
    next_hold = (
        Hold.objects.select_for_update()
        .select_related("patron")
        .filter(bib_id=hold.bib_id, status=Hold.Status.PENDING)
        .order_by("position", "id")
        .first()
    )
    if next_hold is not None:
        # Antrean ada: eksemplar tetap di rak titipan untuk anggota berikutnya.
        next_hold.status = Hold.Status.READY
        next_hold.pickup_item = item
        next_hold.expires_at = today + timedelta(days=settings.HOLD_SHELF_DAYS)
        next_hold.save(
            update_fields=["status", "pickup_item", "expires_at", "updated_at"]
        )
        log_action(
            actor=actor,
            action="hold.ready",
            entity=next_hold,
            metadata={
                "hold_id": next_hold.pk,
                "bib_id": next_hold.bib_id,
                "member_no": next_hold.patron.member_no,
            },
        )
    else:
        # Tidak ada antrean: eksemplar kembali tersedia di rak umum.
        item.status = Item.Status.AVAILABLE
        item.save(update_fields=["status", "updated_at"])
        log_action(
            actor=actor,
            action="item.available",
            entity=item,
            metadata={"item_id": item.pk, "bib_id": item.bib_id, "barcode": item.barcode},
        )


def expire_ready_holds(*, now=None) -> int:
    # Tandai READY hold yang sudah lewat expires_at (sebelum hari ini lokal) sebagai EXPIRED.
    # Kembalikan jumlah hold yang kedaluwarsa.
    current = _validate_now(now)
    today = timezone.localdate(current)
    with transaction.atomic():
        # Lock semua hold READY yang sudah kedaluwarsa agar tidak diproses ganda.
        holds = list(
            Hold.objects.select_for_update()
            .select_related("patron")
            .filter(
                status=Hold.Status.READY,
                expires_at__isnull=False,
                expires_at__lt=today,
            )
            .order_by("id")
        )
        for hold in holds:
            # Lepaskan eksemplar (bila ada) sebelum status hold diubah.
            _release_pickup_item(hold=hold, today=today, actor=None)
            hold.status = Hold.Status.EXPIRED
            hold.pickup_item = None
            hold.save(update_fields=["status", "pickup_item", "updated_at"])
            log_action(
                actor=None,
                action="hold.expire",
                entity=hold,
                metadata={
                    "hold_id": hold.pk,
                    "bib_id": hold.bib_id,
                    "member_no": hold.patron.member_no,
                },
            )
        return len(holds)


def cancel_hold(*, hold_id: int, patron, actor=None, now=None) -> Hold:
    # Batalkan reservasi milik anggota (PENDING/READY saja) beserta pelepasan eksemplar.
    current = _validate_now(now)
    today = timezone.localdate(current)
    with transaction.atomic():
        # Lock hold milik patron yang bersangkutan (kepemilikan dicek di query).
        hold = (
            Hold.objects.select_for_update()
            .select_related("patron")
            .filter(pk=hold_id, patron=patron)
            .first()
        )
        if hold is None:
            raise CirculationError("hold_not_found")
        if hold.status not in (Hold.Status.PENDING, Hold.Status.READY):
            raise CirculationError("hold_not_cancellable")
        if hold.status == Hold.Status.READY:
            # Hold READY yang dibatalkan melepas eksemplar ke antrean berikutnya / rak tersedia.
            _release_pickup_item(hold=hold, today=today, actor=actor)
        hold.status = Hold.Status.CANCELLED
        hold.pickup_item = None
        hold.save(update_fields=["status", "pickup_item", "updated_at"])
        log_action(
            actor=actor,
            action="hold.cancel",
            entity=hold,
            metadata={
                "hold_id": hold.pk,
                "bib_id": hold.bib_id,
                "member_no": hold.patron.member_no,
            },
        )
        return hold

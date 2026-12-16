from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from core.audit import log_action

from .models import Item, StocktakeEntry, StocktakeSession


# Exception khusus stock opname; kode error dipetakan ke pesan di view.
class StocktakeError(Exception):
    def __init__(self, code: str):
        # Simpan kode error supaya view bisa menerjemahkannya ke pesan user.
        self.code = code
        super().__init__(code)


# Membuat sesi stock opname baru beserta daftar item yang diharapkan (expected entries).
def create_stocktake_session(*, name: str, location_code: str = "", actor) -> StocktakeSession:
    # Validasi nama: wajib diisi dan maksimal 150 karakter.
    clean_name = (name or "").strip()
    if not clean_name:
        raise StocktakeError("invalid_name")
    if len(clean_name) > 150:
        raise StocktakeError("name_too_long")
    # Validasi kode lokasi: opsional, maksimal 64 karakter.
    clean_location = (location_code or "").strip()
    if len(clean_location) > 64:
        raise StocktakeError("location_too_long")
    # Bungkus pembuatan sesi + entry dalam satu transaksi database.
    with transaction.atomic():
        # Mulai dari semua item, urut berdasar id agar stabil.
        items = Item.objects.all().order_by("id")
        if clean_location:
            # Jika lokasi diisi, pastikan ada item pada lokasi tsb, lalu batasi scope.
            if not items.filter(location_code=clean_location).exists():
                raise StocktakeError("location_not_found")
            items = items.filter(location_code=clean_location)
        # Buat record sesi dengan status default OPEN dan pembuat = actor.
        session = StocktakeSession.objects.create(
            name=clean_name, location_code=clean_location, created_by=actor
        )
        # Kumpulkan entry dalam batch untuk bulk_create (hemat query).
        batch: list[StocktakeEntry] = []
        total = 0
        # Iterasi item dalam chunk agar hemat memori.
        for item in items.iterator(chunk_size=1000):
            batch.append(
                StocktakeEntry(
                    session=session,
                    item=item,
                    barcode=item.barcode,
                    is_expected=True,
                )
            )
            # Simpan setiap batch berisi 1000 entry lalu reset buffer.
            if len(batch) >= 1000:
                StocktakeEntry.objects.bulk_create(batch, batch_size=1000)
                total += len(batch)
                batch = []
        # Simpan sisa batch yang belum tersimpan.
        if batch:
            StocktakeEntry.objects.bulk_create(batch, batch_size=1000)
            total += len(batch)
        # Catat aksi audit pembuatan sesi beserta jumlah item expected.
        log_action(
            actor=actor,
            action="stocktake.create",
            entity=session,
            metadata={"location_code": clean_location, "expected": total},
        )
    return session


# Mencatat pemindaian barcode dalam sebuah sesi stock opname.
def scan_item(*, session_id: int, barcode: str, actor, now=None) -> StocktakeEntry:
    # Jika waktu disuntikkan, pastikan sudah timezone-aware.
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    # Validasi barcode: wajib diisi dan maksimal 64 karakter.
    clean_barcode = (barcode or "").strip()
    if not clean_barcode:
        raise StocktakeError("barcode_required")
    if len(clean_barcode) > 64:
        raise StocktakeError("barcode_too_long")
    # Waktu scan memakai parameter now bila ada, selain itu waktu sekarang.
    current = now or timezone.now()
    with transaction.atomic():
        # Kunci baris sesi (SELECT ... FOR UPDATE) agar scan tidak balapan dengan penutupan sesi.
        session = (
            StocktakeSession.objects.select_for_update().filter(pk=session_id).first()
        )
        if session is None:
            raise StocktakeError("session_not_found")
        # Hanya sesi berstatus OPEN yang boleh menerima scan.
        if session.status != StocktakeSession.Status.OPEN:
            raise StocktakeError("session_closed")
        # Kunci dan cari entry untuk barcode ini di sesi terkait.
        entry = (
            StocktakeEntry.objects.select_for_update()
            .filter(session=session, barcode=clean_barcode)
            .first()
        )
        if entry is not None:
            # Barcode yang sudah pernah dipindai tidak boleh dipindai ulang.
            if entry.scanned_at is not None:
                raise StocktakeError("already_scanned")
        else:
            # Barcode tak dikenal (tidak ada di daftar expected): catat sebagai temuan tak terduga.
            item = Item.objects.filter(barcode=clean_barcode).first()
            entry = StocktakeEntry.objects.create(
                session=session,
                item=item,
                barcode=clean_barcode,
                is_expected=False,
            )
        # Tandai entry sebagai terpindai pada waktu current oleh actor.
        entry.scanned_at = current
        entry.scanned_by = actor
        entry.save(update_fields=["scanned_at", "scanned_by"])
        # Catat audit pemindaian.
        log_action(
            actor=actor,
            action="stocktake.scan",
            entity=entry,
            metadata={
                "session_id": session.pk,
                "barcode": clean_barcode,
                "is_expected": entry.is_expected,
                "item_id": entry.item_id,
            },
        )
    return entry


# Menghitung ringkasan sesi: expected, terpindai, missing, tak terduga, total scan.
def stocktake_summary(session: StocktakeSession) -> dict[str, int]:
    # Agregasi jumlah entry dalam satu query.
    counts = session.entries.aggregate(
        expected=Count("id", filter=Q(is_expected=True)),
        scanned_expected=Count(
            "id", filter=Q(is_expected=True, scanned_at__isnull=False)
        ),
        unexpected=Count("id", filter=Q(is_expected=False)),
        scanned_total=Count("id", filter=Q(scanned_at__isnull=False)),
    )
    return {
        "expected": counts["expected"],
        "scanned_expected": counts["scanned_expected"],
        # Item hilang = expected yang belum terpindai.
        "missing": counts["expected"] - counts["scanned_expected"],
        "unexpected": counts["unexpected"],
        "scanned_total": counts["scanned_total"],
    }


# Menutup / menyelesaikan sesi stock opname.
def complete_stocktake(*, session_id: int, actor, now=None) -> StocktakeSession:
    # Pastikan waktu yang disuntikkan timezone-aware.
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    current = now or timezone.now()
    with transaction.atomic():
        # Kunci baris sesi agar konsisten dengan proses scan.
        session = (
            StocktakeSession.objects.select_for_update().filter(pk=session_id).first()
        )
        if session is None:
            raise StocktakeError("session_not_found")
        # Sesi yang sudah selesai tidak bisa diselesaikan lagi.
        if session.status != StocktakeSession.Status.OPEN:
            raise StocktakeError("session_closed")
        # Hitung ringkasan akhir untuk metadata audit.
        summary = stocktake_summary(session)
        # Ubah status menjadi COMPLETED beserta petugas dan waktunya.
        session.status = StocktakeSession.Status.COMPLETED
        session.completed_by = actor
        session.completed_at = current
        session.save(update_fields=["status", "completed_by", "completed_at", "updated_at"])
        # Catat audit penyelesaian sesi beserta jumlah missing & unexpected.
        log_action(
            actor=actor,
            action="stocktake.complete",
            entity=session,
            metadata={
                "missing": summary["missing"],
                "unexpected": summary["unexpected"],
                "expected": summary["expected"],
                "scanned_total": summary["scanned_total"],
                "location_code": session.location_code,
            },
        )
    return session

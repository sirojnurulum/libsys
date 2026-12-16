from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.conf import settings
from django.db import IntegrityError, models, transaction
from django.db.models import Sum
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from core.audit import log_action
from patrons.models import Patron, PatronRestriction

from .models import Fine, Hold, Holiday, Loan, LoanPolicy, Payment
from .rules import calculate_due_date, compute_late_fine


class CirculationError(Exception):
    # Error domain sirkulasi; membawa kode (code) yang dipetakan ke pesan di lapisan view
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass
class CheckinResult:
    # Hasil proses pengembalian: pinjaman yang ditutup + denda (bila ada)
    loan: Loan
    fine: Fine | None


def _require_idempotency_key(key: str) -> None:
    # Kunci idempotensi wajib berisi teks tidak kosong (mencegah dobel transaksi tanpa kunci)
    if not isinstance(key, str) or not key.strip():
        raise CirculationError("idempotency_key_required")


def _find_checkout_replay(*, key: str, item_id: int, member_no: str) -> Loan | None:
    # Cari pinjaman lama dengan kunci idempotensi yang sama (replay/retry transaksi pinjam)
    existing = (
        Loan.objects.select_related("patron")
        .filter(checkout_idempotency_key=key)
        .first()
    )
    if existing is None:
        return None
    # Kunci yang sama tapi dipakai untuk eksemplar berbeda -> konflik
    if existing.item_id != item_id:
        raise CirculationError("idempotency_conflict")
    # Kunci yang sama tapi anggota berbeda -> konflik
    if existing.patron is not None and existing.patron.member_no != member_no:
        raise CirculationError("idempotency_conflict")
    # Sama semua -> kembalikan hasil lama (idempoten, tidak membuat pinjaman baru)
    return existing


def _find_checkin_replay(*, key: str, item_id: int) -> CheckinResult | None:
    # Cari pengembalian lama dengan kunci idempotensi yang sama (replay/retry transaksi kembali)
    existing = Loan.objects.filter(return_idempotency_key=key).first()
    if existing is None:
        return None
    # Kunci sama tapi untuk eksemplar lain -> konflik
    if existing.item_id != item_id:
        raise CirculationError("idempotency_conflict")
    # Kembalikan hasil lama beserta denda terkait (jika ada)
    return CheckinResult(loan=existing, fine=existing.fines.first())


def checkout_item(
    *,
    item_id: int,
    member_no: str,
    actor,
    idempotency_key: str,
    now: datetime | None = None,
) -> Loan:
    # Alur utama PEMINJAMAN: validasi anggota & kebijakan, cek ketersediaan, buat Loan, ubah status item.
    _require_idempotency_key(idempotency_key)
    # Cek replay lebih dulu (sebelum lock) agar retry cepat langsung mengembalikan hasil lama
    existing = _find_checkout_replay(
        key=idempotency_key, item_id=item_id, member_no=member_no
    )
    if existing is not None:
        return existing
    # 'now' harus timezone-aware agar perbandingan tanggal konsisten
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    now = now or timezone.now()
    today = timezone.localdate(now)  # tanggal lokal untuk perbandingan jatuh tempo/kedaluwarsa
    try:
        with transaction.atomic():
            # Lock baris item (SELECT ... FOR UPDATE) agar dua transaksi tidak meminjam item sama bersamaan
            item = (
                Item.objects.select_for_update().select_related("bib").filter(pk=item_id).first()
            )
            if item is None:
                raise CirculationError("item_not_found")
            # Cek replay lagi SETELAH lock (menangani transaksi paralel dengan kunci sama)
            existing = _find_checkout_replay(
                key=idempotency_key, item_id=item_id, member_no=member_no
            )
            if existing is not None:
                return existing
            # Lock baris anggota dengan member_no tersebut
            patron = (
                Patron.objects.select_for_update().filter(member_no=member_no).first()
            )
            if patron is None:
                raise CirculationError("patron_not_found")
            # Anggota harus aktif
            if not patron.is_active:
                raise CirculationError("patron_inactive")
            # Keanggotaan belum kedaluwarsa (masa berlaku >= hari ini)
            if patron.membership_expires_at < today:
                raise CirculationError("patron_expired")
            # Tidak sedang terkena restriksi aktif pada tanggal hari ini
            if patron.has_active_restriction(today):
                raise CirculationError("patron_restricted")
            # Ambil kebijakan pinjam sesuai kategori anggota + jenis koleksi
            policy = LoanPolicy.objects.filter(
                patron_category=patron.category, item_type=item.item_type
            ).first()
            if policy is None:
                raise CirculationError("policy_missing")
            # Total tunggakan denda belum lunas milik anggota (0 bila tidak ada)
            unpaid = (
                Fine.objects.filter(patron=patron, paid_at__isnull=True).aggregate(
                    total=Sum("amount_cents")
                )["total"]
                or 0
            )
            # Blokir pinjam bila tunggakan >= ambang (bila ambang diaktifkan > 0)
            if policy.block_fine_threshold_cents > 0 and unpaid >= policy.block_fine_threshold_cents:
                raise CirculationError("fines_blocked")
            open_loans = Loan.objects.filter(patron=patron, returned_at__isnull=True)
            # Hitung pinjaman aktif yang sudah lewat jatuh tempo
            overdue_count = open_loans.filter(due_at__lt=today).count()
            # Blokir bila jumlah pinjaman terlambat MELEBIHI batas (bila batas diaktifkan > 0)
            if policy.block_overdue_count > 0 and overdue_count > policy.block_overdue_count:
                raise CirculationError("overdue_blocked")
            # Batas maksimal jumlah pinjaman aktif
            if open_loans.count() >= policy.max_items:
                raise CirculationError("max_items")
            # Cek apakah eksemplar ini sedang ditahan untuk reservasi berstatus READY
            ready_hold = (
                Hold.objects.select_for_update()
                .filter(pickup_item=item, status=Hold.Status.READY)
                .first()
            )
            # Jika eksemplar tersedia tapi sedang ditahan untuk anggota LAIN -> tolak
            if (
                ready_hold is not None
                and ready_hold.patron_id != patron.pk
                and item.status in (Item.Status.AVAILABLE, Item.Status.ON_HOLD_SHELF)
            ):
                raise CirculationError("item_on_hold")
            # Jika item berstatus ON_HOLD_SHELF, hanya boleh dipinjam oleh pemilik hold yang sesuai
            if item.status == Item.Status.ON_HOLD_SHELF:
                if ready_hold is None or ready_hold.patron_id != patron.pk:
                    raise CirculationError("item_unavailable")
            # Status selain AVAILABLE (mis. sedang dipinjam/rusak) -> tidak tersedia
            elif item.status != Item.Status.AVAILABLE:
                raise CirculationError("item_unavailable")
            # Ambil seluruh tanggal libur untuk perhitungan due date
            holidays = set(Holiday.objects.values_list("date", flat=True))
            # Lama pinjam mengikuti kebijakan, tetapi dibatasi course reserve aktif bila ada
            # (impor lokal untuk menghindari circular import antara circulation & reserves).
            from reserves.services import active_reserve_for_item

            loan_days = policy.loan_days
            reserve = active_reserve_for_item(item, now=now)
            if reserve is not None:
                loan_days = min(loan_days, reserve.loan_days)
            # Buat record pinjaman dengan jatuh tempo dihitung dari hari ini + lama pinjam (lewati libur)
            loan = Loan.objects.create(
                item=item,
                patron=patron,
                checked_out_at=now,
                due_at=calculate_due_date(today, loan_days, holidays),
                checkout_idempotency_key=idempotency_key,
            )
            # Efek samping: status eksemplar menjadi sedang dipinjam
            item.status = Item.Status.ON_LOAN
            item.save(update_fields=["status", "updated_at"])
            if ready_hold is not None:
                # Efek samping: reservasi READY ditandai terpenuhi & ditautkan ke pinjaman baru
                ready_hold.status = Hold.Status.FULFILLED
                ready_hold.fulfilled_loan = loan
                ready_hold.save(update_fields=["status", "fulfilled_loan", "updated_at"])
                # Audit log reservasi yang terpenuhi oleh transaksi pinjam ini
                log_action(
                    actor=actor,
                    action="hold.fulfill",
                    entity=ready_hold,
                    metadata={
                        "hold_id": ready_hold.pk,
                        "bib_id": ready_hold.bib_id,
                        "member_no": patron.member_no,
                        "loan_id": loan.pk,
                    },
                )
            # Audit log aksi pinjam
            log_action(actor=actor, action="loan.checkout", entity=loan)
            return loan
    except IntegrityError:
        # Pelanggaran constraint (mis. race condition unique key) -> cek apakah sebenarnya replay
        existing = _find_checkout_replay(
            key=idempotency_key, item_id=item_id, member_no=member_no
        )
        if existing is not None:
            return existing
        raise


def _validate_now(now: datetime | None) -> datetime:
    # Validasi bahwa 'now' (jika diberikan) timezone-aware; jika None pakai waktu sekarang
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    return now or timezone.now()


def place_hold(*, bib_id: int, patron, actor=None, now: datetime | None = None) -> Hold:
    # Alur MEMBUAT RESERVASI (hold) atas sebuah judul untuk seorang anggota.
    current = _validate_now(now)
    today = timezone.localdate(current)
    with transaction.atomic():
        # Lock baris anggota agar pemeriksaan & penomoran antrean konsisten
        locked_patron = (
            Patron.objects.select_for_update().filter(pk=patron.pk).first()
        )
        if locked_patron is None:
            raise CirculationError("patron_not_found")
        # Syarat anggota: aktif, belum kedaluwarsa, tidak direstriksi
        if not locked_patron.is_active:
            raise CirculationError("patron_inactive")
        if locked_patron.membership_expires_at < today:
            raise CirculationError("patron_expired")
        if locked_patron.has_active_restriction(today):
            raise CirculationError("patron_restricted")
        # Judul harus ada
        if not BibliographicRecord.objects.filter(pk=bib_id).exists():
            raise CirculationError("bib_not_found")
        # Tidak boleh ada reservasi aktif (PENDING/READY) yang sama untuk judul & anggota ini
        if Hold.objects.filter(
            bib_id=bib_id,
            patron=locked_patron,
            status__in=(Hold.Status.PENDING, Hold.Status.READY),
        ).exists():
            raise CirculationError("duplicate_hold")
        # Ambil nomor urut antrean tertinggi saat ini pada judul tersebut (default 0 bila kosong)
        last_position = (
            Hold.objects.filter(
                bib_id=bib_id,
                status__in=(Hold.Status.PENDING, Hold.Status.READY),
            ).aggregate(max_position=models.Max("position"))["max_position"]
            or 0
        )
        # Buat reservasi baru di posisi paling belakang dengan status PENDING
        hold = Hold.objects.create(
            bib_id=bib_id,
            patron=locked_patron,
            status=Hold.Status.PENDING,
            position=last_position + 1,
        )
        # Audit log pembuatan reservasi beserta posisi antreannya
        log_action(
            actor=actor,
            action="hold.place",
            entity=hold,
            metadata={
                "hold_id": hold.pk,
                "bib_id": hold.bib_id,
                "member_no": locked_patron.member_no,
                "position": hold.position,
            },
        )
        return hold


def renew_loan(*, loan_id: int, actor, now: datetime | None = None) -> Loan:
    # Alur PERPANJANGAN pinjaman: validasi kelayakan, hitung ulang due date, tambah renewal_count.
    current = _validate_now(now)
    today = timezone.localdate(current)
    with transaction.atomic():
        # Lock pinjaman agar tidak terjadi perpanjangan ganda bersamaan
        loan = Loan.objects.select_for_update().filter(pk=loan_id).first()
        if loan is None:
            raise CirculationError("loan_not_found")
        # Lock item terkait (untuk membaca item_type & memeriksa hold)
        item = Item.objects.select_for_update().get(pk=loan.item_id)
        # Pinjaman yang sudah dikembalikan tidak bisa diperpanjang
        if loan.returned_at is not None:
            raise CirculationError("loan_returned")
        if loan.patron_id is None:
            raise CirculationError("patron_missing")
        # Lock & ambil data anggota peminjam
        patron = Patron.objects.select_for_update().filter(pk=loan.patron_id).first()
        if patron is None:
            raise CirculationError("patron_missing")
        # Pinjaman yang sudah lewat jatuh tempo tidak boleh diperpanjang
        if today > loan.due_at:
            raise CirculationError("loan_overdue")
        # Ambil kebijakan pinjam untuk kategori anggota + jenis koleksi
        policy = LoanPolicy.objects.filter(
            patron_category=patron.category, item_type=item.item_type
        ).first()
        if policy is None:
            raise CirculationError("policy_missing")
        # Cek batas maksimal jumlah perpanjangan
        if loan.renewal_count >= policy.max_renewals:
            raise CirculationError("renewal_limit")
        # Syarat anggota: aktif, belum kedaluwarsa, tidak direstriksi
        if not patron.is_active:
            raise CirculationError("patron_inactive")
        if patron.membership_expires_at < today:
            raise CirculationError("patron_expired")
        if patron.has_active_restriction(today):
            raise CirculationError("patron_restricted")
        # Jika kebijakan melarang perpanjangan saat ada reservasi anggota lain (PENDING/READY) -> tolak
        if policy.block_renew_on_hold and Hold.objects.filter(
            bib_id=item.bib_id,
            status__in=(Hold.Status.PENDING, Hold.Status.READY),
        ).exclude(patron_id=patron.pk).exists():
            raise CirculationError("renew_blocked_hold")
        # Ambil tanggal libur untuk perhitungan due date baru
        holidays = set(Holiday.objects.values_list("date", flat=True))
        # Lama perpanjangan mengikuti kebijakan, tetapi dibatasi course reserve aktif bila ada
        # (impor lokal untuk menghindari circular import antara circulation & reserves).
        from reserves.services import active_reserve_for_item

        renewal_days = policy.renewal_days
        reserve = active_reserve_for_item(item, now=current)
        if reserve is not None:
            renewal_days = min(renewal_days, reserve.loan_days)
        # Due date baru dihitung dari hari ini + lama perpanjangan (lewati hari libur)
        loan.due_at = calculate_due_date(today, renewal_days, holidays)
        # Tambah penghitung perpanjangan
        loan.renewal_count += 1
        loan.save(update_fields=["due_at", "renewal_count", "updated_at"])
        # Audit log aksi perpanjangan
        log_action(actor=actor, action="loan.renew", entity=loan)
        return loan


def checkin_item(
    *,
    item_id: int,
    actor,
    idempotency_key: str,
    condition: str = "good",
    now: datetime | None = None,
) -> CheckinResult:
    # Alur utama PENGEMBALIAN: validasi kunci idempotensi, cek replay, lalu proses dalam transaksi terkunci.
    _require_idempotency_key(idempotency_key)
    # Kondisi pengembalian yang diterima: baik (default), rusak, atau hilang
    if condition not in ("good", "damaged", "lost"):
        raise CirculationError("invalid_condition")
    # Cek replay sebelum lock (retry langsung mengembalikan hasil lama)
    existing = _find_checkin_replay(key=idempotency_key, item_id=item_id)
    if existing is not None:
        return existing
    current = _validate_now(now)
    today = timezone.localdate(current)
    try:
        with transaction.atomic():
            return _checkin_locked(
                item_id=item_id, actor=actor, idempotency_key=idempotency_key,
                condition=condition, current=current, today=today,
            )
    except IntegrityError:
        # Pelanggaran constraint (mis. race unique key) -> cek apakah sebenarnya replay
        existing = _find_checkin_replay(key=idempotency_key, item_id=item_id)
        if existing is not None:
            return existing
        raise


def _checkin_locked(*, item_id: int, actor, idempotency_key: str, condition: str, current, today):
    # Inti proses pengembalian yang dijalankan di dalam transaction.atomic (semua lock diambil di sini).
    # Lock baris item agar pengembalian item yang sama tidak diproses ganda
    item = Item.objects.select_for_update().filter(pk=item_id).first()
    if item is None:
        raise CirculationError("item_not_found")
    # Cek replay SETELAH lock
    existing = _find_checkin_replay(key=idempotency_key, item_id=item_id)
    if existing is not None:
        return existing
    # Lock & cari pinjaman terbuka untuk item ini
    loan = (
        Loan.objects.select_for_update()
        .filter(item=item, returned_at__isnull=True)
        .first()
    )
    if loan is None:
        raise CirculationError("no_open_loan")
    patron = None
    if loan.patron_id is not None:
        # Lock & ambil anggota (bisa None bila pinjaman sudah dianonimkan)
        patron = Patron.objects.select_for_update().filter(pk=loan.patron_id).first()
    fine_amount = 0
    # Alasan denda: default keterlambatan untuk kondisi baik; diganti lost/damaged sesuai kondisi
    fine_reason = Fine.Reason.LATE
    if patron is not None:
        # Ambil kebijakan pinjam untuk menghitung denda keterlambatan / biaya pengganti default
        policy = LoanPolicy.objects.filter(
            patron_category=patron.category, item_type=item.item_type
        ).first()
        if policy is None:
            raise CirculationError("policy_missing")
        if condition == "good":
            # Hitung denda berdasarkan due date, tanggal kembali hari ini, dan kebijakan
            fine_amount = compute_late_fine(loan.due_at, today, policy)
        elif condition == "lost":
            # Koleksi hilang: denda pengganti memakai harga item, fallback ke default kebijakan
            fine_reason = Fine.Reason.LOST
            if item.replacement_price_cents is not None:
                fine_amount = item.replacement_price_cents
            else:
                fine_amount = policy.replacement_price_cents
        else:
            # Koleksi rusak: denda pengganti memakai harga item, fallback ke default kebijakan
            fine_reason = Fine.Reason.DAMAGED
            if item.replacement_price_cents is not None:
                fine_amount = item.replacement_price_cents
            else:
                fine_amount = policy.replacement_price_cents
    # Tandai waktu kembali & simpan kunci idempotensi pada pinjaman
    loan.returned_at = current
    loan.return_idempotency_key = idempotency_key
    # Aturan PRIVASI/ANONIMISASI: hapus tautan anggota pada pinjaman bila
    # anggota TIDAK ikut simpan riwayat pribadi (opt-in false) DAN tidak ada denda.
    # Jika ada denda, tautan anggota dipertahankan agar denda tetap dapat ditagihkan.
    anonymize = (
        patron is not None
        and not patron.history_retention_opt_in
        and fine_amount == 0
    )
    if anonymize:
        loan.patron = None
    update_fields = ["returned_at", "return_idempotency_key", "updated_at"]
    if anonymize:
        update_fields.append("patron")
    loan.save(update_fields=update_fields)
    fine = None
    # Efek samping: buat record denda (keterlambatan atau pengganti) bila nominal > 0 dan anggota diketahui
    if fine_amount > 0 and patron is not None:
        fine = Fine.objects.create(
            patron=patron,
            loan=loan,
            reason=fine_reason,
            amount_cents=fine_amount,
            assessed_at=current,
        )
        # Audit log pembuatan denda beserta alasan, nominal, pinjaman, dan nomor anggota
        log_action(
            actor=actor,
            action="fine.create",
            entity=fine,
            metadata={
                "reason": fine.reason,
                "amount_cents": fine_amount,
                "loan_id": loan.pk,
                "member_no": patron.member_no,
            },
        )
    if condition == "good":
        # Kondisi baik: cari reservasi PENDING berikutnya (urutan antrean position lalu id) untuk judul item ini
        next_hold = (
            Hold.objects.select_for_update()
            .select_related("patron")
            .filter(bib_id=item.bib_id, status=Hold.Status.PENDING)
            .order_by("position", "id")
            .first()
        )
        if next_hold is not None:
            # Efek samping: reservasi terdepan menjadi READY, dititipkan pada item ini,
            # dan kedaluwarsa HOLD_SHELF_DAYS hari sejak hari ini
            next_hold.status = Hold.Status.READY
            next_hold.pickup_item = item
            next_hold.expires_at = today + timedelta(days=settings.HOLD_SHELF_DAYS)
            next_hold.save(
                update_fields=["status", "pickup_item", "expires_at", "updated_at"]
            )
            # Audit log reservasi yang menjadi siap diambil di rak titipan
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
            item.status = Item.Status.ON_HOLD_SHELF  # item dipindah ke rak hold
        else:
            item.status = Item.Status.AVAILABLE  # tidak ada antrean -> item kembali tersedia
    elif condition == "lost":
        # Koleksi hilang: status item menjadi hilang permanen; reservasi berikutnya tidak ditempatkan
        item.status = Item.Status.LOST
    else:
        # Koleksi rusak: status item menjadi rusak; reservasi berikutnya tidak ditempatkan
        item.status = Item.Status.DAMAGED
    item.save(update_fields=["status", "updated_at"])
    # Audit log aksi pengembalian beserta nominal denda
    log_action(
        actor=actor,
        action="loan.checkin",
        entity=loan,
        metadata={"fine_cents": fine_amount},
    )
    return CheckinResult(loan=loan, fine=fine)

def add_restriction(
    *,
    patron_id: int,
    reason: str,
    actor,
    expires_at: date | None = None,
) -> PatronRestriction:
    # Alur MENAMBAH RESTRIKSI (blokir sementara) pada anggota.
    # Trim alasan dan wajib tidak kosong
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise CirculationError("restriction_reason_required")
    with transaction.atomic():
        # Lock baris anggota sebelum menambah restriksi
        patron = Patron.objects.select_for_update().filter(pk=patron_id).first()
        if patron is None:
            raise CirculationError("patron_not_found")
        # Buat record restriksi; expires_at None berarti berlaku tanpa batas waktu
        restriction = PatronRestriction.objects.create(
            patron=patron,
            reason=cleaned_reason,
            created_by=actor,
            expires_at=expires_at,
        )
        # Audit log aksi tambah restriksi (menyimpan alasan & tanggal kedaluwarsa)
        log_action(
            actor=actor,
            action="restriction.add",
            entity=restriction,
            metadata={
                "reason": cleaned_reason,
                "expires_at": expires_at.isoformat() if expires_at else None,
            },
        )
        return restriction


def revoke_restriction(
    *, restriction_id: int, actor, now: datetime | None = None
) -> PatronRestriction:
    # Alur MENCABUT RESTRIKSI: tandai revoked_at & revoked_by (idempoten).
    current = _validate_now(now)
    with transaction.atomic():
        # Lock record restriksi agar pencabutan tidak balapan
        restriction = (
            PatronRestriction.objects.select_for_update().filter(pk=restriction_id).first()
        )
        if restriction is None:
            raise CirculationError("restriction_not_found")
        # Sudah pernah dicabut -> kembalikan apa adanya (tanpa mencatat ulang audit)
        if restriction.revoked_at is not None:
            return restriction
        restriction.revoked_at = current
        restriction.revoked_by = actor
        restriction.save(update_fields=["revoked_at", "revoked_by"])
        # Audit log aksi pencabutan restriksi
        log_action(actor=actor, action="restriction.revoke", entity=restriction)
        return restriction


def settle_fine(*, fine_id: int, actor, now: datetime | None = None) -> Payment:
    # Alur PELUNASAN DENDA: buat Payment, tandai lunas, dan anonimkan pinjaman bila syarat terpenuhi.
    current = _validate_now(now)
    with transaction.atomic():
        # Lock record denda agar tidak terjadi pelunasan ganda
        fine = Fine.objects.select_for_update().filter(pk=fine_id).first()
        if fine is None:
            raise CirculationError("fine_not_found")
        # Denda yang sudah lunas tidak bisa dilunasi lagi
        if fine.paid_at is not None:
            raise CirculationError("fine_already_paid")
        # Nominal denda harus positif
        if fine.amount_cents <= 0:
            raise CirculationError("invalid_fine_amount")
        # Buat catatan pembayaran sebesar penuh nominal denda
        payment = Payment.objects.create(
            fine=fine, amount_cents=fine.amount_cents, received_by=actor
        )
        # Tandai denda sudah lunas pada waktu 'current'
        fine.paid_at = current
        fine.save(update_fields=["paid_at", "updated_at"])
        if fine.loan_id is not None:
            # Lock pinjaman terkait denda untuk pemeriksaan anonimisasi
            loan = Loan.objects.select_for_update().filter(pk=fine.loan_id).first()
            if loan is not None and loan.returned_at is not None:
                patron = Patron.objects.filter(pk=fine.patron_id).first()
                # Cek apakah masih ada denda lain yang belum lunas pada pinjaman yang sama
                has_other_unpaid = (
                    Fine.objects.filter(loan_id=loan.pk, paid_at__isnull=True)
                    .exclude(pk=fine.pk)
                    .exists()
                )
                # PRIVASI/ANONIMISASI lanjutan: setelah semua denda pinjaman lunas,
                # jika anggota tidak opt-in simpan riwayat -> putus tautan patron pada pinjaman
                if (
                    patron is not None
                    and not patron.history_retention_opt_in
                    and not has_other_unpaid
                ):
                    loan.patron = None
                    loan.save(update_fields=["patron", "updated_at"])
        # Audit log aksi pelunasan denda beserta nominalnya
        log_action(
            actor=actor,
            action="fine.settle",
            entity=fine,
            metadata={"amount_cents": fine.amount_cents},
        )
        return payment


def assess_manual_fine(
    *,
    patron_id: int,
    amount_cents: int,
    actor,
    reason: str = Fine.Reason.MANUAL,
    now: datetime | None = None,
) -> Fine:
    # Alur DENDA MANUAL: validasi nominal & anggota, buat Fine, lalu catat audit fine.create.
    # Nominal wajib bilangan bulat positif (satuan sen); selain itu ditolak.
    if isinstance(amount_cents, bool) or not isinstance(amount_cents, int) or amount_cents <= 0:
        raise CirculationError("invalid_fine_amount")
    current = _validate_now(now)
    with transaction.atomic():
        # Lock baris anggota agar pencatatan denda konsisten dengan transaksi lain
        patron = Patron.objects.select_for_update().filter(pk=patron_id).first()
        if patron is None:
            raise CirculationError("patron_not_found")
        # Buat record denda tanpa pinjaman terkait, waktu penetapan sekarang, belum lunas
        fine = Fine.objects.create(
            patron=patron,
            loan=None,
            reason=reason,
            amount_cents=amount_cents,
            assessed_at=current,
        )
        # Audit log pembuatan denda manual beserta alasan, nominal, dan nomor anggota
        log_action(
            actor=actor,
            action="fine.create",
            entity=fine,
            metadata={
                "reason": fine.reason,
                "amount_cents": amount_cents,
                "loan_id": None,
                "member_no": patron.member_no,
            },
        )
        return fine

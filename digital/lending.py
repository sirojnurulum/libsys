from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from core.audit import log_action

from .models import EbookAsset, EbookLicense, EbookLoan


# Error domain peminjaman e-book dengan kode yang dipetakan ke pesan UI.
class LendingError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


# Validasi waktu harus timezone-aware atau fallback ke waktu sekarang.
def _validate_now(now):
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    return now or timezone.now()


# Cek apakah anggota punya pinjaman e-book yang masih aktif (belum kembali & belum jatuh tempo).
def has_active_loan(ebook, patron, now=None) -> bool:
    current = _validate_now(now)
    return EbookLoan.objects.filter(
        ebook=ebook,
        patron=patron,
        returned_at__isnull=True,
        due_at__gt=current,
    ).exists()


# Pinjam e-book: kunci aset & anggota, validasi lisensi/kuota, lalu buat EbookLoan.
def borrow_ebook(*, ebook_id: int, patron, actor=None, now=None) -> EbookLoan:
    current = _validate_now(now)
    today = timezone.localdate(current)
    from patrons.models import Patron

    with transaction.atomic():
        # Kunci baris e-book terbit agar kuota paralel tidak balapan antar transaksi.
        ebook = (
            EbookAsset.objects.select_for_update()
            .filter(pk=ebook_id, is_published=True)
            .first()
        )
        if ebook is None:
            raise LendingError("ebook_not_found")
        # Kunci & validasi profil anggota terbaru.
        locked_patron = Patron.objects.select_for_update().filter(pk=patron.pk).first()
        if locked_patron is None:
            raise LendingError("patron_not_found")
        if not locked_patron.is_active:
            raise LendingError("patron_inactive")
        if locked_patron.membership_expires_at < today:
            raise LendingError("patron_expired")
        if locked_patron.has_active_restriction(today):
            raise LendingError("patron_restricted")
        # Lisensi aktif harus ada sebelum e-book bisa dipinjam.
        license_obj = (
            EbookLicense.objects.select_for_update()
            .filter(ebook=ebook, is_active=True)
            .first()
        )
        if license_obj is None:
            raise LendingError("license_unavailable")
        # Tutup pinjaman kedaluwarsa (returned_at = due_at) agar slot tersedia kembali.
        EbookLoan.objects.filter(
            ebook=ebook, returned_at__isnull=True, due_at__lte=current
        ).update(returned_at=F("due_at"))
        # Tolak bila anggota masih punya pinjaman terbuka untuk e-book yang sama.
        if EbookLoan.objects.filter(
            ebook=ebook, patron=locked_patron, returned_at__isnull=True
        ).exists():
            raise LendingError("already_borrowed")
        # Bandingkan jumlah pinjaman terbuka dengan kuota salinan paralel.
        open_count = EbookLoan.objects.filter(ebook=ebook, returned_at__isnull=True).count()
        if open_count >= license_obj.concurrent_loans:
            raise LendingError("no_copies_available")
        loan = EbookLoan.objects.create(
            ebook=ebook,
            patron=locked_patron,
            borrowed_at=current,
            due_at=current + timedelta(days=license_obj.loan_days),
        )
        log_action(
            actor=actor,
            action="ebook.borrow",
            entity=loan,
            metadata={"ebook_id": ebook.pk, "member_no": locked_patron.member_no},
        )
    return loan


# Kembalikan e-book milik anggota; hanya pemilik yang boleh mengembalikan.
def return_ebook(*, loan_id: int, patron, now=None) -> EbookLoan:
    current = _validate_now(now)
    with transaction.atomic():
        loan = (
            EbookLoan.objects.select_for_update()
            .filter(pk=loan_id, patron=patron, returned_at__isnull=True)
            .first()
        )
        if loan is None:
            raise LendingError("loan_not_found")
        loan.returned_at = current
        # Privasi: anggota tanpa opt-in riwayat dianonimkan setelah pengembalian.
        if not patron.history_retention_opt_in:
            loan.patron = None
        loan.save(update_fields=["returned_at", "patron", "updated_at"])
        log_action(
            actor=patron.user if getattr(patron, "user_id", None) else None,
            action="ebook.return",
            entity=loan,
            metadata={"ebook_id": loan.ebook_id, "member_no": patron.member_no},
        )
    return loan

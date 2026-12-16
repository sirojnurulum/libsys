# Import re untuk membersihkan newline dari subjek email.
import re

# Import dataclass untuk struktur statistik & kandidat notifikasi.
from dataclasses import dataclass

# Import timedelta untuk hitungan H-1 dan batas usia pinjaman.
from datetime import timedelta

# Import settings untuk DEFAULT_FROM_EMAIL.
from django.conf import settings

# Import send_mail untuk pengiriman email Django.
from django.core.mail import send_mail

# Import IntegrityError (race dedupe) dan transaction (atomik).
from django.db import IntegrityError, transaction

# Import timezone untuk waktu aware.
from django.utils import timezone

# Import model sirkulasi untuk mencari pinjaman dan hold.
from circulation.models import Hold, Loan

# Import model log notifikasi.
from .models import NotificationLog

# Batas maksimum percobaan pengiriman per dedupe_key.
MAX_ATTEMPTS = 3


# Statistik hasil satu run pengiriman notifikasi.
@dataclass
class NotificationStats:
    # Jumlah terkirim sukses.
    sent: int = 0
    # Jumlah dilewati (sudah terkirim/dedupe).
    skipped: int = 0
    # Jumlah gagal.
    failed: int = 0


# Satu kandidat notifikasi sebelum diproses/didedupe.
@dataclass
class Candidate:
    # Jenis notifikasi (Kind).
    kind: str
    # Email penerima.
    recipient: str
    # Subjek email.
    subject: str
    # Isi email.
    body: str
    # Kunci deduplikasi unik.
    dedupe_key: str


# Kumpulkan semua kandidat notifikasi: pinjaman H-1/terlambat dan hold siap diambil.
def _candidates(now) -> list[Candidate]:
    # Tanggal lokal acuan.
    today = timezone.localdate(now)
    # Daftar hasil kandidat.
    items: list[Candidate] = []

    # Pinjaman belum kembali dengan due_at <= besok (dan tidak terlalu lama).
    open_loans = (
        Loan.objects.filter(returned_at__isnull=True, due_at__lte=today + timedelta(days=1))
        .filter(due_at__gte=today - timedelta(days=3650))
        .select_related("patron", "item__bib")
        .order_by("id")
    )
    for loan in open_loans:
        # Relay patron; lewati bila tidak ada patron atau email kosong.
        patron = loan.patron
        if patron is None or not patron.email:
            continue
        # Judul buku untuk subject/body.
        title = loan.item.bib.title
        # Jatuh tempo besok -> kandidat DUE_SOON.
        if loan.due_at == today + timedelta(days=1):
            items.append(
                Candidate(
                    kind=NotificationLog.Kind.DUE_SOON,
                    recipient=patron.email,
                    subject=f"Pengingat jatuh tempo: {title}",
                    body=(
                        f"Halo {patron.full_name}, buku \"{title}\" (barcode {loan.item.barcode}) "
                        f"jatuh tempo pada {loan.due_at.isoformat()}. "
                        "Silakan kembalikan atau perpanjang di perpustakaan."
                    ),
                    # Dedupe unik per pinjaman + tanggal jatuh tempo.
                    dedupe_key=f"due_soon:{loan.id}:{loan.due_at.isoformat()}",
                )
            )
        # Sudah lewat jatuh tempo -> kandidat OVERDUE (dedupe per hari).
        elif loan.due_at < today:
            items.append(
                Candidate(
                    kind=NotificationLog.Kind.OVERDUE,
                    recipient=patron.email,
                    subject=f"Keterlambatan: {title}",
                    body=(
                        f"Halo {patron.full_name}, buku \"{title}\" (barcode {loan.item.barcode}) "
                        f"terlambat sejak {loan.due_at.isoformat()}. Mohon segera dikembalikan."
                    ),
                    dedupe_key=f"overdue:{loan.id}:{today.isoformat()}",
                )
            )

    # Hold yang sudah berstatus READY untuk diambil.
    ready_holds = (
        Hold.objects.filter(status=Hold.Status.READY)
        .select_related("patron", "bib")
        .order_by("id")
    )
    for hold in ready_holds:
        # Lewati hold yang sudah kedaluwarsa (expires_at < hari ini).
        if hold.expires_at is not None and hold.expires_at < today:
            continue
        # Lewati bila patron tidak punya email.
        patron = hold.patron
        if not patron.email:
            continue
        # Judul buku yang ditahan.
        title = hold.bib.title
        # Tanggal kedaluwarsa hold atau "segera" bila tidak ditetapkan.
        expiry = (
            hold.expires_at.isoformat() if hold.expires_at else "segera"
        )
        items.append(
            Candidate(
                kind=NotificationLog.Kind.HOLD_READY,
                recipient=patron.email,
                subject=f"Reservasi siap diambil: {title}",
                body=(
                    f"Halo {patron.full_name}, reservasi buku \"{title}\" sudah siap diambil "
                    f"di rak titipan sampai {expiry}."
                ),
                # Dedupe unik per hold (dikirim sekali saja).
                dedupe_key=f"hold_ready:{hold.id}",
            )
        )
    return items


# Bersihkan subjek: ganti newline jadi spasi, trim, batasi 255 karakter.
def _clean_subject(subject: str) -> str:
    # Ganti satu/lebih \r\n menjadi spasi tunggal.
    cleaned = re.sub(r"[\r\n]+", " ", subject or "").strip()
    # Batasi panjang maksimal kolom subject.
    return cleaned[:255]


# Klaim baris log untuk dedupe: buat baru / naikkan attempts / skip bila sudah terkirim/maks.
def _claim_log(candidate: Candidate, subject: str) -> tuple[NotificationLog | None, str]:
    # Kunci baris log berdasarkan dedupe_key bila sudah ada.
    log = (
        NotificationLog.objects.select_for_update()
        .filter(dedupe_key=candidate.dedupe_key)
        .first()
    )
    # Belum ada log untuk dedupe_key ini -> coba create baru.
    if log is None:
        try:
            with transaction.atomic():
                log = NotificationLog.objects.create(
                    kind=candidate.kind,
                    recipient=candidate.recipient,
                    dedupe_key=candidate.dedupe_key,
                    subject=subject,
                    body=candidate.body,
                    status=NotificationLog.Status.PENDING,
                    # Percobaan pertama.
                    attempts=1,
                )
            return log, "claimed"
        # Race condition: worker lain membuat dedupe_key yang sama -> ambil ulang barisnya.
        except IntegrityError:
            log = (
                NotificationLog.objects.select_for_update()
                .filter(dedupe_key=candidate.dedupe_key)
                .first()
            )
            # Masih tidak ada -> gagal.
            if log is None:
                return None, "failed"
            # Sudah terkirim atau sudah mencapai batas percobaan -> skip.
            if log.status == NotificationLog.Status.SENT or log.attempts >= MAX_ATTEMPTS:
                return None, "skipped"
    # Log sudah ada tapi sudah terkirim / mencapai MAX_ATTEMPTS -> skip.
    elif log.status == NotificationLog.Status.SENT or log.attempts >= MAX_ATTEMPTS:
        return None, "skipped"
    # Retry: tambah attempts, set PENDING lagi lalu simpan.
    log.attempts += 1
    log.status = NotificationLog.Status.PENDING
    log.save(update_fields=["attempts", "status", "updated_at"])
    return log, "claimed"


# Proses satu kandidat: klaim log lalu kirim email dan catat hasilnya.
def _process_candidate(candidate: Candidate, current) -> str:
    # Bersihkan subjek sebelum disimpan.
    subject = _clean_subject(candidate.subject)
    # Transaksi atomik selama klaim & pengiriman & update status.
    with transaction.atomic():
        # Klaim log dedupe; jika tidak dapat log -> kembalikan outcome skip/failed.
        log, outcome = _claim_log(candidate, subject)
        if log is None:
            return outcome
        try:
            # Kirim email (exceptions tidak ditelan agar bisa dilog).
            send_mail(
                log.subject,
                log.body,
                settings.DEFAULT_FROM_EMAIL,
                [log.recipient],
                fail_silently=False,
            )
        # Gagal kirim -> tandai FAILED dan simpan pesan error (maks 500 char).
        except Exception as exc:  # noqa: BLE001 - mail backend failure must be logged
            log.status = NotificationLog.Status.FAILED
            log.error = str(exc)[:500]
            log.save(update_fields=["status", "error", "attempts", "updated_at"])
            return "failed"
        # Sukses -> tandai SENT, catat sent_at, kosongkan error.
        else:
            log.status = NotificationLog.Status.SENT
            log.sent_at = current
            log.error = ""
            log.save(update_fields=["status", "sent_at", "error", "attempts", "updated_at"])
            return "sent"


# Entry point pengiriman notifikasi untuk semua kandidat; kembalikan statistik.
def send_notifications(*, now=None) -> NotificationStats:
    # Parameter waktu harus timezone-aware bila diberikan.
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Inisialisasi statistik.
    stats = NotificationStats()
    # Iterasi semua kandidat notifikasi saat ini.
    for candidate in _candidates(current):
        try:
            # Proses satu kandidat.
            outcome = _process_candidate(candidate, current)
        # Error tak terduga pada satu baris tidak boleh menghentikan batch.
        except Exception:  # noqa: BLE001 - one bad row must not stop the batch
            stats.failed += 1
            continue
        # Akumulasikan statistik sesuai outcome.
        if outcome == "sent":
            stats.sent += 1
        elif outcome == "failed":
            stats.failed += 1
        else:
            stats.skipped += 1
    return stats

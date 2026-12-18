# Import re untuk membersihkan newline dari subjek email.
import re

# Import dataclass untuk struktur statistik & kandidat notifikasi.
from dataclasses import dataclass

# Import datetime, time, timedelta untuk hitungan H-1, batas usia pinjaman, dan batas hari lokal.
from datetime import datetime, time, timedelta

# Import settings untuk DEFAULT_FROM_EMAIL.
from django.conf import settings

# Import send_mail untuk pengiriman email Django.
from django.core.mail import send_mail

# Import IntegrityError (race dedupe) dan transaction (atomik).
from django.db import IntegrityError, transaction

# Import timezone untuk waktu aware.
from django.utils import timezone
from django.utils.translation import gettext as _t
from django.utils.translation import gettext_lazy as _

# Import model sirkulasi untuk mencari pinjaman dan hold.
from circulation.models import Hold, Loan

# Import model log notifikasi dan template notifikasi.
from .models import NotificationLog, NotificationTemplate

# Import gateway WhatsApp opsional (normalisasi nomor, kirim, cek konfigurasi).
from .whatsapp import (
    is_whatsapp_configured,
    normalize_phone,
    send_whatsapp_message,
)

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
    # Kanal pengiriman (email/whatsapp); default email.
    channel: str = NotificationLog.Channel.EMAIL


# Pilih penerima kandidat sesuai kanal; None bila data kontak tidak tersedia.
def _recipient_for(patron, channel: str) -> str | None:
    # Kanal WhatsApp memakai nomor HP yang sudah dinormalisasi.
    if channel == NotificationLog.Channel.WHATSAPP:
        phone = normalize_phone(patron.phone)
        return phone or None
    # Kanal email memakai alamat email apa adanya.
    return patron.email or None


# Awali dedupe key dengan "wa:" untuk kanal WhatsApp agar terpisah dari email.
def _dedupe_key(channel: str, base: str) -> str:
    if channel == NotificationLog.Channel.WHATSAPP:
        return f"wa:{base}"
    return base


# Render satu teks template dengan placeholder konteks; bila placeholder tidak
# dikenal atau format salah -> pakai teks bawaan agar notifikasi tetap terkirim.
def _render_text(text: str, context: dict, fallback: str) -> str:
    try:
        return text.format_map(context)
    except (KeyError, ValueError, IndexError):
        return fallback


# Terapkan template aktif (bila ada) ke subject & body bawaan.
def _apply_template(template, context: dict, *, subject: str, body: str) -> tuple[str, str]:
    if template is None:
        return subject, body
    return (
        _render_text(template.subject_template, context, subject),
        _render_text(template.body_template, context, body),
    )


# Kumpulkan semua kandidat notifikasi: pinjaman H-1/terlambat dan hold siap diambil.
# `channel` menentukan kontak yang dipakai (email atau nomor WhatsApp).
def _candidates(now, channel: str = NotificationLog.Channel.EMAIL) -> list[Candidate]:
    # Tanggal lokal acuan.
    today = timezone.localdate(now)
    # Daftar hasil kandidat.
    items: list[Candidate] = []
    # Peta template aktif per jenis; template aktif menggantikan teks bawaan.
    templates = {t.kind: t for t in NotificationTemplate.objects.filter(is_active=True)}

    # Pinjaman belum kembali dengan due_at <= besok (dan tidak terlalu lama).
    open_loans = (
        Loan.objects.filter(returned_at__isnull=True, due_at__lte=today + timedelta(days=1))
        .filter(due_at__gte=today - timedelta(days=3650))
        .select_related("patron", "item__bib")
        .order_by("id")
    )
    for loan in open_loans:
        # Relay patron; lewati bila tidak ada patron atau kontak kanal kosong.
        patron = loan.patron
        if patron is None:
            continue
        recipient = _recipient_for(patron, channel)
        if not recipient:
            continue
        # Judul buku untuk subject/body.
        title = loan.item.bib.title
        # Konteks placeholder yang tersedia untuk template.
        context = {
            "title": title,
            "member_name": patron.full_name,
            "barcode": loan.item.barcode,
            "due_date": loan.due_at.isoformat(),
            "expiry": loan.due_at.isoformat(),
        }
        # Jatuh tempo besok -> kandidat DUE_SOON.
        if loan.due_at == today + timedelta(days=1):
            subject = _t("Pengingat jatuh tempo: %(title)s") % {"title": title}
            body = _t(
                'Halo %(name)s, buku "%(title)s" (barcode %(barcode)s) '
                "jatuh tempo pada %(due)s. "
                "Silakan kembalikan atau perpanjang di perpustakaan."
            ) % {
                "name": patron.full_name,
                "title": title,
                "barcode": loan.item.barcode,
                "due": loan.due_at.isoformat(),
            }
            subject, body = _apply_template(
                templates.get(NotificationLog.Kind.DUE_SOON),
                context,
                subject=subject,
                body=body,
            )
            items.append(
                Candidate(
                    kind=NotificationLog.Kind.DUE_SOON,
                    recipient=recipient,
                    subject=subject,
                    body=body,
                    # Dedupe unik per pinjaman + tanggal jatuh tempo.
                    dedupe_key=_dedupe_key(
                        channel, f"due_soon:{loan.pk}:{loan.due_at.isoformat()}"
                    ),
                    channel=channel,
                )
            )
        # Sudah lewat jatuh tempo -> kandidat OVERDUE (dedupe per hari).
        elif loan.due_at < today:
            subject = _t("Keterlambatan: %(title)s") % {"title": title}
            body = _t(
                'Halo %(name)s, buku "%(title)s" (barcode %(barcode)s) '
                "terlambat sejak %(due)s. Mohon segera dikembalikan."
            ) % {
                "name": patron.full_name,
                "title": title,
                "barcode": loan.item.barcode,
                "due": loan.due_at.isoformat(),
            }
            subject, body = _apply_template(
                templates.get(NotificationLog.Kind.OVERDUE),
                context,
                subject=subject,
                body=body,
            )
            items.append(
                Candidate(
                    kind=NotificationLog.Kind.OVERDUE,
                    recipient=recipient,
                    subject=subject,
                    body=body,
                    dedupe_key=_dedupe_key(
                        channel, f"overdue:{loan.pk}:{today.isoformat()}"
                    ),
                    channel=channel,
                )
            )

    # Hold yang sudah berstatus READY untuk diambil.
    ready_holds = (
        Hold.objects.filter(status=Hold.Status.READY)
        .select_related("patron", "bib", "pickup_item")
        .order_by("id")
    )
    for hold in ready_holds:
        # Lewati hold yang sudah kedaluwarsa (expires_at < hari ini).
        if hold.expires_at is not None and hold.expires_at < today:
            continue
        # Lewati bila patron tidak punya kontak untuk kanal ini.
        patron = hold.patron
        recipient = _recipient_for(patron, channel)
        if not recipient:
            continue
        # Judul buku yang ditahan.
        title = hold.bib.title
        # Tanggal kedaluwarsa hold atau "segera" bila tidak ditetapkan.
        expiry = (
            hold.expires_at.isoformat() if hold.expires_at else str(_("segera"))
        )
        # Konteks placeholder yang tersedia untuk template hold.
        context = {
            "title": title,
            "member_name": patron.full_name,
            "barcode": hold.pickup_item.barcode if hold.pickup_item else "",
            "due_date": "",
            "expiry": expiry,
        }
        subject = _t("Reservasi siap diambil: %(title)s") % {"title": title}
        body = _t(
            'Halo %(name)s, reservasi buku "%(title)s" sudah siap diambil '
            "di rak titipan sampai %(expiry)s."
        ) % {"name": patron.full_name, "title": title, "expiry": expiry}
        subject, body = _apply_template(
            templates.get(NotificationLog.Kind.HOLD_READY),
            context,
            subject=subject,
            body=body,
        )
        items.append(
            Candidate(
                kind=NotificationLog.Kind.HOLD_READY,
                recipient=recipient,
                subject=subject,
                body=body,
                # Dedupe unik per hold (dikirim sekali saja).
                dedupe_key=_dedupe_key(channel, f"hold_ready:{hold.pk}"),
                channel=channel,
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
                    channel=candidate.channel,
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
            # Kirim sesuai kanal log (exceptions tidak ditelan agar bisa dilog).
            if log.channel == NotificationLog.Channel.WHATSAPP:
                send_whatsapp_message(phone=log.recipient, body=log.body)
            else:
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


# Kirim semua kandidat untuk satu kanal pada waktu acuan tertentu.
def _send_for_channel(channel: str, current) -> NotificationStats:
    # Inisialisasi statistik.
    stats = NotificationStats()
    # Batas harian per penerima + jenis + kanal (0 = tanpa batas).
    limit = int(getattr(settings, "NOTIFICATION_DAILY_LIMIT", 0) or 0)
    # Awal & akhir hari lokal untuk menghitung log yang dibuat hari ini.
    day_start = day_end = None
    if limit > 0:
        today = timezone.localdate(current)
        day_start = timezone.make_aware(
            datetime.combine(today, time.min), timezone.get_current_timezone()
        )
        day_end = day_start + timedelta(days=1)
    # Iterasi semua kandidat notifikasi saat ini untuk kanal yang dipilih.
    for candidate in _candidates(current, channel):
        # Cek rate limit harian: jumlah log hari ini untuk penerima + jenis yang sama.
        if limit > 0 and NotificationLog.objects.filter(
            recipient=candidate.recipient,
            kind=candidate.kind,
            channel=candidate.channel,
            created_at__gte=day_start,
            created_at__lt=day_end,
        ).count() >= limit:
            stats.skipped += 1
            continue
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


# Entry point pengiriman notifikasi email untuk semua kandidat; kembalikan statistik.
def send_notifications(*, now=None) -> NotificationStats:
    # Parameter waktu harus timezone-aware bila diberikan.
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Perilaku email lama dipertahankan: hanya kandidat kanal email yang diproses.
    return _send_for_channel(NotificationLog.Channel.EMAIL, current)


# Entry point notifikasi WhatsApp opsional; dilewati total bila gateway belum dikonfigurasi.
def send_whatsapp_notifications(*, now=None) -> NotificationStats:
    # Parameter waktu harus timezone-aware bila diberikan.
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Tanpa URL gateway: tidak ada log/kiriman yang dibuat (skip gracefully).
    if not is_whatsapp_configured():
        return NotificationStats()
    # Proses kandidat kanal WhatsApp (hanya anggota yang punya nomor HP).
    return _send_for_channel(NotificationLog.Channel.WHATSAPP, current)

import re
from dataclasses import dataclass
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.utils import timezone

from circulation.models import Hold, Loan

from .models import NotificationLog

MAX_ATTEMPTS = 3


@dataclass
class NotificationStats:
    sent: int = 0
    skipped: int = 0
    failed: int = 0


@dataclass
class Candidate:
    kind: str
    recipient: str
    subject: str
    body: str
    dedupe_key: str


def _candidates(now) -> list[Candidate]:
    today = timezone.localdate(now)
    items: list[Candidate] = []

    open_loans = (
        Loan.objects.filter(returned_at__isnull=True, due_at__lte=today + timedelta(days=1))
        .filter(due_at__gte=today - timedelta(days=3650))
        .select_related("patron", "item__bib")
        .order_by("id")
    )
    for loan in open_loans:
        patron = loan.patron
        if patron is None or not patron.email:
            continue
        title = loan.item.bib.title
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
                    dedupe_key=f"due_soon:{loan.id}:{loan.due_at.isoformat()}",
                )
            )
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

    ready_holds = (
        Hold.objects.filter(status=Hold.Status.READY)
        .select_related("patron", "bib")
        .order_by("id")
    )
    for hold in ready_holds:
        if hold.expires_at is not None and hold.expires_at < today:
            continue
        patron = hold.patron
        if not patron.email:
            continue
        title = hold.bib.title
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
                dedupe_key=f"hold_ready:{hold.id}",
            )
        )
    return items


def _clean_subject(subject: str) -> str:
    cleaned = re.sub(r"[\r\n]+", " ", subject or "").strip()
    return cleaned[:255]


def _claim_log(candidate: Candidate, subject: str) -> tuple[NotificationLog | None, str]:
    log = (
        NotificationLog.objects.select_for_update()
        .filter(dedupe_key=candidate.dedupe_key)
        .first()
    )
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
                    attempts=1,
                )
            return log, "claimed"
        except IntegrityError:
            log = (
                NotificationLog.objects.select_for_update()
                .filter(dedupe_key=candidate.dedupe_key)
                .first()
            )
            if log is None:
                return None, "failed"
            if log.status == NotificationLog.Status.SENT or log.attempts >= MAX_ATTEMPTS:
                return None, "skipped"
    elif log.status == NotificationLog.Status.SENT or log.attempts >= MAX_ATTEMPTS:
        return None, "skipped"
    log.attempts += 1
    log.status = NotificationLog.Status.PENDING
    log.save(update_fields=["attempts", "status", "updated_at"])
    return log, "claimed"


def _process_candidate(candidate: Candidate, current) -> str:
    subject = _clean_subject(candidate.subject)
    with transaction.atomic():
        log, outcome = _claim_log(candidate, subject)
        if log is None:
            return outcome
        try:
            send_mail(
                log.subject,
                log.body,
                settings.DEFAULT_FROM_EMAIL,
                [log.recipient],
                fail_silently=False,
            )
        except Exception as exc:  # noqa: BLE001 - mail backend failure must be logged
            log.status = NotificationLog.Status.FAILED
            log.error = str(exc)[:500]
            log.save(update_fields=["status", "error", "attempts", "updated_at"])
            return "failed"
        else:
            log.status = NotificationLog.Status.SENT
            log.sent_at = current
            log.error = ""
            log.save(update_fields=["status", "sent_at", "error", "attempts", "updated_at"])
            return "sent"


def send_notifications(*, now=None) -> NotificationStats:
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    current = now or timezone.now()
    stats = NotificationStats()
    for candidate in _candidates(current):
        try:
            outcome = _process_candidate(candidate, current)
        except Exception:  # noqa: BLE001 - one bad row must not stop the batch
            stats.failed += 1
            continue
        if outcome == "sent":
            stats.sent += 1
        elif outcome == "failed":
            stats.failed += 1
        else:
            stats.skipped += 1
    return stats

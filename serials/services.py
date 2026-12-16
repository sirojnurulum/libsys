# Layanan domain modul serials: langganan, siklus terbitan, klaim keterlambatan, dan audit.
from datetime import date, datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from catalog.models import BibliographicRecord
from core.audit import log_action

from .models import SerialIssue, SerialSubscription

# Daftar frekuensi yang sah untuk langganan terbitan.
VALID_FREQUENCIES = {choice.value for choice in SerialSubscription.Frequency}


class SerialError(Exception):
    # Error domain serials; membawa kode (code) yang dipetakan ke pesan Indonesia di view.
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _clean_date(value, code: str) -> date:
    # Pastikan nilai berupa tanggal (date/datetime); selain itu lempar error domain.
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    raise SerialError(code)


def _validate_claim_days(value) -> int:
    # Jumlah hari klaim harus bilangan bulat tidak negatif.
    try:
        days = int(value)
    except (TypeError, ValueError):
        raise SerialError("invalid_claim_after_days") from None
    if days < 0:
        raise SerialError("invalid_claim_after_days")
    return days


def _validate_subscription_values(
    *,
    bib_id,
    frequency,
    start_date,
    end_date,
    claim_after_days,
) -> dict:
    # Validasi seluruh field wajib langganan lalu kembalikan nilai yang sudah bersih.
    bib = BibliographicRecord.objects.filter(pk=bib_id).first()
    if bib is None:
        raise SerialError("bib_not_found")
    if frequency not in VALID_FREQUENCIES:
        raise SerialError("invalid_frequency")
    if start_date is None or start_date == "":
        raise SerialError("start_date_required")
    clean_start = _clean_date(start_date, "invalid_start_date")
    clean_end = None
    if end_date is not None and end_date != "":
        clean_end = _clean_date(end_date, "invalid_end_date")
        if clean_end < clean_start:
            raise SerialError("invalid_date_range")
    clean_claim_days = _validate_claim_days(claim_after_days)
    return {
        "bib": bib,
        "start_date": clean_start,
        "end_date": clean_end,
        "claim_after_days": clean_claim_days,
    }


def create_subscription(
    *,
    actor,
    bib_id,
    vendor_name: str = "",
    issn: str = "",
    frequency: str = SerialSubscription.Frequency.MONTHLY,
    start_date,
    end_date=None,
    claim_after_days: int = 7,
    is_active: bool = True,
    notes: str = "",
) -> SerialSubscription:
    # Buat langganan terbitan baru beserta jejak audit dalam satu transaksi.
    with transaction.atomic():
        values = _validate_subscription_values(
            bib_id=bib_id,
            frequency=frequency,
            start_date=start_date,
            end_date=end_date,
            claim_after_days=claim_after_days,
        )
        subscription = SerialSubscription.objects.create(
            bib=values["bib"],
            vendor_name=(vendor_name or "").strip(),
            issn=(issn or "").strip(),
            frequency=frequency,
            start_date=values["start_date"],
            end_date=values["end_date"],
            claim_after_days=values["claim_after_days"],
            is_active=bool(is_active),
            notes=notes or "",
        )
        log_action(
            actor=actor,
            action="serial_subscription.create",
            entity=subscription,
            metadata={
                "bib_id": subscription.bib_id,
                "frequency": subscription.frequency,
                "start_date": subscription.start_date.isoformat(),
            },
        )
    return subscription


def update_subscription(
    subscription_id,
    *,
    actor,
    bib_id,
    vendor_name: str = "",
    issn: str = "",
    frequency: str = SerialSubscription.Frequency.MONTHLY,
    start_date,
    end_date=None,
    claim_after_days: int = 7,
    is_active: bool = True,
    notes: str = "",
) -> SerialSubscription:
    # Ubah data langganan; baris dikunci agar perubahan bersamaan tidak saling menimpa.
    with transaction.atomic():
        subscription = (
            SerialSubscription.objects.select_for_update().filter(pk=subscription_id).first()
        )
        if subscription is None:
            raise SerialError("subscription_not_found")
        values = _validate_subscription_values(
            bib_id=bib_id,
            frequency=frequency,
            start_date=start_date,
            end_date=end_date,
            claim_after_days=claim_after_days,
        )
        subscription.bib = values["bib"]
        subscription.vendor_name = (vendor_name or "").strip()
        subscription.issn = (issn or "").strip()
        subscription.frequency = frequency
        subscription.start_date = values["start_date"]
        subscription.end_date = values["end_date"]
        subscription.claim_after_days = values["claim_after_days"]
        subscription.is_active = bool(is_active)
        subscription.notes = notes or ""
        subscription.save()
        log_action(
            actor=actor,
            action="serial_subscription.update",
            entity=subscription,
            metadata={
                "bib_id": subscription.bib_id,
                "frequency": subscription.frequency,
                "is_active": subscription.is_active,
            },
        )
    return subscription


def add_issue(
    subscription_id,
    *,
    actor,
    volume: str = "",
    issue_number: str = "",
    expected_date,
    notes: str = "",
) -> SerialIssue:
    # Tambah terbitan baru pada langganan aktif yang belum berakhir.
    with transaction.atomic():
        subscription = (
            SerialSubscription.objects.select_for_update().filter(pk=subscription_id).first()
        )
        if subscription is None:
            raise SerialError("subscription_not_found")
        if not subscription.is_active:
            raise SerialError("subscription_inactive")
        today = timezone.localdate()
        if subscription.end_date is not None and subscription.end_date < today:
            raise SerialError("subscription_ended")
        if expected_date is None or expected_date == "":
            raise SerialError("expected_date_required")
        clean_expected = _clean_date(expected_date, "invalid_expected_date")
        clean_volume = (volume or "").strip()
        clean_number = (issue_number or "").strip()
        if SerialIssue.objects.filter(
            subscription=subscription,
            volume=clean_volume,
            issue_number=clean_number,
        ).exists():
            raise SerialError("duplicate_issue")
        issue = SerialIssue.objects.create(
            subscription=subscription,
            volume=clean_volume,
            issue_number=clean_number,
            expected_date=clean_expected,
            status=SerialIssue.Status.EXPECTED,
            notes=notes or "",
        )
        log_action(
            actor=actor,
            action="serial_issue.create",
            entity=issue,
            metadata={
                "subscription_id": subscription.pk,
                "volume": issue.volume,
                "issue_number": issue.issue_number,
                "expected_date": issue.expected_date.isoformat(),
            },
        )
    return issue


def _locked_issue(issue_id) -> SerialIssue:
    # Kunci baris terbitan (SELECT ... FOR UPDATE) agar transisi status aman dari race.
    issue = (
        SerialIssue.objects.select_for_update()
        .select_related("subscription")
        .filter(pk=issue_id)
        .first()
    )
    if issue is None:
        raise SerialError("issue_not_found")
    return issue


def receive_issue(issue_id, *, actor, received_date=None) -> SerialIssue:
    # Terima terbitan berstatus expected/claimed: isi tanggal & waktu terima, catat audit.
    with transaction.atomic():
        issue = _locked_issue(issue_id)
        if issue.status not in (SerialIssue.Status.EXPECTED, SerialIssue.Status.CLAIMED):
            raise SerialError("invalid_status")
        if received_date is not None and received_date != "":
            clean_received = _clean_date(received_date, "invalid_received_date")
        else:
            clean_received = timezone.localdate()
        issue.status = SerialIssue.Status.RECEIVED
        issue.received_date = clean_received
        issue.received_at = timezone.now()
        issue.save(update_fields=["status", "received_date", "received_at", "updated_at"])
        log_action(
            actor=actor,
            action="serial.issue_receive",
            entity=issue,
            metadata={
                "subscription_id": issue.subscription_id,
                "volume": issue.volume,
                "issue_number": issue.issue_number,
                "received_date": issue.received_date.isoformat(),
            },
        )
    return issue


def skip_issue(issue_id, *, actor) -> SerialIssue:
    # Lewati terbitan berstatus expected/claimed (tidak akan diterima).
    with transaction.atomic():
        issue = _locked_issue(issue_id)
        if issue.status not in (SerialIssue.Status.EXPECTED, SerialIssue.Status.CLAIMED):
            raise SerialError("invalid_status")
        issue.status = SerialIssue.Status.SKIPPED
        issue.save(update_fields=["status", "updated_at"])
        log_action(
            actor=actor,
            action="serial.issue_skip",
            entity=issue,
            metadata={
                "subscription_id": issue.subscription_id,
                "volume": issue.volume,
                "issue_number": issue.issue_number,
            },
        )
    return issue


def claim_overdue_issues(now=None, *, actor=None) -> int:
    # Tandai terbitan expected yang melewati batas hari klaim langganan menjadi claimed.
    if now is None:
        today = timezone.localdate()
        claimed_at_value = timezone.now()
    elif isinstance(now, datetime):
        if timezone.is_naive(now):
            now = timezone.make_aware(now, timezone.get_current_timezone())
        today = timezone.localdate(now)
        claimed_at_value = now
    elif isinstance(now, date):
        today = now
        claimed_at_value = timezone.now()
    else:
        today = timezone.localdate()
        claimed_at_value = timezone.now()

    claimed_count = 0
    with transaction.atomic():
        # Kandidat: terbitan expected pada langganan aktif yang belum berakhir.
        candidates = (
            SerialIssue.objects.select_for_update()
            .select_related("subscription")
            .filter(
                status=SerialIssue.Status.EXPECTED,
                expected_date__lt=today,
                subscription__is_active=True,
            )
            .filter(Q(subscription__end_date__isnull=True) | Q(subscription__end_date__gte=today))
            .order_by("id")
        )
        for issue in candidates:
            cutoff = today - timedelta(days=issue.subscription.claim_after_days)
            if issue.expected_date >= cutoff:
                continue
            issue.status = SerialIssue.Status.CLAIMED
            issue.claimed_at = claimed_at_value
            issue.save(update_fields=["status", "claimed_at", "updated_at"])
            log_action(
                actor=actor,
                action="serial.issue_claim",
                entity=issue,
                metadata={
                    "subscription_id": issue.subscription_id,
                    "volume": issue.volume,
                    "issue_number": issue.issue_number,
                    "expected_date": issue.expected_date.isoformat(),
                },
            )
            claimed_count += 1
    return claimed_count

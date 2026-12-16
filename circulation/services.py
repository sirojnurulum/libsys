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
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass
class CheckinResult:
    loan: Loan
    fine: Fine | None


def _require_idempotency_key(key: str) -> None:
    if not isinstance(key, str) or not key.strip():
        raise CirculationError("idempotency_key_required")


def _find_checkout_replay(*, key: str, item_id: int, member_no: str) -> Loan | None:
    existing = (
        Loan.objects.select_related("patron")
        .filter(checkout_idempotency_key=key)
        .first()
    )
    if existing is None:
        return None
    if existing.item_id != item_id:
        raise CirculationError("idempotency_conflict")
    if existing.patron is not None and existing.patron.member_no != member_no:
        raise CirculationError("idempotency_conflict")
    return existing


def _find_checkin_replay(*, key: str, item_id: int) -> CheckinResult | None:
    existing = Loan.objects.filter(return_idempotency_key=key).first()
    if existing is None:
        return None
    if existing.item_id != item_id:
        raise CirculationError("idempotency_conflict")
    return CheckinResult(loan=existing, fine=existing.fines.first())


def checkout_item(
    *,
    item_id: int,
    member_no: str,
    actor,
    idempotency_key: str,
    now: datetime | None = None,
) -> Loan:
    _require_idempotency_key(idempotency_key)
    existing = _find_checkout_replay(
        key=idempotency_key, item_id=item_id, member_no=member_no
    )
    if existing is not None:
        return existing
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    now = now or timezone.now()
    today = timezone.localdate(now)
    try:
        with transaction.atomic():
            item = (
                Item.objects.select_for_update().select_related("bib").filter(pk=item_id).first()
            )
            if item is None:
                raise CirculationError("item_not_found")
            existing = _find_checkout_replay(
                key=idempotency_key, item_id=item_id, member_no=member_no
            )
            if existing is not None:
                return existing
            patron = (
                Patron.objects.select_for_update().filter(member_no=member_no).first()
            )
            if patron is None:
                raise CirculationError("patron_not_found")
            if not patron.is_active:
                raise CirculationError("patron_inactive")
            if patron.membership_expires_at < today:
                raise CirculationError("patron_expired")
            if patron.has_active_restriction(today):
                raise CirculationError("patron_restricted")
            policy = LoanPolicy.objects.filter(
                patron_category=patron.category, item_type=item.item_type
            ).first()
            if policy is None:
                raise CirculationError("policy_missing")
            unpaid = (
                Fine.objects.filter(patron=patron, paid_at__isnull=True).aggregate(
                    total=Sum("amount_cents")
                )["total"]
                or 0
            )
            if policy.block_fine_threshold_cents > 0 and unpaid >= policy.block_fine_threshold_cents:
                raise CirculationError("fines_blocked")
            open_loans = Loan.objects.filter(patron=patron, returned_at__isnull=True)
            overdue_count = open_loans.filter(due_at__lt=today).count()
            if policy.block_overdue_count > 0 and overdue_count > policy.block_overdue_count:
                raise CirculationError("overdue_blocked")
            if open_loans.count() >= policy.max_items:
                raise CirculationError("max_items")
            ready_hold = (
                Hold.objects.select_for_update()
                .filter(pickup_item=item, status=Hold.Status.READY)
                .first()
            )
            if (
                ready_hold is not None
                and ready_hold.patron_id != patron.pk
                and item.status in (Item.Status.AVAILABLE, Item.Status.ON_HOLD_SHELF)
            ):
                raise CirculationError("item_on_hold")
            if item.status == Item.Status.ON_HOLD_SHELF:
                if ready_hold is None or ready_hold.patron_id != patron.pk:
                    raise CirculationError("item_unavailable")
            elif item.status != Item.Status.AVAILABLE:
                raise CirculationError("item_unavailable")
            holidays = set(Holiday.objects.values_list("date", flat=True))
            loan = Loan.objects.create(
                item=item,
                patron=patron,
                checked_out_at=now,
                due_at=calculate_due_date(today, policy.loan_days, holidays),
                checkout_idempotency_key=idempotency_key,
            )
            item.status = Item.Status.ON_LOAN
            item.save(update_fields=["status", "updated_at"])
            if ready_hold is not None:
                ready_hold.status = Hold.Status.FULFILLED
                ready_hold.fulfilled_loan = loan
                ready_hold.save(update_fields=["status", "fulfilled_loan", "updated_at"])
            log_action(actor=actor, action="loan.checkout", entity=loan)
            return loan
    except IntegrityError:
        existing = _find_checkout_replay(
            key=idempotency_key, item_id=item_id, member_no=member_no
        )
        if existing is not None:
            return existing
        raise


def _validate_now(now: datetime | None) -> datetime:
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    return now or timezone.now()


def place_hold(*, bib_id: int, patron, now: datetime | None = None) -> Hold:
    current = _validate_now(now)
    today = timezone.localdate(current)
    with transaction.atomic():
        locked_patron = (
            Patron.objects.select_for_update().filter(pk=patron.pk).first()
        )
        if locked_patron is None:
            raise CirculationError("patron_not_found")
        if not locked_patron.is_active:
            raise CirculationError("patron_inactive")
        if locked_patron.membership_expires_at < today:
            raise CirculationError("patron_expired")
        if locked_patron.has_active_restriction(today):
            raise CirculationError("patron_restricted")
        if not BibliographicRecord.objects.filter(pk=bib_id).exists():
            raise CirculationError("bib_not_found")
        if Hold.objects.filter(
            bib_id=bib_id,
            patron=locked_patron,
            status__in=(Hold.Status.PENDING, Hold.Status.READY),
        ).exists():
            raise CirculationError("duplicate_hold")
        last_position = (
            Hold.objects.filter(
                bib_id=bib_id,
                status__in=(Hold.Status.PENDING, Hold.Status.READY),
            ).aggregate(max_position=models.Max("position"))["max_position"]
            or 0
        )
        return Hold.objects.create(
            bib_id=bib_id,
            patron=locked_patron,
            status=Hold.Status.PENDING,
            position=last_position + 1,
        )


def renew_loan(*, loan_id: int, actor, now: datetime | None = None) -> Loan:
    current = _validate_now(now)
    today = timezone.localdate(current)
    with transaction.atomic():
        loan = Loan.objects.select_for_update().filter(pk=loan_id).first()
        if loan is None:
            raise CirculationError("loan_not_found")
        item = Item.objects.select_for_update().get(pk=loan.item_id)
        if loan.returned_at is not None:
            raise CirculationError("loan_returned")
        if loan.patron_id is None:
            raise CirculationError("patron_missing")
        patron = Patron.objects.select_for_update().filter(pk=loan.patron_id).first()
        if patron is None:
            raise CirculationError("patron_missing")
        if today > loan.due_at:
            raise CirculationError("loan_overdue")
        policy = LoanPolicy.objects.filter(
            patron_category=patron.category, item_type=item.item_type
        ).first()
        if policy is None:
            raise CirculationError("policy_missing")
        if loan.renewal_count >= policy.max_renewals:
            raise CirculationError("renewal_limit")
        if not patron.is_active:
            raise CirculationError("patron_inactive")
        if patron.membership_expires_at < today:
            raise CirculationError("patron_expired")
        if patron.has_active_restriction(today):
            raise CirculationError("patron_restricted")
        if policy.block_renew_on_hold and Hold.objects.filter(
            bib_id=item.bib_id,
            status__in=(Hold.Status.PENDING, Hold.Status.READY),
        ).exclude(patron_id=patron.pk).exists():
            raise CirculationError("renew_blocked_hold")
        holidays = set(Holiday.objects.values_list("date", flat=True))
        loan.due_at = calculate_due_date(today, policy.renewal_days, holidays)
        loan.renewal_count += 1
        loan.save(update_fields=["due_at", "renewal_count", "updated_at"])
        log_action(actor=actor, action="loan.renew", entity=loan)
        return loan


def checkin_item(
    *,
    item_id: int,
    actor,
    idempotency_key: str,
    now: datetime | None = None,
) -> CheckinResult:
    _require_idempotency_key(idempotency_key)
    existing = _find_checkin_replay(key=idempotency_key, item_id=item_id)
    if existing is not None:
        return existing
    current = _validate_now(now)
    today = timezone.localdate(current)
    try:
        with transaction.atomic():
            return _checkin_locked(
                item_id=item_id, actor=actor, idempotency_key=idempotency_key, current=current,
                today=today,
            )
    except IntegrityError:
        existing = _find_checkin_replay(key=idempotency_key, item_id=item_id)
        if existing is not None:
            return existing
        raise


def _checkin_locked(*, item_id: int, actor, idempotency_key: str, current, today):
    item = Item.objects.select_for_update().filter(pk=item_id).first()
    if item is None:
        raise CirculationError("item_not_found")
    existing = _find_checkin_replay(key=idempotency_key, item_id=item_id)
    if existing is not None:
        return existing
    loan = (
        Loan.objects.select_for_update()
        .filter(item=item, returned_at__isnull=True)
        .first()
    )
    if loan is None:
        raise CirculationError("no_open_loan")
    patron = None
    if loan.patron_id is not None:
        patron = Patron.objects.select_for_update().filter(pk=loan.patron_id).first()
    fine_amount = 0
    if patron is not None:
        policy = LoanPolicy.objects.filter(
            patron_category=patron.category, item_type=item.item_type
        ).first()
        if policy is None:
            raise CirculationError("policy_missing")
        fine_amount = compute_late_fine(loan.due_at, today, policy)
    loan.returned_at = current
    loan.return_idempotency_key = idempotency_key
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
    if fine_amount > 0 and patron is not None:
        fine = Fine.objects.create(
            patron=patron,
            loan=loan,
            reason=Fine.Reason.LATE,
            amount_cents=fine_amount,
            assessed_at=current,
        )
    next_hold = (
        Hold.objects.select_for_update()
        .filter(bib_id=item.bib_id, status=Hold.Status.PENDING)
        .order_by("position", "id")
        .first()
    )
    if next_hold is not None:
        next_hold.status = Hold.Status.READY
        next_hold.pickup_item = item
        next_hold.expires_at = today + timedelta(days=settings.HOLD_SHELF_DAYS)
        next_hold.save(
            update_fields=["status", "pickup_item", "expires_at", "updated_at"]
        )
        item.status = Item.Status.ON_HOLD_SHELF
    else:
        item.status = Item.Status.AVAILABLE
    item.save(update_fields=["status", "updated_at"])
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
    cleaned_reason = (reason or "").strip()
    if not cleaned_reason:
        raise CirculationError("restriction_reason_required")
    with transaction.atomic():
        patron = Patron.objects.select_for_update().filter(pk=patron_id).first()
        if patron is None:
            raise CirculationError("patron_not_found")
        restriction = PatronRestriction.objects.create(
            patron=patron,
            reason=cleaned_reason,
            created_by=actor,
            expires_at=expires_at,
        )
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
    current = _validate_now(now)
    with transaction.atomic():
        restriction = (
            PatronRestriction.objects.select_for_update().filter(pk=restriction_id).first()
        )
        if restriction is None:
            raise CirculationError("restriction_not_found")
        if restriction.revoked_at is not None:
            return restriction
        restriction.revoked_at = current
        restriction.revoked_by = actor
        restriction.save(update_fields=["revoked_at", "revoked_by"])
        log_action(actor=actor, action="restriction.revoke", entity=restriction)
        return restriction


def settle_fine(*, fine_id: int, actor, now: datetime | None = None) -> Payment:
    current = _validate_now(now)
    with transaction.atomic():
        fine = Fine.objects.select_for_update().filter(pk=fine_id).first()
        if fine is None:
            raise CirculationError("fine_not_found")
        if fine.paid_at is not None:
            raise CirculationError("fine_already_paid")
        if fine.amount_cents <= 0:
            raise CirculationError("invalid_fine_amount")
        payment = Payment.objects.create(
            fine=fine, amount_cents=fine.amount_cents, received_by=actor
        )
        fine.paid_at = current
        fine.save(update_fields=["paid_at", "updated_at"])
        if fine.loan_id is not None:
            loan = Loan.objects.select_for_update().filter(pk=fine.loan_id).first()
            if loan is not None and loan.returned_at is not None:
                patron = Patron.objects.filter(pk=fine.patron_id).first()
                has_other_unpaid = (
                    Fine.objects.filter(loan_id=loan.pk, paid_at__isnull=True)
                    .exclude(pk=fine.pk)
                    .exists()
                )
                if (
                    patron is not None
                    and not patron.history_retention_opt_in
                    and not has_other_unpaid
                ):
                    loan.patron = None
                    loan.save(update_fields=["patron", "updated_at"])
        log_action(
            actor=actor,
            action="fine.settle",
            entity=fine,
            metadata={"amount_cents": fine.amount_cents},
        )
        return payment

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from django.db import IntegrityError, transaction
from django.utils import timezone
from hypothesis import given
from hypothesis import strategies as st

from catalog.models import BibliographicRecord, Item
from circulation.models import Fine, Hold, Holiday, Loan, LoanPolicy, Payment
from circulation.rules import calculate_due_date, compute_late_fine
from patrons.models import Patron


@pytest.mark.django_db
def test_models_and_defaults():
    policy = LoanPolicy.objects.create(
        patron_category="general", item_type="book", loan_days=7, renewal_days=3, max_items=3
    )
    assert policy.fine_multiplier == 1
    assert policy.block_renew_on_hold is True
    holiday = Holiday.objects.create(date=date(2026, 12, 25), name="Natal")
    assert str(holiday)
    assert LoanPolicy._meta.permissions == [("can_adjust_fines", "Can adjust fine settings")]


def test_calculate_due_date_counts_open_days_and_skips_holidays():
    checkout = date(2026, 12, 18)  # Friday
    holidays = {date(2026, 12, 21)}  # Monday
    # Sat 19 + Sun 20 + Tue 22 = 3 open days (Monday skipped)
    assert calculate_due_date(checkout, 3, holidays) == date(2026, 12, 22)
    assert calculate_due_date(checkout, 1, set()) == date(2026, 12, 19)
    with pytest.raises(ValueError):
        calculate_due_date(checkout, 0, set())


def test_compute_late_fine_deterministic():
    policy = SimpleNamespace(fine_per_day_cents=1000, fine_multiplier=2, fine_grace_days=2, fine_cap_cents=5000)
    due = date(2026, 12, 10)
    assert compute_late_fine(due, due, policy) == 0
    assert compute_late_fine(due, date(2026, 12, 11), policy) == 0
    assert compute_late_fine(due, date(2026, 12, 12), policy) == 0  # 2 late <= grace 2
    assert compute_late_fine(due, date(2026, 12, 13), policy) == 2000  # 3-2=1 * 1000 * 2
    assert compute_late_fine(due, date(2026, 12, 30), policy) == 5000  # capped
    no_cap = SimpleNamespace(fine_per_day_cents=1000, fine_multiplier=1, fine_grace_days=0, fine_cap_cents=0)
    assert compute_late_fine(due, date(2026, 12, 30), no_cap) == 20000


@given(
    days=st.integers(min_value=-10, max_value=400),
    rate=st.integers(0, 100000),
    mult=st.integers(1, 10),
    grace=st.integers(0, 30),
    cap=st.integers(0, 10_000_000),
)
def test_compute_late_fine_properties(days, rate, mult, grace, cap):
    policy = SimpleNamespace(fine_per_day_cents=rate, fine_multiplier=mult, fine_grace_days=grace, fine_cap_cents=cap)
    due = date(2026, 1, 1)
    returned = due + timedelta(days=days)
    result = compute_late_fine(due, returned, policy)
    raw = max(0, days - grace) * rate * mult
    expected = min(cap, raw) if cap > 0 else raw
    assert result == expected
    assert result >= 0
    if cap > 0:
        assert result <= cap


@pytest.mark.django_db
def test_partial_unique_open_loan_per_item():
    user = __import__("django.contrib.auth.models", fromlist=["User"]).User.objects.create_user("M1", password="x")
    patron = Patron.objects.create(
        user=user, member_no="M1", full_name="A", email="a@example.id", category="general",
        membership_expires_at=date(2027, 1, 1),
    )
    bib = BibliographicRecord.objects.create(title="Buku")
    item = Item.objects.create(bib=bib, barcode="B1")
    now = timezone.now()
    Loan.objects.create(item=item, patron=patron, checked_out_at=now, due_at=now.date() + timedelta(days=7))
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            Loan.objects.create(item=item, patron=patron, checked_out_at=now, due_at=now.date() + timedelta(days=7))
    first = Loan.objects.get(item=item, returned_at__isnull=True)
    first.returned_at = now
    first.save()
    Loan.objects.create(item=item, patron=patron, checked_out_at=now, due_at=now.date() + timedelta(days=7))


@pytest.mark.django_db
def test_fine_outstanding_and_payment_relation():
    user = __import__("django.contrib.auth.models", fromlist=["User"]).User.objects.create_user("M2", password="x")
    patron = Patron.objects.create(
        user=user, member_no="M2", full_name="B", email="b@example.id", category="general",
        membership_expires_at=date(2027, 1, 1),
    )
    fine = Fine.objects.create(patron=patron, amount_cents=5000, reason="manual", assessed_at=timezone.now())
    assert fine.outstanding_cents == 5000
    fine.paid_at = timezone.now()
    assert fine.outstanding_cents == 0
    assert isinstance(Payment, type)
    assert isinstance(Hold, type)

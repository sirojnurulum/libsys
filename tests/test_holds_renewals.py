from datetime import date, datetime

import pytest
from django.contrib.auth.models import User
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Hold, Holiday, Loan, LoanPolicy
from circulation.services import CirculationError, place_hold, renew_loan
from core.models import AuditLog
from patrons.models import Patron, PatronRestriction


def make_env():
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    users = []
    patrons = []
    for i in (1, 2):
        u = User.objects.create_user(f"M{i}", email=f"m{i}@example.id", password="x")
        p = Patron.objects.create(
            user=u, member_no=f"M{i}", full_name=f"Anggota {i}", email=f"m{i}@example.id",
            category="general", membership_expires_at=date(2027, 12, 31),
        )
        users.append(u)
        patrons.append(p)
    bib = BibliographicRecord.objects.create(title="Buku Uji")
    item = Item.objects.create(bib=bib, barcode="BC-001")
    policy = LoanPolicy.objects.create(
        patron_category="general", item_type="book", loan_days=7, renewal_days=3,
        max_items=3, max_renewals=1, block_renew_on_hold=True,
    )
    return staff, patrons, bib, item, policy


@pytest.mark.django_db
def test_place_hold_queue_positions_and_duplicate():
    staff, patrons, bib, item, policy = make_env()
    h1 = place_hold(bib_id=bib.id, patron=patrons[0])
    h2 = place_hold(bib_id=bib.id, patron=patrons[1])
    assert (h1.status, h1.position) == ("pending", 1)
    assert (h2.status, h2.position) == ("pending", 2)
    with pytest.raises(CirculationError) as exc:
        place_hold(bib_id=bib.id, patron=patrons[0])
    assert exc.value.code == "duplicate_hold"


@pytest.mark.django_db
def test_place_hold_validation():
    staff, patrons, bib, item, policy = make_env()
    with pytest.raises(CirculationError) as exc:
        place_hold(bib_id=9999, patron=patrons[0])
    assert exc.value.code == "bib_not_found"
    patrons[0].is_active = False
    patrons[0].save()
    with pytest.raises(CirculationError) as exc:
        place_hold(bib_id=bib.id, patron=patrons[0])
    assert exc.value.code == "patron_inactive"
    patrons[0].is_active = True
    patrons[0].membership_expires_at = date(2020, 1, 1)
    patrons[0].save()
    with pytest.raises(CirculationError) as exc:
        place_hold(bib_id=bib.id, patron=patrons[0])
    assert exc.value.code == "patron_expired"
    patrons[0].membership_expires_at = date(2027, 12, 31)
    patrons[0].save()
    PatronRestriction.objects.create(patron=patrons[0], reason="x")
    with pytest.raises(CirculationError) as exc:
        place_hold(bib_id=bib.id, patron=patrons[0])
    assert exc.value.code == "patron_restricted"


@pytest.mark.django_db
def test_renewal_extends_due_date_and_skips_holiday():
    staff, patrons, bib, item, policy = make_env()
    now = timezone.make_aware(datetime(2026, 12, 20, 9, 0))
    loan = Loan.objects.create(
        item=item, patron=patrons[0], checked_out_at=now, due_at=date(2026, 12, 22)
    )
    Holiday.objects.create(date=date(2026, 12, 23), name="Libur")
    loan = renew_loan(loan_id=loan.id, actor=staff, now=now)
    assert loan.renewal_count == 1
    # 3 open days after Dec 20: 21, 22, 24 (23 holiday)
    assert loan.due_at == date(2026, 12, 24)
    assert AuditLog.objects.filter(action="loan.renew").exists()


@pytest.mark.django_db
def test_renewal_failures():
    staff, patrons, bib, item, policy = make_env()
    now = timezone.make_aware(datetime(2026, 12, 20, 9, 0))

    def make_loan(**kwargs):
        defaults = dict(item=item, patron=patrons[0], checked_out_at=now, due_at=date(2026, 12, 25))
        defaults.update(kwargs)
        return Loan.objects.create(**defaults)

    loan = make_loan(renewal_count=1)
    with pytest.raises(CirculationError) as exc:
        renew_loan(loan_id=loan.id, actor=staff, now=now)
    assert exc.value.code == "renewal_limit"
    policy.max_renewals = 5
    policy.save()
    loan.returned_at = now
    loan.renewal_count = 0
    loan.save()
    with pytest.raises(CirculationError) as exc:
        renew_loan(loan_id=loan.id, actor=staff, now=now)
    assert exc.value.code == "loan_returned"

    overdue = make_loan(due_at=date(2026, 12, 19))
    with pytest.raises(CirculationError) as exc:
        renew_loan(loan_id=overdue.id, actor=staff, now=now)
    assert exc.value.code == "loan_overdue"
    overdue.returned_at = now
    overdue.save()

    active = make_loan()
    Hold.objects.create(bib=bib, patron=patrons[1], status="pending", position=1)
    with pytest.raises(CirculationError) as exc:
        renew_loan(loan_id=active.id, actor=staff, now=now)
    assert exc.value.code == "renew_blocked_hold"

    # same patron's own hold does not block; flag false also allows
    Hold.objects.all().update(patron=patrons[0])
    renewed = renew_loan(loan_id=active.id, actor=staff, now=now)
    assert renewed.renewal_count == 1
    policy.block_renew_on_hold = False
    policy.save()
    renewed2 = renew_loan(loan_id=active.id, actor=staff, now=now)
    assert renewed2.renewal_count == 2

    active.patron.is_active = False
    active.patron.save()
    active.renewal_count = 0
    active.save()
    with pytest.raises(CirculationError) as exc:
        renew_loan(loan_id=active.id, actor=staff, now=now)
    assert exc.value.code == "patron_inactive"

    Loan.objects.filter(pk=active.pk).update(patron=None)
    with pytest.raises(CirculationError) as exc:
        renew_loan(loan_id=active.id, actor=staff, now=now)
    assert exc.value.code == "patron_missing"

    with pytest.raises(CirculationError) as exc:
        renew_loan(loan_id=99999, actor=staff, now=now)
    assert exc.value.code == "loan_not_found"

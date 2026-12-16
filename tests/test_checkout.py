from datetime import date, datetime

import pytest
from django.contrib.auth.models import Permission, User
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Fine, Holiday, Loan, LoanPolicy
from circulation.services import CirculationError, checkout_item
from core.models import AuditLog
from patrons.models import Patron, PatronRestriction


def make_env(*, category="general", item_type="book", max_items=3, threshold=0, overdue_block=0):
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    user = User.objects.create_user("M001", email="m1@example.id", password="x")
    patron = Patron.objects.create(
        user=user,
        member_no="M001",
        full_name="Siti",
        email="m1@example.id",
        category=category,
        membership_expires_at=date(2027, 12, 31),
    )
    bib = BibliographicRecord.objects.create(title="Buku Uji")
    item = Item.objects.create(bib=bib, barcode="BC-001", item_type=item_type)
    policy = LoanPolicy.objects.create(
        patron_category=category,
        item_type=item_type,
        loan_days=7,
        renewal_days=3,
        max_items=max_items,
        max_renewals=1,
        block_fine_threshold_cents=threshold,
        block_overdue_count=overdue_block,
    )
    return staff, patron, bib, item, policy


@pytest.mark.django_db
def test_checkout_is_idempotent():
    staff, patron, bib, item, policy = make_env()
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    loan1 = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1", now=now)
    loan2 = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1", now=now)
    assert loan2.pk == loan1.pk
    assert Loan.objects.filter(item=item, returned_at__isnull=True).count() == 1
    assert AuditLog.objects.filter(action="loan.checkout").count() == 1
    item.refresh_from_db()
    assert item.status == "on_loan"


@pytest.mark.django_db
def test_checkout_idempotency_key_replayed_after_other_state_does_not_fail():
    staff, patron, bib, item, policy = make_env()
    now = timezone.now()
    loan = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="same", now=now)
    item.status = "available"
    item.save()
    again = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="same", now=now)
    assert again.pk == loan.pk


@pytest.mark.django_db
def test_checkout_blocks_when_unpaid_fines_reach_threshold():
    staff, patron, bib, item, policy = make_env(threshold=50000)
    Fine.objects.create(
        patron=patron, amount_cents=50000, reason="manual", assessed_at=timezone.now()
    )
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1")
    assert exc.value.code == "fines_blocked"


@pytest.mark.django_db
def test_checkout_restriction_inactive_expired_and_max_items():
    staff, patron, bib, item, policy = make_env(max_items=1)
    PatronRestriction.objects.create(patron=patron, reason="rusak")
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1")
    assert exc.value.code == "patron_restricted"
    PatronRestriction.objects.update(revoked_at=timezone.now())
    patron.is_active = False
    patron.save()
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k2")
    assert exc.value.code == "patron_inactive"
    patron.is_active = True
    patron.membership_expires_at = date(2020, 1, 1)
    patron.save()
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k3")
    assert exc.value.code == "patron_expired"
    patron.membership_expires_at = date(2027, 12, 31)
    patron.save()
    # consume max item quota via existing open loan
    other_item = Item.objects.create(bib=bib, barcode="BC-002")
    checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k4")
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=other_item.id, member_no="M001", actor=staff, idempotency_key="k5")
    assert exc.value.code == "max_items"


@pytest.mark.django_db
def test_checkout_due_date_skips_holiday_and_rejects_unavailable_item():
    staff, patron, bib, item, policy = make_env()
    Holiday.objects.create(date=date(2026, 12, 21), name="Libur")
    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))  # Friday
    loan = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1", now=now)
    assert loan.due_at == date(2026, 12, 26)  # 7 open days after Fri 18: Sat19,Sun20,Mon21 skip,Tue22..Fri25,Sat26
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k2", now=now)
    assert exc.value.code == "item_unavailable"


@pytest.mark.django_db
def test_checkout_overdue_block_and_missing_entities():
    staff, patron, bib, item, policy = make_env(overdue_block=1)
    other = Item.objects.create(bib=bib, barcode="BC-002")
    now = timezone.make_aware(datetime(2026, 12, 1, 9, 0))
    Loan.objects.create(
        item=other, patron=patron, checked_out_at=now, due_at=date(2026, 12, 5)
    )
    Loan.objects.create(
        item=Item.objects.create(bib=bib, barcode="BC-003"),
        patron=patron, checked_out_at=now, due_at=date(2026, 12, 6),
    )
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1")
    assert exc.value.code == "overdue_blocked"
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=99999, member_no="M001", actor=staff, idempotency_key="k2")
    assert exc.value.code == "item_not_found"
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="NOPE", actor=staff, idempotency_key="k3")
    assert exc.value.code == "patron_not_found"


@pytest.mark.django_db
def test_checkout_view_permission_and_success(client):
    staff, patron, bib, item, policy = make_env()
    client.force_login(staff)
    assert client.get("/staf/sirkulasi/pinjam/").status_code == 403
    staff.user_permissions.add(Permission.objects.get(codename="add_loan"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.get("/staf/sirkulasi/pinjam/")
    assert response.status_code == 200
    assert b'data-testid="checkout-barcode-input"' in response.content
    response = client.post(
        "/staf/sirkulasi/pinjam/",
        {"member": "M001", "barcode": "BC-001", "idempotency_key": "view-key"},
    )
    assert response.status_code == 200
    assert Loan.objects.filter(checkout_idempotency_key="view-key").exists()
    assert b"berhasil" in response.content.lower() or b"jatuh tempo" in response.content.lower()


@pytest.mark.django_db
def test_checkout_ready_hold_on_shelf_for_owner_succeeds_and_other_patron_is_blocked():
    from circulation.models import Hold

    staff, patron, bib, item, policy = make_env()
    other_user = User.objects.create_user("M002", email="m2@example.id", password="x")
    other = Patron.objects.create(
        user=other_user,
        member_no="M002",
        full_name="Dua",
        email="m2@example.id",
        category="general",
        membership_expires_at=date(2027, 12, 31),
    )
    hold = Hold.objects.create(
        bib=bib, patron=patron, status="ready", pickup_item=item, position=1
    )
    item.status = "on_hold_shelf"
    item.save()

    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M002", actor=staff, idempotency_key="k-other")
    assert exc.value.code == "item_on_hold"

    loan = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k-owner")
    hold.refresh_from_db()
    item.refresh_from_db()
    assert hold.status == "fulfilled"
    assert hold.fulfilled_loan_id == loan.pk
    assert item.status == "on_loan"
    assert loan.patron == patron and other != patron


@pytest.mark.django_db
def test_checkout_on_hold_shelf_without_ready_hold_is_unavailable():
    staff, patron, bib, item, policy = make_env()
    item.status = "on_hold_shelf"
    item.save()
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1")
    assert exc.value.code == "item_unavailable"


@pytest.mark.django_db
def test_checkout_idempotency_rejects_payload_mismatch_and_empty_key():
    staff, patron, bib, item, policy = make_env()
    other_user = User.objects.create_user("M002", email="m2@example.id", password="x")
    Patron.objects.create(
        user=other_user, member_no="M002", full_name="Dua", email="m2@example.id",
        category="general", membership_expires_at=date(2027, 12, 31),
    )
    second_item = Item.objects.create(bib=bib, barcode="BC-002")
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="")
    assert exc.value.code == "idempotency_key_required"

    loan = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="same")
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=second_item.id, member_no="M001", actor=staff, idempotency_key="same")
    assert exc.value.code == "idempotency_conflict"
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M002", actor=staff, idempotency_key="same")
    assert exc.value.code == "idempotency_conflict"
    again = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="same")
    assert again.pk == loan.pk


@pytest.mark.django_db(transaction=True)
def test_checkout_concurrent_same_idempotency_key_returns_same_loan():
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections

    staff, patron, bib, item, policy = make_env()
    now = timezone.now()

    def do_checkout(_):
        close_old_connections()
        try:
            return checkout_item(
                item_id=item.id,
                member_no="M001",
                actor=staff,
                idempotency_key="concurrent-key",
                now=now,
            ).pk
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(do_checkout, range(2)))
    assert results[0] == results[1]
    assert Loan.objects.filter(checkout_idempotency_key="concurrent-key").count() == 1
    assert Loan.objects.filter(item=item, returned_at__isnull=True).count() == 1

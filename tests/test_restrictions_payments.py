from datetime import date, datetime

import pytest
from django.contrib.auth.models import Permission, User
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Fine, Loan, LoanPolicy, Payment
from circulation.services import (
    CirculationError,
    add_restriction,
    checkout_item,
    revoke_restriction,
    settle_fine,
)
from core.models import AuditLog
from patrons.models import Patron, PatronRestriction


def make_env(*, opt_in=False, threshold=0):
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    user = User.objects.create_user("M001", email="m1@example.id", password="x")
    patron = Patron.objects.create(
        user=user, member_no="M001", full_name="Siti", email="m1@example.id",
        category="general", membership_expires_at=date(2027, 12, 31),
        history_retention_opt_in=opt_in,
    )
    bib = BibliographicRecord.objects.create(title="Buku Uji")
    item = Item.objects.create(bib=bib, barcode="BC-001")
    policy = LoanPolicy.objects.create(
        patron_category="general", item_type="book", loan_days=7, renewal_days=3,
        max_items=3, max_renewals=1, fine_per_day_cents=1000, fine_multiplier=1,
        fine_grace_days=0, fine_cap_cents=0, block_fine_threshold_cents=threshold,
    )
    return staff, patron, bib, item, policy


@pytest.mark.django_db
def test_add_restriction_blocks_checkout_and_audit_windows():
    staff, patron, bib, item, policy = make_env()
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    restriction = add_restriction(patron_id=patron.id, reason="Buku rusak", actor=staff)
    assert AuditLog.objects.filter(action="restriction.add", entity_id=str(restriction.pk)).exists()
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1", now=now)
    assert exc.value.code == "patron_restricted"
    revoke_restriction(restriction_id=restriction.pk, actor=staff, now=now)
    assert AuditLog.objects.filter(action="restriction.revoke").exists()
    loan = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k2", now=now)
    assert loan.id

    expired = add_restriction(
        patron_id=patron.id, reason="Sementara", actor=staff, expires_at=date(2026, 12, 15)
    )
    assert patron.has_active_restriction(date(2026, 12, 16)) is False
    assert expired.pk != restriction.pk

    with pytest.raises(CirculationError) as exc:
        add_restriction(patron_id=patron.id, reason="  ", actor=staff)
    assert exc.value.code == "restriction_reason_required"


@pytest.mark.django_db
def test_settle_fine_creates_payment_anonymizes_and_is_not_repeatable():
    staff, patron, bib, item, policy = make_env(opt_in=False)
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    loan = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1", now=now)
    loan.returned_at = now
    loan.save()
    fine = Fine.objects.create(
        patron=patron, loan=loan, amount_cents=5000, reason="late", assessed_at=now
    )
    loan.patron = patron
    loan.save()
    payment = settle_fine(fine_id=fine.id, actor=staff, now=now)
    assert payment.amount_cents == 5000
    assert payment.received_by == staff
    fine.refresh_from_db()
    loan.refresh_from_db()
    assert fine.paid_at == now
    assert loan.patron is None
    assert Payment.objects.count() == 1
    assert AuditLog.objects.filter(action="fine.settle").exists()
    with pytest.raises(CirculationError) as exc:
        settle_fine(fine_id=fine.id, actor=staff, now=now)
    assert exc.value.code == "fine_already_paid"


@pytest.mark.django_db
def test_opt_in_patron_keeps_link_after_settlement():
    staff, patron, bib, item, policy = make_env(opt_in=True)
    now = timezone.now()
    loan = Loan.objects.create(
        item=item, patron=patron, checked_out_at=now, due_at=date(2026, 12, 16), returned_at=now
    )
    fine = Fine.objects.create(
        patron=patron, loan=loan, amount_cents=1000, reason="late", assessed_at=now
    )
    settle_fine(fine_id=fine.id, actor=staff, now=now)
    loan.refresh_from_db()
    assert loan.patron == patron


@pytest.mark.django_db
def test_settling_blocking_fine_unblocks_checkout():
    staff, patron, bib, item, policy = make_env(threshold=5000)
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    fine = Fine.objects.create(
        patron=patron, amount_cents=5000, reason="manual", assessed_at=now
    )
    with pytest.raises(CirculationError) as exc:
        checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k1", now=now)
    assert exc.value.code == "fines_blocked"
    settle_fine(fine_id=fine.id, actor=staff, now=now)
    loan = checkout_item(item_id=item.id, member_no="M001", actor=staff, idempotency_key="k2", now=now)
    assert loan.id


@pytest.mark.django_db
def test_staff_patron_detail_and_actions(client):
    staff, patron, bib, item, policy = make_env()
    now = timezone.now()
    loan = Loan.objects.create(
        item=item, patron=patron, checked_out_at=now, due_at=date(2026, 12, 20)
    )
    fine = Fine.objects.create(patron=patron, loan=loan, amount_cents=3000, reason="late", assessed_at=now)
    PatronRestriction.objects.create(patron=patron, reason="Aktif", created_by=staff)
    client.force_login(staff)
    detail_url = "/staf/anggota/M001/"
    assert client.get(detail_url).status_code == 403
    staff.user_permissions.add(Permission.objects.get(codename="view_patron"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.get(detail_url)
    assert response.status_code == 200
    content = response.content.decode()
    assert "Siti" in content
    assert "Buku Uji" in content
    assert 'data-testid="settle-fine-button"' in content
    assert 'data-testid="restriction-submit-button"' in content
    assert "Aktif" in content
    assert client.post("/staf/anggota/M001/restriksi/tambah/", {"reason": "Baru"}).status_code == 403
    staff.user_permissions.add(Permission.objects.get(codename="change_patron"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.post("/staf/anggota/M001/restriksi/tambah/", {"reason": "Baru"})
    assert response.status_code == 302
    assert response.url == detail_url
    assert PatronRestriction.objects.filter(patron=patron, reason="Baru").exists()
    new_restriction = PatronRestriction.objects.get(patron=patron, reason="Baru")
    response = client.post(f"/staf/anggota/M001/restriksi/{new_restriction.pk}/cabut/")
    assert response.status_code == 302
    new_restriction.refresh_from_db()
    assert new_restriction.revoked_at is not None
    assert client.post(f"/staf/anggota/M001/denda/{fine.pk}/lunasi/").status_code == 403
    staff.user_permissions.add(Permission.objects.get(codename="change_fine"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.post(f"/staf/anggota/M001/denda/{fine.pk}/lunasi/")
    assert response.status_code == 302
    fine.refresh_from_db()
    assert fine.paid_at is not None
    assert client.get(detail_url + "restriksi/1/cabut/").status_code == 405

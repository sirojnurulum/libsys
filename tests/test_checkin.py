from datetime import date, datetime, timedelta

import pytest
from django.contrib.auth.models import Permission, User
from django.test import override_settings
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Fine, Hold, Loan, LoanPolicy
from circulation.services import CheckinResult, CirculationError, checkin_item
from core.models import AuditLog
from patrons.models import Patron


def make_env(*, opt_in=False):
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    user = User.objects.create_user("M001", email="m1@example.id", password="x")
    patron = Patron.objects.create(
        user=user,
        member_no="M001",
        full_name="Siti",
        email="m1@example.id",
        category="general",
        membership_expires_at=date(2027, 12, 31),
        history_retention_opt_in=opt_in,
    )
    bib = BibliographicRecord.objects.create(title="Buku Uji")
    item = Item.objects.create(bib=bib, barcode="BC-001", status="on_loan")
    policy = LoanPolicy.objects.create(
        patron_category="general",
        item_type="book",
        loan_days=7,
        renewal_days=3,
        max_items=3,
        max_renewals=1,
        fine_per_day_cents=1000,
        fine_multiplier=2,
        fine_grace_days=1,
        fine_cap_cents=50000,
    )
    due_at = date(2026, 12, 20)
    loan = Loan.objects.create(
        item=item,
        patron=patron,
        checked_out_at=timezone.make_aware(datetime(2026, 12, 13, 9, 0)),
        due_at=due_at,
    )
    return staff, patron, bib, item, policy, loan


@pytest.mark.django_db
def test_on_time_return_available_no_fine_and_anonymized_for_non_opt_in():
    staff, patron, bib, item, policy, loan = make_env(opt_in=False)
    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
    result = checkin_item(item_id=item.id, actor=staff, idempotency_key="r1", now=now)
    assert isinstance(result, CheckinResult)
    assert result.fine is None
    loan.refresh_from_db()
    item.refresh_from_db()
    assert loan.returned_at == now
    assert loan.patron is None
    assert loan.item_id == item.id
    assert item.status == "available"
    assert Fine.objects.count() == 0
    entry = AuditLog.objects.get(action="loan.checkin")
    assert entry.metadata == {"fine_cents": 0}


@pytest.mark.django_db
def test_opt_in_patron_keeps_history_link():
    staff, patron, bib, item, policy, loan = make_env(opt_in=True)
    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
    checkin_item(item_id=item.id, actor=staff, idempotency_key="r1", now=now)
    loan.refresh_from_db()
    assert loan.patron == patron


@pytest.mark.django_db
def test_late_return_creates_fine_and_keeps_link_while_unpaid():
    staff, patron, bib, item, policy, loan = make_env(opt_in=False)
    now = timezone.make_aware(datetime(2026, 12, 23, 10, 0))  # 3 days late
    result = checkin_item(item_id=item.id, actor=staff, idempotency_key="r1", now=now)
    # grace 1 => 2 chargeable * 1000 * 2 = 4000
    assert result.fine is not None
    assert result.fine.amount_cents == 4000
    assert result.fine.reason == "late"
    assert result.fine.paid_at is None
    loan.refresh_from_db()
    assert loan.patron == patron
    item.refresh_from_db()
    assert item.status == "available"
    assert AuditLog.objects.get(action="loan.checkin").metadata["fine_cents"] == 4000


@pytest.mark.django_db
def test_checkin_assigns_next_pending_hold_to_shelf():
    staff, patron, bib, item, policy, loan = make_env()
    other = User.objects.create_user("M002", email="m2@example.id", password="x")
    p2 = Patron.objects.create(
        user=other, member_no="M002", full_name="Dua", email="m2@example.id",
        category="general", membership_expires_at=date(2027, 12, 31),
    )
    hold = Hold.objects.create(bib=bib, patron=p2, status="pending", position=1)
    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
    with override_settings(HOLD_SHELF_DAYS=3):
        checkin_item(item_id=item.id, actor=staff, idempotency_key="r1", now=now)
    hold.refresh_from_db()
    item.refresh_from_db()
    assert hold.status == "ready"
    assert hold.pickup_item == item
    assert hold.expires_at == timezone.localdate(now) + timedelta(days=3)
    assert item.status == "on_hold_shelf"


@pytest.mark.django_db
def test_duplicate_checkin_returns_same_loan_and_does_not_change_reloaned_item():
    staff, patron, bib, item, policy, loan = make_env(opt_in=True)
    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
    first = checkin_item(item_id=item.id, actor=staff, idempotency_key="r1", now=now)
    item.refresh_from_db()
    item.status = "available"
    item.save()
    second_loan = Loan.objects.create(
        item=item, patron=patron, checked_out_at=now, due_at=date(2026, 12, 25)
    )
    item.status = "on_loan"
    item.save()
    second = checkin_item(item_id=item.id, actor=staff, idempotency_key="r1", now=now)
    assert second.loan.pk == first.loan.pk == loan.pk
    second_loan.refresh_from_db()
    assert second_loan.returned_at is None
    item.refresh_from_db()
    assert item.status == "on_loan"
    assert Fine.objects.count() == 0


@pytest.mark.django_db
def test_checkin_without_open_loan_raises():
    staff, patron, bib, item, policy, loan = make_env()
    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
    checkin_item(item_id=item.id, actor=staff, idempotency_key="r1", now=now)
    with pytest.raises(CirculationError) as exc:
        checkin_item(item_id=item.id, actor=staff, idempotency_key="r2", now=now)
    assert exc.value.code == "no_open_loan"


@pytest.mark.django_db
def test_checkin_view_permission_and_success(client):
    staff, patron, bib, item, policy, loan = make_env()
    client.force_login(staff)
    assert client.get("/staf/sirkulasi/kembali/").status_code == 403
    staff.user_permissions.add(Permission.objects.get(codename="change_loan"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.get("/staf/sirkulasi/kembali/")
    assert response.status_code == 200
    assert b'data-testid="checkin-barcode-input"' in response.content
    response = client.post(
        "/staf/sirkulasi/kembali/",
        {"barcode": "BC-001", "idempotency_key": "view-return-key"},
    )
    assert response.status_code == 200
    loan.refresh_from_db()
    assert loan.returned_at is not None
    assert loan.return_idempotency_key == "view-return-key"


@pytest.mark.django_db
def test_checkin_idempotency_rejects_payload_mismatch_and_empty_key():
    staff, patron, bib, item, policy, loan = make_env(opt_in=True)
    other_item = Item.objects.create(bib=bib, barcode="BC-002", status="on_loan")
    with pytest.raises(CirculationError) as exc:
        checkin_item(item_id=item.id, actor=staff, idempotency_key="")
    assert exc.value.code == "idempotency_key_required"

    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
    result = checkin_item(item_id=item.id, actor=staff, idempotency_key="same", now=now)
    with pytest.raises(CirculationError) as exc:
        checkin_item(item_id=other_item.id, actor=staff, idempotency_key="same", now=now)
    assert exc.value.code == "idempotency_conflict"
    again = checkin_item(item_id=item.id, actor=staff, idempotency_key="same", now=now)
    assert again.loan.pk == result.loan.pk


@pytest.mark.django_db(transaction=True)
def test_checkin_concurrent_same_idempotency_key_returns_same_loan():
    from concurrent.futures import ThreadPoolExecutor

    from django.db import close_old_connections

    staff, patron, bib, item, policy, loan = make_env(opt_in=True)
    now = timezone.make_aware(datetime(2026, 12, 23, 10, 0))

    def do_checkin(_):
        close_old_connections()
        try:
            return checkin_item(
                item_id=item.id, actor=staff, idempotency_key="concurrent-return", now=now
            ).loan.pk
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(do_checkin, range(2)))
    assert results[0] == results[1]
    assert Loan.objects.filter(return_idempotency_key="concurrent-return").count() == 1
    assert Fine.objects.filter(loan=loan).count() == 1


@pytest.mark.django_db
def test_checkin_view_formats_rupiah_correctly(client):
    staff, patron, bib, item, policy, loan = make_env()
    today = timezone.localdate()
    loan.due_at = today - timedelta(days=3)
    loan.save()
    staff.user_permissions.add(Permission.objects.get(codename="change_loan"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.post(
        "/staf/sirkulasi/kembali/",
        {"barcode": "BC-001", "idempotency_key": "view-fine-key"},
    )
    assert response.status_code == 200
    content = response.content.decode()
    assert "Rp 40" in content
    assert "Rp 4000" not in content
    assert "Rp 4.000" not in content


@pytest.mark.django_db
def test_late_return_also_audits_fine_create():
    staff, patron, bib, item, policy, loan = make_env(opt_in=False)
    now = timezone.make_aware(datetime(2026, 12, 23, 10, 0))  # 3 days late
    result = checkin_item(item_id=item.id, actor=staff, idempotency_key="r1", now=now)
    assert result.fine.reason == "late"
    entry = AuditLog.objects.get(action="fine.create")
    assert entry.entity_id == str(result.fine.pk)
    assert entry.metadata == {
        "reason": "late",
        "amount_cents": 4000,
        "loan_id": loan.pk,
        "member_no": "M001",
    }


@pytest.mark.django_db
def test_checkin_lost_uses_item_price_skips_hold_and_keeps_link_while_unpaid():
    staff, patron, bib, item, policy, loan = make_env(opt_in=False)
    item.replacement_price_cents = 75000
    item.save()
    policy.replacement_price_cents = 50000
    policy.save()
    other = User.objects.create_user("M002", email="m2@example.id", password="x")
    p2 = Patron.objects.create(
        user=other, member_no="M002", full_name="Dua", email="m2@example.id",
        category="general", membership_expires_at=date(2027, 12, 31),
    )
    hold = Hold.objects.create(bib=bib, patron=p2, status="pending", position=1)
    # Tanggal kembali juga lewat jatuh tempo: untuk koleksi hilang hanya denda pengganti yang dibuat.
    now = timezone.make_aware(datetime(2026, 12, 23, 10, 0))
    result = checkin_item(
        item_id=item.id, actor=staff, idempotency_key="lost-1", condition="lost", now=now
    )
    assert result.fine is not None
    assert result.fine.reason == "lost"
    assert result.fine.amount_cents == 75000
    assert result.fine.loan_id == loan.pk
    loan.refresh_from_db()
    item.refresh_from_db()
    hold.refresh_from_db()
    assert loan.returned_at == now
    assert loan.patron == patron  # denda belum lunas -> tautan anggota dipertahankan
    assert item.status == "lost"
    assert hold.status == "pending"  # tidak ada reservasi berikutnya yang ditempatkan
    assert Fine.objects.count() == 1
    entry = AuditLog.objects.get(action="fine.create")
    assert entry.metadata == {
        "reason": "lost",
        "amount_cents": 75000,
        "loan_id": loan.pk,
        "member_no": "M001",
    }
    check = AuditLog.objects.get(action="loan.checkin")
    assert check.metadata["fine_cents"] == 75000


@pytest.mark.django_db
def test_checkin_damaged_falls_back_to_policy_price():
    staff, patron, bib, item, policy, loan = make_env(opt_in=False)
    policy.replacement_price_cents = 60000
    policy.save()
    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
    result = checkin_item(
        item_id=item.id, actor=staff, idempotency_key="dmg-1", condition="damaged", now=now
    )
    assert result.fine is not None
    assert result.fine.reason == "damaged"
    assert result.fine.amount_cents == 60000
    item.refresh_from_db()
    loan.refresh_from_db()
    assert item.status == "damaged"
    assert loan.patron == patron


@pytest.mark.django_db
def test_checkin_lost_zero_price_skips_fine_and_anonymizes():
    staff, patron, bib, item, policy, loan = make_env(opt_in=False)
    # Harga item NULL -> pakai default policy yang juga 0 -> tidak ada denda dibuat.
    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
    result = checkin_item(
        item_id=item.id, actor=staff, idempotency_key="lost-zero", condition="lost", now=now
    )
    assert result.fine is None
    item.refresh_from_db()
    loan.refresh_from_db()
    assert item.status == "lost"
    assert loan.patron is None  # tidak ada denda -> anggota non opt-in dianonimkan
    assert Fine.objects.count() == 0
    assert not AuditLog.objects.filter(action="fine.create").exists()


@pytest.mark.django_db
def test_checkin_invalid_condition_raises_and_keeps_loan_open():
    staff, patron, bib, item, policy, loan = make_env(opt_in=True)
    now = timezone.make_aware(datetime(2026, 12, 18, 10, 0))
    with pytest.raises(CirculationError) as exc:
        checkin_item(
            item_id=item.id, actor=staff, idempotency_key="bad-cond",
            condition="broken", now=now,
        )
    assert exc.value.code == "invalid_condition"
    loan.refresh_from_db()
    item.refresh_from_db()
    assert loan.returned_at is None
    assert item.status == "on_loan"


@pytest.mark.django_db
def test_checkin_view_condition_select_and_lost_return(client):
    staff, patron, bib, item, policy, loan = make_env(opt_in=False)
    item.replacement_price_cents = 50000
    item.save()
    staff.user_permissions.add(Permission.objects.get(codename="change_loan"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.get("/staf/sirkulasi/kembali/")
    assert response.status_code == 200
    assert b'data-testid="checkin-condition-select"' in response.content
    response = client.post(
        "/staf/sirkulasi/kembali/",
        {
            "barcode": "BC-001",
            "idempotency_key": "view-lost-key",
            "return_condition": "lost",
        },
    )
    assert response.status_code == 200
    item.refresh_from_db()
    assert item.status == "lost"
    fine = Fine.objects.get(loan=loan)
    assert fine.reason == "lost"
    assert fine.amount_cents == 50000
    assert "Rp 500" in response.content.decode()


@pytest.mark.django_db
def test_checkin_view_rejects_invalid_condition(client):
    staff, patron, bib, item, policy, loan = make_env()
    staff.user_permissions.add(Permission.objects.get(codename="change_loan"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.post(
        "/staf/sirkulasi/kembali/",
        {
            "barcode": "BC-001",
            "idempotency_key": "view-bad-cond",
            "return_condition": "rusak-berat",
        },
    )
    assert response.status_code == 200
    assert "Kondisi pengembalian tidak valid." in response.content.decode()
    loan.refresh_from_db()
    assert loan.returned_at is None

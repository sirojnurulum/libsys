from datetime import date

import pytest
from django.contrib.auth.models import Permission, User

from catalog.models import BibliographicRecord, Item
from circulation.models import Fine, LoanPolicy
from circulation.services import CirculationError, assess_manual_fine
from core.models import AuditLog
from patrons.models import Patron


def make_env():
    # Siapkan staf, anggota, serta kebijakan minimum untuk pengujian denda manual.
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    user = User.objects.create_user("M001", email="m1@example.id", password="x")
    patron = Patron.objects.create(
        user=user,
        member_no="M001",
        full_name="Siti",
        email="m1@example.id",
        category="general",
        membership_expires_at=date(2027, 12, 31),
    )
    bib = BibliographicRecord.objects.create(title="Buku Uji")
    Item.objects.create(bib=bib, barcode="BC-001")
    LoanPolicy.objects.create(
        patron_category="general",
        item_type="book",
        loan_days=7,
        renewal_days=3,
        max_items=3,
    )
    return staff, patron


@pytest.mark.django_db
def test_assess_manual_fine_creates_fine_and_audit():
    staff, patron = make_env()
    fine = assess_manual_fine(patron_id=patron.id, amount_cents=15000, actor=staff)
    assert fine.patron == patron
    assert fine.loan_id is None
    assert fine.reason == "manual"
    assert fine.amount_cents == 15000
    assert fine.assessed_at is not None
    assert fine.paid_at is None
    entry = AuditLog.objects.get(action="fine.create")
    assert entry.entity_id == str(fine.pk)
    assert entry.metadata == {
        "reason": "manual",
        "amount_cents": 15000,
        "loan_id": None,
        "member_no": "M001",
    }


@pytest.mark.django_db
def test_assess_manual_fine_rejects_invalid_amount_and_missing_patron():
    staff, patron = make_env()
    for bad_amount in (0, -5000, "abc", None, True):
        with pytest.raises(CirculationError) as exc:
            assess_manual_fine(patron_id=patron.id, amount_cents=bad_amount, actor=staff)
        assert exc.value.code == "invalid_fine_amount"
    with pytest.raises(CirculationError) as exc:
        assess_manual_fine(patron_id=999999, amount_cents=5000, actor=staff)
    assert exc.value.code == "patron_not_found"
    assert Fine.objects.count() == 0
    assert not AuditLog.objects.filter(action="fine.create").exists()


@pytest.mark.django_db
def test_manual_fine_view_permission_and_success(client):
    staff, patron = make_env()
    client.force_login(staff)
    url = "/staf/anggota/M001/denda/tambah/"
    response = client.post(url, {"amount_rupiah": "15000"})
    assert response.status_code == 403
    assert Fine.objects.count() == 0

    staff.user_permissions.add(Permission.objects.get(codename="change_fine"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.post(url, {"amount_rupiah": "15000"})
    assert response.status_code == 302
    assert response.url == "/staf/anggota/M001/"
    fine = Fine.objects.get()
    assert fine.amount_cents == 1500000  # rupiah bulat dikonversi ke sen
    assert fine.reason == "manual"
    entry = AuditLog.objects.get(action="fine.create")
    assert entry.entity_id == str(fine.pk)
    assert entry.metadata["reason"] == "manual"
    assert entry.metadata["amount_cents"] == 1500000
    assert entry.metadata["member_no"] == "M001"


@pytest.mark.django_db
def test_manual_fine_view_invalid_amount_shows_error(client):
    staff, patron = make_env()
    staff.user_permissions.add(Permission.objects.get(codename="change_fine"))
    staff.user_permissions.add(Permission.objects.get(codename="view_patron"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    url = "/staf/anggota/M001/denda/tambah/"
    for bad in ("0", "-5", "abc", ""):
        response = client.post(url, {"amount_rupiah": bad}, follow=True)
        assert response.status_code == 200
        assert "Nominal denda tidak valid." in response.content.decode()
    assert Fine.objects.count() == 0
    # Metode GET tidak diizinkan untuk aksi tambah denda.
    assert client.get(url).status_code == 405
    # Anggota tidak dikenal -> 404.
    assert client.post("/staf/anggota/TIDAKADA/denda/tambah/", {"amount_rupiah": "1000"}).status_code == 404


@pytest.mark.django_db
def test_patron_detail_shows_manual_fine_form(client):
    staff, patron = make_env()
    staff.user_permissions.add(Permission.objects.get(codename="view_patron"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.get("/staf/anggota/M001/")
    assert response.status_code == 200
    content = response.content.decode()
    assert 'data-testid="manual-fine-amount-input"' in content
    assert 'data-testid="manual-fine-submit-button"' in content
    assert "/staf/anggota/M001/denda/tambah/" in content
import pytest
from django.contrib.auth.models import Permission, User

from circulation.forms import FinePolicyForm
from circulation.models import LoanPolicy
from core.models import AuditLog


def staff_with_perm():
    user = User.objects.create_user("staf", password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="can_adjust_fines"))
    return User.objects.get(pk=user.pk)


def payload(**overrides):
    data = {
        "patron_category": "general",
        "item_type": "book",
        "loan_days": 7,
        "renewal_days": 3,
        "max_items": 3,
        "max_renewals": 1,
        "fine_per_day_rupiah": 1000,
        "fine_multiplier": 2,
        "fine_grace_days": 1,
        "fine_cap_rupiah": 50000,
        "block_fine_threshold_rupiah": 25000,
        "block_overdue_count": 2,
        "replacement_price_rupiah": 100000,
    }
    data.update(overrides)
    return data


@pytest.mark.django_db
def test_fine_policy_form_converts_rupiah_to_cents_and_update():
    form = FinePolicyForm(payload())
    assert form.is_valid(), form.errors
    policy = form.save()
    assert policy.fine_per_day_cents == 100000
    assert policy.fine_multiplier == 2
    assert policy.fine_grace_days == 1
    assert policy.fine_cap_cents == 5000000
    assert policy.block_fine_threshold_cents == 2500000
    assert policy.replacement_price_cents == 10000000
    initial_form = FinePolicyForm(instance=policy)
    assert initial_form["fine_per_day_rupiah"].value() == 1000
    assert initial_form["fine_cap_rupiah"].value() == 50000


@pytest.mark.django_db
def test_fine_policy_form_rejects_invalid_and_duplicates():
    form = FinePolicyForm(payload(fine_multiplier=0))
    assert not form.is_valid()
    assert "fine_multiplier" in form.errors
    assert not FinePolicyForm(payload(loan_days=0)).is_valid()
    assert not FinePolicyForm(payload(max_items=0)).is_valid()
    FinePolicyForm(payload()).save()
    duplicate = FinePolicyForm(payload())
    assert not duplicate.is_valid()
    assert duplicate.errors


@pytest.mark.django_db
def test_fine_policy_list_and_create_view(client):
    staff = staff_with_perm()
    client.force_login(staff)
    response = client.get("/staf/pengaturan-denda/")
    assert response.status_code == 200
    assert b"Tambah kebijakan" in response.content
    response = client.post("/staf/pengaturan-denda/baru/", payload())
    assert response.status_code == 302
    policy = LoanPolicy.objects.get(patron_category="general", item_type="book")
    assert policy.fine_per_day_cents == 100000
    entry = AuditLog.objects.get(action="loanpolicy.create")
    assert entry.entity_id == str(policy.pk)


@pytest.mark.django_db
def test_fine_policy_list_shows_rupiah_and_update_audit(client):
    staff = staff_with_perm()
    policy = LoanPolicy.objects.create(
        patron_category="general", item_type="book", loan_days=7, renewal_days=3,
        max_items=3, fine_per_day_cents=100000,
    )
    client.force_login(staff)
    response = client.get("/staf/pengaturan-denda/")
    assert b"Rp 1.000" in response.content
    assert b"fine-daily-rate-input" in client.get(f"/staf/pengaturan-denda/{policy.pk}/ubah/").content
    response = client.post(
        f"/staf/pengaturan-denda/{policy.pk}/ubah/",
        payload(fine_per_day_rupiah=2000, max_items=4),
    )
    assert response.status_code == 302
    policy.refresh_from_db()
    assert policy.fine_per_day_cents == 200000
    entry = AuditLog.objects.get(action="loanpolicy.update")
    assert "fine_per_day_rupiah" in entry.metadata["changed"]
    assert "max_items" in entry.metadata["changed"]


@pytest.mark.django_db
def test_fine_policy_views_forbid_staff_without_permission(client):
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    client.force_login(staff)
    policy = LoanPolicy.objects.create(
        patron_category="general", item_type="book", loan_days=7, renewal_days=3, max_items=3
    )
    assert client.get("/staf/pengaturan-denda/").status_code == 403
    assert client.post("/staf/pengaturan-denda/baru/", payload()).status_code == 403
    assert client.get(f"/staf/pengaturan-denda/{policy.pk}/ubah/").status_code == 403
    assert LoanPolicy.objects.count() == 1

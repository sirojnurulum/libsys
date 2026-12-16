from datetime import date

import pytest
from django.contrib.auth.models import Permission, User

from core.models import AuditLog
from patrons.models import Patron, PatronRestriction
from patrons.services import PatronError, register_patron


@pytest.mark.django_db
def test_register_patron_creates_login_and_audit():
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    patron = register_patron(
        member_no="M001",
        full_name="Siti",
        email="siti@example.id",
        phone="0812",
        category="general",
        membership_expires_at=date(2027, 12, 31),
        actor=staff,
        initial_password="rahasia123",
    )
    assert patron.user.username == "M001"
    assert patron.user.check_password("rahasia123")
    assert patron.user.is_staff is False
    assert AuditLog.objects.filter(action="patron.register", entity_id=str(patron.pk)).exists()


@pytest.mark.django_db
def test_register_duplicate_member_no_raises():
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    kwargs = dict(
        member_no="M001",
        full_name="Siti",
        email="siti@example.id",
        phone="0812",
        category="general",
        membership_expires_at=date(2027, 12, 31),
        actor=staff,
        initial_password="rahasia123",
    )
    register_patron(**kwargs)
    with pytest.raises(PatronError) as exc:
        register_patron(**{**kwargs, "email": "other@example.id"})
    assert exc.value.code == "duplicate_member_no"


@pytest.mark.django_db
def test_register_duplicate_email_case_insensitive():
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    kwargs = dict(
        member_no="M001",
        full_name="Siti",
        email="siti@example.id",
        phone="0812",
        category="general",
        membership_expires_at=date(2027, 12, 31),
        actor=staff,
        initial_password="rahasia123",
    )
    register_patron(**kwargs)
    with pytest.raises(PatronError) as exc:
        register_patron(**{**kwargs, "member_no": "M002", "email": "SITI@example.id"})
    assert exc.value.code == "duplicate_email"


@pytest.mark.django_db
def test_has_active_restriction_windows():
    user = User.objects.create_user("M001", password="x")
    patron = Patron.objects.create(
        user=user,
        member_no="M001",
        full_name="Siti",
        email="siti@example.id",
        category="general",
        membership_expires_at=date(2027, 12, 31),
    )
    today = date(2026, 12, 16)
    assert patron.has_active_restriction(today) is False
    active = PatronRestriction.objects.create(patron=patron, reason="rusak", expires_at=date(2026, 12, 20))
    assert patron.has_active_restriction(today) is True
    assert patron.has_active_restriction(date(2026, 12, 20)) is True
    assert patron.has_active_restriction(date(2026, 12, 21)) is False
    active.revoked_at = None
    revoked = PatronRestriction.objects.create(patron=patron, reason="cabut")
    revoked.revoked_at = __import__("django.utils.timezone", fromlist=["now"]).now()
    revoked.save()
    assert PatronRestriction.objects.filter(patron=patron, revoked_at__isnull=True).count() == 1


@pytest.mark.django_db
def test_staff_register_view_requires_permission_and_creates_patron(client):
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    client.force_login(staff)
    response = client.get("/staf/anggota/daftar/")
    assert response.status_code == 403
    staff.user_permissions.add(Permission.objects.get(codename="add_patron"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    response = client.get("/staf/anggota/daftar/")
    assert response.status_code == 200
    assert b"data-testid=\"patron-member-no-input\"" in response.content
    response = client.post(
        "/staf/anggota/daftar/",
        {
            "member_no": "M100",
            "full_name": "Andi",
            "email": "andi@example.id",
            "phone": "0813",
            "category": "student",
            "membership_expires_at": "2027-12-31",
            "initial_password": "sandi12345",
        },
    )
    assert response.status_code == 302
    assert Patron.objects.filter(member_no="M100").exists()


@pytest.mark.django_db
def test_member_login_with_member_no_and_email(client):
    user = User.objects.create_user("M001", email="siti@example.id", password="rahasia123")
    Patron.objects.create(
        user=user,
        member_no="M001",
        full_name="Siti",
        email="siti@example.id",
        category="general",
        membership_expires_at=date(2027, 12, 31),
    )
    for identifier in ("M001", "siti@example.id"):
        client.logout()
        response = client.post("/masuk/", {"username": identifier, "password": "rahasia123"})
        assert response.status_code == 302
        assert "_auth_user_id" in client.session
    client.logout()
    response = client.post("/masuk/", {"username": "M001", "password": "salah"})
    assert response.status_code == 200
    assert "_auth_user_id" not in client.session

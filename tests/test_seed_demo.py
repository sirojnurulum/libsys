from io import StringIO

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import CommandError, call_command
from django.test import override_settings

from catalog.models import BibliographicRecord, Item
from circulation.models import LoanPolicy
from patrons.models import Patron


@pytest.mark.django_db
def test_seed_demo_is_idempotent_and_creates_demo_data(monkeypatch):
    monkeypatch.setenv("LIBSYS_SEED_ADMIN_PASSWORD", "admin-test-pass")
    monkeypatch.setenv("LIBSYS_SEED_PATRON_PASSWORD", "patron-test-pass")
    out = StringIO()
    call_command("seed_demo", "--force", stdout=out)
    first = {
        "users": User.objects.count(),
        "groups": Group.objects.count(),
        "patrons": Patron.objects.count(),
        "bibs": BibliographicRecord.objects.count(),
        "items": Item.objects.count(),
        "policies": LoanPolicy.objects.count(),
    }
    assert first["users"] >= 3  # admin + 2 patrons
    assert first["groups"] >= 4
    assert first["patrons"] == 2
    assert first["bibs"] == 3
    assert first["items"] >= 3
    assert first["policies"] >= 1
    admin = User.objects.get(username="admin")
    assert admin.is_staff and admin.is_superuser
    assert admin.check_password("admin-test-pass")
    assert User.objects.get(username="DEMO-001").check_password("patron-test-pass")
    assert "admin-test-pass" not in out.getvalue()
    assert "patron-test-pass" not in out.getvalue()
    assert LoanPolicy.objects.filter(patron_category="general", item_type="book").exists()
    assert Item.objects.filter(barcode="DEMO-001").exists()

    call_command("seed_demo", "--force", stdout=out)
    second = {
        "users": User.objects.count(),
        "groups": Group.objects.count(),
        "patrons": Patron.objects.count(),
        "bibs": BibliographicRecord.objects.count(),
        "items": Item.objects.count(),
        "policies": LoanPolicy.objects.count(),
    }
    assert second == first
    assert "Selesai" in out.getvalue() or "demo" in out.getvalue().lower()


@pytest.mark.django_db
@override_settings(DEBUG=False)
def test_seed_demo_refuses_non_debug_without_force():
    with pytest.raises(CommandError):
        call_command("seed_demo")
    out = StringIO()
    call_command("seed_demo", "--force", stdout=out)
    assert User.objects.filter(username="admin").exists()
    assert "admin12345" not in out.getvalue()
    assert "rahasia123" not in out.getvalue()


@pytest.mark.django_db
def test_seed_demo_does_not_change_existing_admin_password(monkeypatch):
    monkeypatch.delenv("LIBSYS_SEED_ADMIN_PASSWORD", raising=False)
    existing = User.objects.create_user(
        "admin", password="existing-secret", is_staff=True, is_superuser=True
    )
    out = StringIO()
    call_command("seed_demo", "--force", stdout=out)
    existing.refresh_from_db()
    assert existing.check_password("existing-secret")
    assert "password" not in out.getvalue().lower()
    assert "admin" not in out.getvalue().lower() or "sudah" in out.getvalue().lower()

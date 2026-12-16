from datetime import date

import pytest
from django.contrib.auth.models import Permission, User

from catalog.models import BibliographicRecord, Item
from core.qr import svg_for
from patrons.models import Patron


def make_patron():
    user = User.objects.create_user("M001", email="m1@example.id", password="x")
    return Patron.objects.create(
        user=user,
        member_no="M001",
        full_name="Siti",
        email="m1@example.id",
        category="general",
        membership_expires_at=date(2027, 12, 31),
    )


def test_svg_for_returns_svg_bytes():
    data = svg_for("M001")
    assert isinstance(data, bytes)
    assert data.startswith(b"<svg")
    assert b"</svg>" in data


@pytest.mark.django_db
def test_patron_card_and_qr_require_permission(client):
    patron = make_patron()
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    client.force_login(staff)
    assert client.get("/staf/anggota/M001/kartu/").status_code == 403
    assert client.get("/staf/anggota/M001/qr.svg").status_code == 403

    staff.user_permissions.add(Permission.objects.get(codename="view_patron"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    card = client.get("/staf/anggota/M001/kartu/")
    assert card.status_code == 200
    assert b"M001" in card.content
    assert b"Siti" in card.content
    assert b'data-testid="patron-qr-image"' in card.content
    assert b'data-testid="patron-card"' in card.content

    qr = client.get("/staf/anggota/M001/qr.svg")
    assert qr.status_code == 200
    assert qr["Content-Type"].startswith("image/svg+xml")
    assert qr.content.startswith(b"<svg")

    detail = client.get(f"/staf/anggota/{patron.member_no}/")
    assert b'data-testid="patron-card-link"' in detail.content
    assert client.get("/staf/anggota/NOPE/qr.svg").status_code == 404


@pytest.mark.django_db
def test_item_label_and_qr_require_permission(client):
    bib = BibliographicRecord.objects.create(title="Buku Label")
    item = Item.objects.create(bib=bib, barcode="BC-LABEL", location_code="RAK-9")
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    client.force_login(staff)
    assert client.get(f"/staf/katalog/eksemplar/{item.pk}/label/").status_code == 403
    assert client.get(f"/staf/katalog/eksemplar/{item.pk}/qr.svg").status_code == 403

    staff.user_permissions.add(Permission.objects.get(codename="view_item"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    label = client.get(f"/staf/katalog/eksemplar/{item.pk}/label/")
    assert label.status_code == 200
    assert b"BC-LABEL" in label.content
    assert b"Buku Label" in label.content
    assert b'data-testid="item-qr-image"' in label.content
    qr = client.get(f"/staf/katalog/eksemplar/{item.pk}/qr.svg")
    assert qr.status_code == 200
    assert qr["Content-Type"].startswith("image/svg+xml")
    assert qr.content.startswith(b"<svg")
    assert client.get("/staf/katalog/eksemplar/999999/qr.svg").status_code == 404

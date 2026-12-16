import pytest
from django.contrib.auth.models import Permission, User

from circulation.models import Holiday
from core.models import AuditLog


def staff_with_perm(username="staf_izin"):
    # Staf dengan izin can_adjust_fines untuk mengelola kalender hari libur.
    user = User.objects.create_user(username, password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="can_adjust_fines"))
    return User.objects.get(pk=user.pk)


@pytest.mark.django_db
def test_holiday_list_permission_and_content(client):
    staff = User.objects.create_user("staf", password="x", is_staff=True)
    client.force_login(staff)
    url = "/staf/hari-libur/"
    assert client.get(url).status_code == 403
    assert client.post(url, {"date": "2026-12-25", "name": "Natal"}).status_code == 403
    assert Holiday.objects.count() == 0

    Holiday.objects.create(date="2026-12-25", name="Natal")
    permitted = staff_with_perm()
    client.force_login(permitted)
    response = client.get(url)
    assert response.status_code == 200
    content = response.content.decode()
    assert "Natal" in content
    assert "25" in content
    assert 'data-testid="holiday-date-input"' in content
    assert 'data-testid="holiday-name-input"' in content
    assert 'data-testid="holiday-submit-button"' in content
    assert 'data-testid="holiday-delete-button"' in content


@pytest.mark.django_db
def test_holiday_create_and_audit(client):
    staff = staff_with_perm()
    client.force_login(staff)
    response = client.post(
        "/staf/hari-libur/", {"date": "2026-12-25", "name": "Natal"}
    )
    assert response.status_code == 302
    assert response.url == "/staf/hari-libur/"
    holiday = Holiday.objects.get(date="2026-12-25")
    assert holiday.name == "Natal"
    entry = AuditLog.objects.get(action="holiday.create")
    assert entry.entity_id == str(holiday.pk)
    assert entry.actor == staff
    assert entry.metadata == {"date": "2026-12-25", "name": "Natal"}


@pytest.mark.django_db
def test_holiday_create_validation_errors_in_indonesian(client):
    staff = staff_with_perm()
    client.force_login(staff)
    Holiday.objects.create(date="2026-12-25", name="Natal")
    # Nama kosong
    response = client.post("/staf/hari-libur/", {"date": "2027-01-01", "name": "  "})
    assert response.status_code == 200
    assert "Nama hari libur wajib diisi." in response.content.decode()
    # Tanggal duplikat
    response = client.post("/staf/hari-libur/", {"date": "2026-12-25", "name": "Lagi"})
    assert response.status_code == 200
    assert "Tanggal libur ini sudah ada." in response.content.decode()
    # Format tanggal tidak valid
    response = client.post("/staf/hari-libur/", {"date": "bukan-tanggal", "name": "X"})
    assert response.status_code == 200
    assert "Format tanggal tidak valid." in response.content.decode()
    assert Holiday.objects.count() == 1
    assert not AuditLog.objects.filter(action="holiday.create").exists()


@pytest.mark.django_db
def test_holiday_delete_permission_audit_and_method(client):
    holiday = Holiday.objects.create(date="2026-12-25", name="Natal")
    url = f"/staf/hari-libur/{holiday.pk}/hapus/"
    plain = User.objects.create_user("staf", password="x", is_staff=True)
    client.force_login(plain)
    assert client.post(url).status_code == 403
    assert Holiday.objects.filter(pk=holiday.pk).exists()

    staff = staff_with_perm("staf_izin_delete")
    client.force_login(staff)
    assert client.get(url).status_code == 405
    response = client.post(url)
    assert response.status_code == 302
    assert response.url == "/staf/hari-libur/"
    assert not Holiday.objects.filter(pk=holiday.pk).exists()
    entry = AuditLog.objects.get(action="holiday.delete")
    assert entry.entity_id == str(holiday.pk)
    assert entry.actor == staff
    assert entry.metadata == {"date": "2026-12-25", "name": "Natal"}
    assert client.post("/staf/hari-libur/999999/hapus/").status_code == 404


@pytest.mark.django_db
def test_holiday_nav_link_requires_permission(client):
    url = "/staf/"
    plain = User.objects.create_user("biasa", password="x", is_staff=True)
    client.force_login(plain)
    response = client.get(url)
    assert response.status_code == 200
    assert 'data-testid="staff-nav-holidays"' not in response.content.decode()

    staff = staff_with_perm("staf_izin_nav")
    client.force_login(staff)
    response = client.get(url)
    content = response.content.decode()
    assert 'data-testid="staff-nav-holidays"' in content
    assert "/staf/hari-libur/" in content
import pytest
from django.contrib.auth.models import Group, User
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse

from core.audit import log_action
from core.decorators import staff_permission_required, staff_required
from core.roles import ensure_roles


@pytest.mark.django_db
def test_log_action_records_entity_and_metadata():
    actor = User.objects.create_user("staff", password="x")
    target = User.objects.create_user("target", password="x")
    entry = log_action(actor=actor, action="user.update", entity=target, metadata={"field": "email"})
    assert entry.actor == actor
    assert entry.action == "user.update"
    assert entry.entity_type == "auth.user"
    assert entry.entity_id == str(target.pk)
    assert entry.metadata == {"field": "email"}


@pytest.mark.django_db
def test_ensure_roles_is_idempotent_and_maps_admin():
    ensure_roles()
    ensure_roles()
    assert Group.objects.filter(name="Admin").count() == 1
    admin = Group.objects.get(name="Admin")
    assert admin.permissions.count() > 0
    assert Group.objects.filter(name="Pustakawan").exists()
    assert Group.objects.filter(name="Petugas Sirkulasi").exists()
    assert Group.objects.filter(name="Petugas Kiosk").exists()
    assert Group.objects.filter(name="Anggota").exists()


@pytest.mark.django_db
def test_staff_home_redirects_anonymous(client):
    response = client.get("/staf/")
    assert response.status_code == 302
    assert response.url.startswith("/staf/login/")


@pytest.mark.django_db
def test_staff_home_forbids_non_staff(client):
    User.objects.create_user("member", password="x")
    client.login(username="member", password="x")
    response = client.get("/staf/")
    assert response.status_code == 403


@pytest.mark.django_db
def test_staff_home_allows_staff(client):
    User.objects.create_user("staff", password="x", is_staff=True)
    client.login(username="staff", password="x")
    response = client.get("/staf/")
    assert response.status_code == 200


@pytest.mark.django_db
def test_staff_login_view_redirects_to_staff_home(client):
    User.objects.create_user("staff", password="x", is_staff=True)
    response = client.post("/staf/login/", {"username": "staff", "password": "x"})
    assert response.status_code == 302
    assert response.url == "/staf/"


@pytest.mark.django_db
def test_staff_permission_required_denies_without_permission(rf):
    user = User.objects.create_user("staff", password="x", is_staff=True)
    request = rf.get("/staf/")
    request.user = user

    @staff_required
    def plain_view(request):
        return HttpResponse("ok")

    @staff_permission_required("core.view_auditlog")
    def protected_view(request):
        return HttpResponse("ok")

    assert plain_view(request).status_code == 200
    with pytest.raises(PermissionDenied):
        protected_view(request)

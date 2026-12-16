import pytest
from django.contrib.auth.models import Permission, User

from core.audit import log_action
from core.models import AuditLog


# Helper: buat user staf; bila with_permission True tambahkan izin lihat audit log.
def make_staff(username="staf", *, with_permission=False):
    user = User.objects.create_user(username=username, password="rahasia123", is_staff=True)
    if with_permission:
        perm = Permission.objects.get(content_type__app_label="core", codename="view_auditlog")
        user.user_permissions.add(perm)
    return user


@pytest.mark.django_db
def test_audit_log_requires_login_and_permission(client):
    # Anonim diarahkan ke halaman login staf.
    anon = client.get("/staf/audit-log/")
    assert anon.status_code == 302
    assert anon.url.startswith("/staf/login/")

    # Anggota (bukan staf) ditolak 403.
    member = User.objects.create_user(username="member", password="rahasia123")
    client.force_login(member)
    assert client.get("/staf/audit-log/").status_code == 403

    # Staf tanpa izin core.view_auditlog ditolak 403.
    staff_no_perm = make_staff("staf-tanpa-izin", with_permission=False)
    client.force_login(staff_no_perm)
    assert client.get("/staf/audit-log/").status_code == 403


@pytest.mark.django_db
def test_audit_log_lists_entries_for_authorized_staff(client):
    staff = make_staff("staf-audit", with_permission=True)
    target = User.objects.create_user(username="target", password="rahasia123")
    log_action(
        actor=staff,
        action="patron.register",
        entity=target,
        metadata={"field": "email"},
    )
    client.force_login(staff)
    response = client.get("/staf/audit-log/")
    assert response.status_code == 200
    assert b'data-testid="audit-log-table"' in response.content
    assert b'data-testid="audit-log-row"' in response.content
    assert b"patron.register" in response.content
    assert b"staf-audit" in response.content
    assert b"auth.user" in response.content
    assert str(target.pk).encode() in response.content


@pytest.mark.django_db
def test_audit_log_nav_link_gated_by_permission(client):
    # Staf dengan izin melihat tautan navigasi audit log di halaman staf.
    staff = make_staff("staf-nav", with_permission=True)
    client.force_login(staff)
    response = client.get("/staf/")
    assert b'data-testid="staff-nav-audit-log"' in response.content
    assert b"/staf/audit-log/" in response.content

    # Staf tanpa izin tidak melihat tautan tersebut.
    plain = make_staff("staf-plain", with_permission=False)
    client.force_login(plain)
    response = client.get("/staf/")
    assert b'data-testid="staff-nav-audit-log"' not in response.content


@pytest.mark.django_db
def test_audit_log_action_filter(client):
    staff = make_staff("staf-filter", with_permission=True)
    AuditLog.objects.create(actor=staff, action="patron.register", entity_type="patrons.patron", entity_id="1")
    AuditLog.objects.create(actor=staff, action="loan.checkout", entity_type="circulation.loan", entity_id="2")
    AuditLog.objects.create(actor=staff, action="patron.update", entity_type="patrons.patron", entity_id="3")
    client.force_login(staff)

    response = client.get("/staf/audit-log/", {"action": "patron"})
    assert response.status_code == 200
    content = response.content.decode()
    assert "patron.register" in content
    assert "patron.update" in content
    assert "loan.checkout" not in content
    # Input filter mempertahankan nilai yang sedang aktif.
    assert 'data-testid="audit-action-input"' in content
    assert 'data-testid="audit-filter-submit-button"' in content
    assert 'value="patron"' in content


@pytest.mark.django_db
def test_audit_log_metadata_is_escaped_against_xss(client):
    staff = make_staff("staf-xss", with_permission=True)
    AuditLog.objects.create(
        actor=staff,
        action="patron.update",
        entity_type="patrons.patron",
        entity_id="9",
        metadata={"note": "<script>alert(1)</script>", "safe": "ok"},
    )
    client.force_login(staff)
    response = client.get("/staf/audit-log/")
    content = response.content.decode()
    assert "<script>alert(1)</script>" not in content
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in content
    assert "safe" in content


@pytest.mark.django_db
def test_audit_log_limits_to_latest_100_entries(client):
    staff = make_staff("staf-limit", with_permission=True)
    # Buat 105 entri; hanya 100 terbaru yang boleh tampil.
    for i in range(1, 106):
        AuditLog.objects.create(
            actor=staff,
            action="bulk.action",
            entity_type="core.auditlog",
            entity_id=f"ENT-{i:03d}",
        )
    client.force_login(staff)
    response = client.get("/staf/audit-log/")
    assert response.status_code == 200
    assert len(response.context["entries"]) == 100
    content = response.content.decode()
    assert "ENT-105" in content
    assert "ENT-006" in content
    assert "ENT-001" not in content
    assert "ENT-005" not in content
    # Baris tabel yang dirender juga tepat 100.
    assert content.count('data-testid="audit-log-row"') == 100

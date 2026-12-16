from datetime import date, datetime, timedelta

import pytest
from django.contrib.auth.models import Group, User
from django.utils import timezone

from core.models import AuditLog
from core.roles import ensure_roles
from kiosk.models import AgentCommand, KioskSession, Workstation, WorkstationBooking
from kiosk.services import create_workstation, get_active_policy
from patrons.models import Patron


def make_patron(member_no="M001"):
    user = User.objects.create_user(member_no, email=f"{member_no.lower()}@example.id", password="x")
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=f"Anggota {member_no}",
        email=f"{member_no.lower()}@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
    )


def make_staff(username="kiok", role="Petugas Kiosk"):
    ensure_roles()
    staff = User.objects.create_user(username, password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name=role))
    return User.objects.get(pk=staff.pk)


def make_workstation(code="PC-01", location="Lantai 1"):
    staff, _ = User.objects.get_or_create(
        username="pembuat", defaults={"is_staff": True, "password": "x"}
    )
    ws, _ = create_workstation(name=f"PC {code}", code=code, location=location, actor=staff)
    return ws


@pytest.mark.django_db
def test_kiosk_roles_and_permissions(client):
    groups = ensure_roles()
    kiosk_perms = set(
        groups["Petugas Kiosk"].permissions.filter(content_type__app_label="kiosk").values_list(
            "codename", flat=True
        )
    )
    assert {"add_workstation", "change_workstation", "view_workstation"} <= kiosk_perms
    assert {"add_kiosksession", "change_kiosksession", "view_kiosksession"} <= kiosk_perms
    assert "change_kioskpolicy" in kiosk_perms

    no_perm = User.objects.create_user("staf", password="x", is_staff=True)
    client.force_login(no_perm)
    assert client.get("/staf/kiosk/").status_code == 403

    pustakawan = make_staff("pust", "Pustakawan")
    client.force_login(pustakawan)
    assert client.get("/staf/kiosk/").status_code == 200
    assert client.get("/staf/kiosk/pengaturan/").status_code == 403

    petugas = make_staff("petugas")
    client.force_login(petugas)
    dashboard = client.get("/staf/kiosk/")
    assert dashboard.status_code == 200
    assert b'data-testid="staff-nav-kiosk"' in dashboard.content
    assert client.get("/staf/kiosk/pengaturan/").status_code == 200


@pytest.mark.django_db
def test_workstation_create_and_token_reset_views(client):
    petugas = make_staff()
    client.force_login(petugas)
    form_page = client.get("/staf/kiosk/workstation/baru/")
    assert form_page.status_code == 200
    assert b'data-testid="kiosk-new-token"' not in form_page.content

    created = client.post(
        "/staf/kiosk/workstation/baru/",
        {"name": "PC Depan", "code": "PC-UI-1", "location": "Lobi"},
    )
    assert created.status_code == 200
    assert b'data-testid="kiosk-new-token"' in created.content
    ws = Workstation.objects.get(code="PC-UI-1")
    token = ws.agent_token_hash
    assert token and len(token) == 64
    assert b"PC Depan" in created.content

    duplicate = client.post(
        "/staf/kiosk/workstation/baru/",
        {"name": "PC Lain", "code": "PC-UI-1", "location": "Lobi"},
    )
    assert duplicate.status_code == 200
    assert Workstation.objects.filter(code="PC-UI-1").count() == 1

    assert client.get(f"/staf/kiosk/workstation/{ws.pk}/token/").status_code == 405
    reset = client.post(f"/staf/kiosk/workstation/{ws.pk}/token/")
    assert reset.status_code == 200
    assert reset["Cache-Control"] == "no-store, private"
    assert b'data-testid="kiosk-new-token"' in reset.content
    ws.refresh_from_db()
    assert ws.agent_token_hash != token
    assert AuditLog.objects.filter(action="workstation.token_reset", entity_id=str(ws.pk)).exists()


@pytest.mark.django_db
def test_policy_edit_view_updates_and_audits(client):
    petugas = make_staff()
    client.force_login(petugas)
    policy = get_active_policy()
    assert client.get("/staf/kiosk/pengaturan/").status_code == 200
    response = client.post(
        "/staf/kiosk/pengaturan/",
        {
            "default_session_minutes": 45,
            "idle_timeout_minutes": 10,
            "max_daily_minutes_per_patron": 120,
            "browsing_mode": "restricted",
        },
    )
    assert response.status_code == 302
    policy.refresh_from_db()
    assert policy.default_session_minutes == 45
    assert policy.idle_timeout_minutes == 10
    assert policy.max_daily_minutes_per_patron == 120
    assert policy.allow_guest is False
    assert policy.browsing_mode == "restricted"
    assert AuditLog.objects.filter(action="kioskpolicy.update", entity_id=str(policy.pk)).exists()


@pytest.mark.django_db
def test_start_extend_end_session_views_and_validation(client):
    petugas = make_staff()
    client.force_login(petugas)
    ws = make_workstation("PC-S1")
    patron = make_patron("M001")
    policy = get_active_policy()
    policy.max_daily_minutes_per_patron = 180
    policy.save()

    started = client.post(
        f"/staf/kiosk/workstation/{ws.pk}/sesi/mulai/",
        {"member_no": "M001", "duration_minutes": 30},
    )
    assert started.status_code == 302
    session = KioskSession.objects.get(workstation=ws, status="active")
    assert session.patron == patron
    assert (session.ends_at - session.started_at).total_seconds() == 30 * 60
    ws.refresh_from_db()
    assert ws.status == "in_session"
    assert AuditLog.objects.filter(action="session.start").exists()

    duplicate = client.post(f"/staf/kiosk/workstation/{ws.pk}/sesi/mulai/", {"guest_name": "Tamu"})
    assert duplicate.status_code == 302
    assert KioskSession.objects.filter(workstation=ws, status="active").count() == 1

    extended = client.post(f"/staf/kiosk/sesi/{session.pk}/perpanjang/", {"minutes": 15})
    assert extended.status_code == 302
    session.refresh_from_db()
    assert session.extended_minutes == 15
    assert (session.ends_at - session.started_at).total_seconds() == 45 * 60

    ended = client.post(f"/staf/kiosk/sesi/{session.pk}/akhiri/")
    assert ended.status_code == 302
    session.refresh_from_db()
    assert session.status == "ended" and session.ended_at is not None
    ws.refresh_from_db()
    assert ws.status == "online"

    # Guest session works; guest rejected when policy disallows.
    guest = client.post(f"/staf/kiosk/workstation/{ws.pk}/sesi/mulai/", {"guest_name": "Tamu A"})
    assert guest.status_code == 302
    KioskSession.objects.filter(workstation=ws, status="active").update(status="ended", ended_at=timezone.now())
    policy.allow_guest = False
    policy.save()
    rejected = client.post(f"/staf/kiosk/workstation/{ws.pk}/sesi/mulai/", {"guest_name": "Tamu B"})
    assert rejected.status_code == 302
    assert KioskSession.objects.filter(guest_name="Tamu B").count() == 0


@pytest.mark.django_db
def test_session_validation_rules_in_service():
    from kiosk.services import KioskError, end_session, extend_session, start_session

    petugas = make_staff()
    ws = make_workstation("PC-S2")
    patron = make_patron("M002")
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))

    # inactive / expired / restricted patron
    patron.is_active = False
    patron.save()
    with pytest.raises(KioskError) as exc:
        start_session(workstation_id=ws.pk, member_no="M002", actor=petugas, now=now)
    assert exc.value.code == "patron_inactive"
    patron.is_active = True
    patron.membership_expires_at = date(2020, 1, 1)
    patron.save()
    with pytest.raises(KioskError) as exc:
        start_session(workstation_id=ws.pk, member_no="M002", actor=petugas, now=now)
    assert exc.value.code == "patron_expired"
    patron.membership_expires_at = date(2030, 12, 31)
    patron.save()
    from patrons.models import PatronRestriction

    PatronRestriction.objects.create(patron=patron, reason="uji")
    with pytest.raises(KioskError) as exc:
        start_session(workstation_id=ws.pk, member_no="M002", actor=petugas, now=now)
    assert exc.value.code == "patron_restricted"
    PatronRestriction.objects.update(revoked_at=timezone.now())

    # daily quota: policy 10 minutes, request 20 rejected
    policy = get_active_policy()
    policy.max_daily_minutes_per_patron = 10
    policy.allow_guest = True
    policy.save()
    with pytest.raises(KioskError) as exc:
        start_session(workstation_id=ws.pk, member_no="M002", duration_minutes=20, actor=petugas, now=now)
    assert exc.value.code == "daily_quota_exceeded"

    policy.max_daily_minutes_per_patron = 180
    policy.save()
    session = start_session(workstation_id=ws.pk, member_no="M002", duration_minutes=30, actor=petugas, now=now)
    with pytest.raises(KioskError) as exc:
        start_session(workstation_id=ws.pk, guest_name="Tamu", actor=petugas, now=now)
    assert exc.value.code == "session_active"
    with pytest.raises(KioskError) as exc:
        extend_session(session_id=session.pk, minutes=0, actor=petugas, now=now)
    assert exc.value.code == "invalid_duration"
    end_session(session_id=session.pk, actor=petugas, now=now + timedelta(minutes=5))
    with pytest.raises(KioskError) as exc:
        end_session(session_id=session.pk, actor=petugas, now=now)
    assert exc.value.code == "session_already_ended"

    # rest of daily quota: 5 actual minutes + 30 requested > 30 allowed
    policy.max_daily_minutes_per_patron = 30
    policy.save()
    with pytest.raises(KioskError) as exc:
        start_session(workstation_id=ws.pk, member_no="M002", duration_minutes=30, actor=petugas, now=now + timedelta(minutes=10))
    assert exc.value.code == "daily_quota_exceeded"


@pytest.mark.django_db
def test_dashboard_shows_workstations_and_issues_commands(client):
    petugas = make_staff()
    client.force_login(petugas)
    ws = make_workstation("PC-D1", "Lantai 2")
    ws.last_seen_at = timezone.now()
    ws.status = "online"
    ws.save()
    ws_off = make_workstation("PC-D2", "Lantai 2")
    make_patron("M003")
    KioskSession.objects.create(
        workstation=ws_off,
        guest_name="Pengunjung",
        started_at=timezone.now(),
        ends_at=timezone.now() + timedelta(minutes=30),
    )
    response = client.get("/staf/kiosk/")
    assert response.status_code == 200
    assert b'data-testid="kiosk-workstation-card-' + str(ws.pk).encode() + b'"' in response.content
    assert f'data-testid="kiosk-cmd-lock-{ws.pk}"'.encode() in response.content
    assert b"Pengunjung" in response.content
    assert b"Lantai 2" in response.content

    assert client.get(f"/staf/kiosk/workstation/{ws.pk}/perintah/").status_code == 405
    sent = client.post(
        f"/staf/kiosk/workstation/{ws.pk}/perintah/", {"command": "lock"}
    )
    assert sent.status_code == 302
    cmd = AgentCommand.objects.get(workstation=ws, command="lock")
    assert cmd.status == "pending"
    assert AuditLog.objects.filter(action="command.issue", entity_id=str(cmd.pk)).exists()


@pytest.mark.django_db
def test_session_validation_rejects_bad_duration_long_guest_and_expired_session_allows_new():
    from kiosk.services import KioskError, start_session

    petugas = make_staff("petugas-val")
    ws = make_workstation("PC-VAL")
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    with pytest.raises(KioskError) as exc:
        start_session(workstation_id=ws.pk, guest_name="Tamu", duration_minutes="abc", actor=petugas, now=now)
    assert exc.value.code == "invalid_duration"
    with pytest.raises(KioskError) as exc:
        start_session(workstation_id=ws.pk, guest_name="x" * 101, actor=petugas, now=now)
    assert exc.value.code == "guest_name_too_long"

    old = KioskSession.objects.create(
        workstation=ws,
        guest_name="Lama",
        started_at=now - timedelta(minutes=60),
        ends_at=now - timedelta(minutes=1),
        status="active",
    )
    new_session = start_session(workstation_id=ws.pk, guest_name="Baru", actor=petugas, now=now)
    old.refresh_from_db()
    assert old.status == "expired"
    assert new_session.status == "active"
    assert new_session.guest_name == "Baru"


@pytest.mark.django_db
def test_start_session_view_reports_form_errors_and_policy_form_rejects_zero(client):
    petugas = make_staff("petugas-form")
    client.force_login(petugas)
    ws = make_workstation("PC-FORM")
    response = client.post(
        f"/staf/kiosk/workstation/{ws.pk}/sesi/mulai/",
        {"guest_name": "x" * 101},
        follow=True,
    )
    assert response.status_code == 200
    assert KioskSession.objects.filter(workstation=ws).count() == 0
    assert b"maksimal 100" in response.content or b"tidak valid" in response.content.lower()

    policy = get_active_policy()
    original = policy.default_session_minutes
    bad = client.post(
        "/staf/kiosk/pengaturan/",
        {
            "default_session_minutes": 0,
            "idle_timeout_minutes": 10,
            "max_daily_minutes_per_patron": 120,
            "browsing_mode": "general",
        },
    )
    assert bad.status_code == 200
    policy.refresh_from_db()
    assert policy.default_session_minutes == original

    bad_idle = client.post(
        "/staf/kiosk/pengaturan/",
        {
            "default_session_minutes": 30,
            "idle_timeout_minutes": 0,
            "max_daily_minutes_per_patron": 120,
            "browsing_mode": "general",
        },
    )
    assert bad_idle.status_code == 200
    policy.refresh_from_db()
    assert policy.idle_timeout_minutes != 0


@pytest.mark.django_db
def test_dashboard_shows_command_log_and_offline_command_is_rejected(client):
    petugas = make_staff("petugas-log")
    client.force_login(petugas)
    ws = make_workstation("PC-LOG")
    ws.last_seen_at = timezone.now()
    ws.status = "online"
    ws.save()
    AgentCommand.objects.create(workstation=ws, command="lock", status="completed", result="ok-lock")
    response = client.get("/staf/kiosk/")
    assert b'data-testid="kiosk-command-log"' in response.content
    assert b"ok-lock" in response.content
    assert b"belum diterapkan" in response.content.lower()

    ws_off = make_workstation("PC-LOG-OFF")
    rejected = client.post(
        f"/staf/kiosk/workstation/{ws_off.pk}/perintah/",
        {"command": "shutdown"},
        follow=True,
    )
    assert rejected.status_code == 200
    assert not AgentCommand.objects.filter(workstation=ws_off).exists()
    assert b"offline" in rejected.content.lower()


@pytest.mark.django_db
def test_dashboard_actions_gated_by_permissions_and_destructive_commands_confirm(client):
    petugas = make_staff("petugas-gate", "Petugas Kiosk")
    pustakawan = make_staff("pust-gate", "Pustakawan")
    ws_active = make_workstation("PC-G1")
    ws_idle = make_workstation("PC-G2")
    patron = make_patron("M900")
    now = timezone.now()
    KioskSession.objects.create(
        workstation=ws_active,
        guest_name="Tamu Gate",
        started_at=now,
        ends_at=now + timedelta(minutes=30),
    )
    WorkstationBooking.objects.create(
        workstation=ws_idle,
        patron=patron,
        start_at=now + timedelta(hours=1),
        end_at=now + timedelta(hours=2),
    )

    client.force_login(pustakawan)
    read_only = client.get("/staf/kiosk/")
    assert read_only.status_code == 200
    content = read_only.content
    assert f'data-testid="kiosk-workstation-card-{ws_active.pk}"'.encode() in content
    assert f'data-testid="kiosk-extend-session-button-{ws_active.pk}"'.encode() not in content
    assert f'data-testid="kiosk-end-session-button-{ws_active.pk}"'.encode() not in content
    assert f'data-testid="kiosk-start-session-button-{ws_idle.pk}"'.encode() not in content
    assert f'data-testid="kiosk-cmd-lock-{ws_idle.pk}"'.encode() not in content
    assert b'data-testid="kiosk-booking-cancel-button"' not in content

    client.force_login(petugas)
    full = client.get("/staf/kiosk/")
    assert full.status_code == 200
    body = full.content
    assert f'data-testid="kiosk-extend-session-button-{ws_active.pk}"'.encode() in body
    assert f'data-testid="kiosk-end-session-button-{ws_active.pk}"'.encode() in body
    assert f'data-testid="kiosk-start-session-button-{ws_idle.pk}"'.encode() in body
    assert f'data-testid="kiosk-cmd-lock-{ws_idle.pk}"'.encode() in body
    assert b'data-testid="kiosk-booking-cancel-button"' in body

    text = body.decode()
    for cmd in ("restart", "shutdown", "logoff"):
        marker = f'data-testid="kiosk-cmd-{cmd}-{ws_idle.pk}"'
        idx = text.index(marker)
        form_start = text.rfind("<form", 0, idx)
        form_end = text.find("</form>", idx)
        snippet = text[form_start:form_end]
        assert 'onsubmit="return confirm(' in snippet
    lock_marker = f'data-testid="kiosk-cmd-lock-{ws_idle.pk}"'
    lock_idx = text.index(lock_marker)
    lock_form_start = text.rfind("<form", 0, lock_idx)
    lock_form_end = text.find("</form>", lock_idx)
    assert "confirm(" not in text[lock_form_start:lock_form_end]

import hashlib
import json
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import AuditLog
from kiosk.models import AgentCommand, KioskSession, Workstation
from kiosk.services import (
    KioskError,
    ack_command,
    create_workstation,
    get_active_policy,
    issue_command,
    reset_workstation_token,
)
from patrons.models import Patron


def make_staff(username="petugas"):
    return User.objects.create_user(username, password="x", is_staff=True)


@pytest.mark.django_db
def test_policy_defaults_and_workstation_tokens_are_hashed_and_audited():
    policy = get_active_policy()
    assert policy.name == "default"
    assert policy.default_session_minutes == 60
    assert policy.allow_guest is True
    assert get_active_policy().pk == policy.pk

    staff = make_staff()
    ws, token = create_workstation(name="PC Layanan 1", code="PC-01", location="Lantai 1", actor=staff)
    assert token and ws.agent_token_hash == hashlib.sha256(token.encode()).hexdigest()
    assert token != ws.agent_token_hash
    audit = AuditLog.objects.get(action="workstation.create")
    assert token not in json.dumps(audit.metadata)
    assert audit.metadata["code"] == "PC-01"

    new_token = reset_workstation_token(workstation_id=ws.pk, actor=staff)
    ws.refresh_from_db()
    assert new_token != token
    assert ws.agent_token_hash == hashlib.sha256(new_token.encode()).hexdigest()
    turn_audit = AuditLog.objects.get(action="workstation.token_reset")
    assert new_token not in json.dumps(turn_audit.metadata)


@pytest.mark.django_db
def test_only_one_active_session_per_workstation():
    staff = make_staff()
    ws, _ = create_workstation(name="PC", code="PC-02", location="", actor=staff)
    now = timezone.now()
    KioskSession.objects.create(
        workstation=ws, guest_name="Tamu 1", started_at=now, ends_at=now + timedelta(hours=1)
    )
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            KioskSession.objects.create(
                workstation=ws, guest_name="Tamu 2", started_at=now, ends_at=now + timedelta(hours=1)
            )
    ended = KioskSession.objects.first()
    ended.status = "ended"
    ended.ended_at = now
    ended.save()
    KioskSession.objects.create(
        workstation=ws, guest_name="Tamu 2", started_at=now, ends_at=now + timedelta(hours=1)
    )


@pytest.mark.django_db
def test_agent_heartbeat_and_command_ack_flow(client):
    staff = make_staff()
    ws, token = create_workstation(name="PC", code="PC-03", location="", actor=staff)
    ws_other, other_token = create_workstation(name="PC Lain", code="PC-04", location="", actor=staff)
    url = "/api/kiosk/heartbeat/"
    assert client.post(url, data=json.dumps({}), content_type="application/json").status_code == 401
    assert client.post(
        url, data=json.dumps({}), content_type="application/json", HTTP_X_AGENT_TOKEN="salah"
    ).status_code == 401

    ws.is_active = False
    ws.save()
    assert client.post(
        url, data=json.dumps({}), content_type="application/json", HTTP_X_AGENT_TOKEN=token
    ).status_code == 401
    ws.is_active = True
    ws.save()

    response = client.post(
        url,
        data=json.dumps({"agent_version": "0.1.0", "status": "online"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["ok"] is True
    assert payload["workstation"]["code"] == "PC-03"
    assert payload["session"] is None
    assert payload["policy"]["default_session_minutes"] == 60
    ws.refresh_from_db()
    assert ws.agent_version == "0.1.0"
    assert ws.status == "online"
    assert ws.last_seen_at is not None

    ws.last_seen_at = timezone.now()
    ws.save()
    command = issue_command(workstation_id=ws.pk, command="lock", actor=staff)
    beat = client.post(
        url,
        data=json.dumps({"agent_version": "0.1.0", "status": "online"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    ).json()
    assert [c["id"] for c in beat["commands"]] == [command.pk]
    assert beat["commands"][0]["command"] == "lock"

    ack_url = f"/api/kiosk/commands/{command.pk}/ack/"
    missing = client.post(ack_url, data=json.dumps({"status": "completed"}), content_type="application/json")
    assert missing.status_code == 401
    wrong_ws = client.post(
        ack_url,
        data=json.dumps({"status": "completed", "result": "ok"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=other_token,
    )
    assert wrong_ws.status_code == 404
    invalid = client.post(
        ack_url,
        data=json.dumps({"status": "pending"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    )
    assert invalid.status_code == 400
    ack = client.post(
        ack_url,
        data=json.dumps({"status": "completed", "result": "locked"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    )
    assert ack.status_code == 200
    assert ack.json()["command"]["status"] == "completed"
    command.refresh_from_db()
    assert command.result == "locked"
    assert command.completed_at is not None
    assert AuditLog.objects.filter(action="command.ack").exists()

    repeat = client.post(
        ack_url,
        data=json.dumps({"status": "failed", "result": "late"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    )
    assert repeat.status_code == 200
    command.refresh_from_db()
    assert command.status == "completed"
    assert command.result == "locked"

    after = client.post(
        url,
        data=json.dumps({"agent_version": "0.1.0", "status": "online"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    ).json()
    assert after["commands"] == []


@pytest.mark.django_db
def test_heartbeat_returns_active_session_with_remaining_seconds(client):
    staff = make_staff()
    ws, token = create_workstation(name="PC", code="PC-05", location="", actor=staff)
    user = User.objects.create_user("M100", email="m100@example.id", password="x")
    patron = Patron.objects.create(
        user=user, member_no="M100", full_name="Siti", email="m100@example.id",
        category="general", membership_expires_at=timezone.localdate() + timedelta(days=30),
    )
    now = timezone.now()
    KioskSession.objects.create(
        workstation=ws, patron=patron, started_at=now, ends_at=now + timedelta(minutes=30)
    )
    response = client.post(
        "/api/kiosk/heartbeat/",
        data=json.dumps({"agent_version": "1", "status": "in_session"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    )
    payload = response.json()
    session = payload["session"]
    assert session["id"] is not None
    assert session["label"] == "Siti"
    assert 0 < session["remaining_seconds"] <= 30 * 60
    assert payload["workstation"]["status"] == "in_session"


@pytest.mark.django_db
def test_invalid_command_and_missing_workstation_raise_kiosk_errors():
    staff = make_staff()
    ws, _ = create_workstation(name="PC", code="PC-06", location="", actor=staff)
    with pytest.raises(KioskError) as exc:
        issue_command(workstation_id=99999, command="lock", actor=staff)
    assert exc.value.code == "workstation_not_found"
    ws.is_active = False
    ws.save()
    with pytest.raises(KioskError) as exc:
        issue_command(workstation_id=ws.pk, command="lock", actor=staff)
    assert exc.value.code == "workstation_inactive"
    ws.is_active = True
    ws.save()
    with pytest.raises(KioskError) as exc:
        issue_command(workstation_id=ws.pk, command="format_disk", actor=staff)
    assert exc.value.code == "invalid_command"
    with pytest.raises(KioskError) as exc:
        ack_command(workstation_id=ws.pk, command_id=99999, status="completed")
    assert exc.value.code == "command_not_found"
    assert AgentCommand.objects.count() == 0


@pytest.mark.django_db
def test_heartbeat_claims_commands_once_expires_stale_and_rejects_offline_issue(client):
    staff = make_staff()
    ws, token = create_workstation(name="PC", code="PC-C1", location="", actor=staff)
    old = AgentCommand.objects.create(workstation=ws, command="lock")
    AgentCommand.objects.filter(pk=old.pk).update(
        created_at=timezone.now() - timedelta(seconds=301)
    )
    fresh = AgentCommand.objects.create(workstation=ws, command="restart")
    url = "/api/kiosk/heartbeat/"
    first = client.post(
        url, data=json.dumps({}), content_type="application/json", HTTP_X_AGENT_TOKEN=token
    ).json()
    old.refresh_from_db()
    fresh.refresh_from_db()
    assert old.status == "failed"
    assert "Kedaluwarsa" in old.result
    assert [c["id"] for c in first["commands"]] == [fresh.pk]
    assert fresh.status == "delivered"
    assert fresh.delivered_at is not None
    second = client.post(
        url, data=json.dumps({}), content_type="application/json", HTTP_X_AGENT_TOKEN=token
    ).json()
    assert second["commands"] == []
    ack = client.post(
        f"/api/kiosk/commands/{fresh.pk}/ack/",
        data=json.dumps({"status": "completed", "result": "ok"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    )
    assert ack.status_code == 200

    ws_off, _ = create_workstation(name="Off", code="PC-OFF", location="", actor=staff)
    with pytest.raises(KioskError) as exc:
        issue_command(workstation_id=ws_off.pk, command="lock", actor=staff)
    assert exc.value.code == "workstation_offline"


@pytest.mark.django_db
def test_heartbeat_expires_session_past_ends_at(client):
    staff = make_staff()
    ws, token = create_workstation(name="PC", code="PC-EXP", location="", actor=staff)
    user = User.objects.create_user("M200", email="m200@example.id", password="x")
    patron = Patron.objects.create(
        user=user, member_no="M200", full_name="Rina", email="m200@example.id",
        category="general", membership_expires_at=timezone.localdate() + timedelta(days=30),
    )
    now = timezone.now()
    ends_at = now - timedelta(minutes=5)
    session = KioskSession.objects.create(
        workstation=ws, patron=patron, started_at=now - timedelta(hours=1), ends_at=ends_at
    )
    ws.status = "in_session"
    ws.save()
    response = client.post(
        "/api/kiosk/heartbeat/",
        data=json.dumps({"status": "online"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["session"] is None
    session.refresh_from_db()
    ws.refresh_from_db()
    assert session.status == "expired"
    assert session.ended_at == ends_at
    assert ws.status == "online"
    assert AuditLog.objects.filter(action="session.expire", entity_id=str(session.pk)).exists()


@pytest.mark.django_db
def test_create_workstation_maps_integrity_error_to_code_taken():
    staff = make_staff()
    with patch(
        "kiosk.services.Workstation.objects.create",
        side_effect=IntegrityError("duplicate key"),
    ):
        with pytest.raises(KioskError) as exc:
            create_workstation(name="PC Race", code="PC-RACE", location="", actor=staff)
    assert exc.value.code == "code_taken"
    assert not Workstation.objects.filter(code="PC-RACE").exists()


@pytest.mark.django_db
def test_heartbeat_policy_includes_browsing_mode(client):
    staff = make_staff("petugas-bm")
    ws, token = create_workstation(name="PC", code="PC-BM", location="", actor=staff)
    policy = get_active_policy()
    policy.browsing_mode = "restricted"
    policy.save()
    response = client.post(
        "/api/kiosk/heartbeat/",
        data=json.dumps({"agent_version": "1", "status": "online"}),
        content_type="application/json",
        HTTP_X_AGENT_TOKEN=token,
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["policy"]["browsing_mode"] == "restricted"

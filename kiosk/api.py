import json

from django.db import transaction
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from .models import KioskSession, Workstation
from .services import (
    KioskError,
    ack_command,
    authenticate_agent,
    claim_commands,
    expire_session_if_needed,
    get_active_policy,
)


def _unauthorized():
    return JsonResponse({"error": "unauthorized"}, status=401)


def _parse_json(request) -> dict:
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise KioskError("invalid_json") from exc
    if not isinstance(data, dict):
        raise KioskError("invalid_json")
    return data


@csrf_exempt
@require_POST
def heartbeat(request):
    workstation = authenticate_agent(request)
    if workstation is None:
        return _unauthorized()
    try:
        data = _parse_json(request)
    except KioskError:
        return JsonResponse({"error": "invalid_json"}, status=400)
    now = timezone.now()
    with transaction.atomic():
        ws = Workstation.objects.select_for_update().get(pk=workstation.pk)
        agent_version = str(data.get("agent_version") or "").strip()[:32]
        if agent_version:
            ws.agent_version = agent_version
        status = data.get("status")
        if status in Workstation.Status.values:
            ws.status = status
        ws.last_seen_at = now
        ws.save(update_fields=["agent_version", "status", "last_seen_at", "updated_at"])

        session = (
            KioskSession.objects.select_for_update()
            .filter(workstation=ws, status=KioskSession.Status.ACTIVE)
            .first()
        )
        if session is not None and session.ends_at <= now:
            expire_session_if_needed(session, now, workstation=ws)
            session = None
        session_data = None
        if session is not None:
            remaining = max(0, int((session.ends_at - now).total_seconds()))
            session_data = {
                "id": session.pk,
                "ends_at": session.ends_at.isoformat(),
                "remaining_seconds": remaining,
                "label": session.label,
            }
        policy = get_active_policy()
        claimed = claim_commands(workstation=ws, now=now)
        commands = [
            {"id": c.pk, "command": c.command, "payload": c.payload}
            for c in claimed
        ]
        workstation = ws
    return JsonResponse(
        {
            "ok": True,
            "workstation": {
                "id": workstation.pk,
                "code": workstation.code,
                "name": workstation.name,
                "status": workstation.status,
            },
            "session": session_data,
            "commands": commands,
            "policy": {
                "default_session_minutes": policy.default_session_minutes,
                "idle_timeout_minutes": policy.idle_timeout_minutes,
                "allow_guest": policy.allow_guest,
            },
            "server_time": now.isoformat(),
        }
    )


@csrf_exempt
@require_POST
def command_ack(request, command_id: int):
    workstation = authenticate_agent(request)
    if workstation is None:
        return _unauthorized()
    try:
        data = _parse_json(request)
        entry = ack_command(
            workstation_id=workstation.pk,
            command_id=command_id,
            status=str(data.get("status") or ""),
            result=str(data.get("result") or ""),
        )
    except KioskError as exc:
        status_code = 404 if exc.code == "command_not_found" else 400
        return JsonResponse({"error": exc.code}, status=status_code)
    return JsonResponse(
        {"ok": True, "command": {"id": entry.pk, "status": entry.status, "result": entry.result}}
    )

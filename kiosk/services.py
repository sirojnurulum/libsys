import hashlib
import secrets
from datetime import datetime, time, timedelta

from django.db import transaction
from django.utils import timezone

from core.audit import log_action

from .models import AgentCommand, KioskPolicy, KioskSession, Workstation

COMMAND_TTL_SECONDS = 300


class KioskError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_active_policy() -> KioskPolicy:
    policy, _ = KioskPolicy.objects.get_or_create(name="default")
    return policy


def create_workstation(*, name: str, code: str, location: str = "", actor):
    clean_name = (name or "").strip()
    clean_code = (code or "").strip()
    clean_location = (location or "").strip()
    if not clean_name or not clean_code:
        raise KioskError("invalid_input")
    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        if Workstation.objects.filter(code=clean_code).exists():
            raise KioskError("code_taken")
        workstation = Workstation.objects.create(
            name=clean_name,
            code=clean_code,
            location=clean_location,
            agent_token_hash=_hash_token(token),
        )
        log_action(
            actor=actor,
            action="workstation.create",
            entity=workstation,
            metadata={"code": clean_code, "name": clean_name},
        )
    return workstation, token


def reset_workstation_token(*, workstation_id: int, actor) -> str:
    token = secrets.token_urlsafe(32)
    with transaction.atomic():
        workstation = Workstation.objects.select_for_update().filter(pk=workstation_id).first()
        if workstation is None:
            raise KioskError("workstation_not_found")
        workstation.agent_token_hash = _hash_token(token)
        workstation.save(update_fields=["agent_token_hash", "updated_at"])
        log_action(
            actor=actor,
            action="workstation.token_reset",
            entity=workstation,
            metadata={"code": workstation.code},
        )
    return token


def authenticate_agent(request) -> Workstation | None:
    token = (request.headers.get("X-Agent-Token") or "").strip()
    if not token:
        auth = (request.headers.get("Authorization") or "").strip()
        for prefix in ("Token ", "Bearer "):
            if auth.startswith(prefix):
                token = auth[len(prefix):].strip()
                break
    if not token:
        return None
    return Workstation.objects.filter(
        agent_token_hash=_hash_token(token), is_active=True
    ).first()


def issue_command(*, workstation_id: int, command: str, actor, payload: dict | None = None) -> AgentCommand:
    if command not in AgentCommand.Command.values:
        raise KioskError("invalid_command")
    with transaction.atomic():
        workstation = Workstation.objects.select_for_update().filter(pk=workstation_id).first()
        if workstation is None:
            raise KioskError("workstation_not_found")
        if not workstation.is_active:
            raise KioskError("workstation_inactive")
        if not workstation.is_online:
            raise KioskError("workstation_offline")
        entry = AgentCommand.objects.create(
            workstation=workstation,
            command=command,
            payload=payload or {},
            issued_by=actor,
        )
        log_action(
            actor=actor,
            action="command.issue",
            entity=entry,
            metadata={"workstation": workstation.code, "command": command},
        )
    return entry


def expire_session_if_needed(session, now=None, *, actor=None, workstation=None) -> bool:
    current = now or timezone.now()
    if session.status != KioskSession.Status.ACTIVE or session.ended_at is not None:
        return False
    if session.ends_at > current:
        return False
    session.status = KioskSession.Status.EXPIRED
    session.ended_at = session.ends_at
    session.save(update_fields=["status", "ended_at", "updated_at"])
    ws = workstation or Workstation.objects.select_for_update().get(pk=session.workstation_id)
    if ws.status == Workstation.Status.IN_SESSION:
        ws.status = Workstation.Status.ONLINE
        ws.save(update_fields=["status", "updated_at"])
    log_action(
        actor=actor,
        action="session.expire",
        entity=session,
        metadata={"workstation": ws.code},
    )
    return True


def claim_commands(*, workstation, now=None) -> list[AgentCommand]:
    current = now or timezone.now()
    with transaction.atomic():
        ws = Workstation.objects.select_for_update().get(pk=workstation.pk)
        cutoff = current - timedelta(seconds=COMMAND_TTL_SECONDS)
        AgentCommand.objects.select_for_update().filter(
            workstation=ws,
            status=AgentCommand.Status.PENDING,
            created_at__lt=cutoff,
        ).update(
            status=AgentCommand.Status.FAILED,
            result="Kedaluwarsa",
            completed_at=current,
        )
        entries = list(
            AgentCommand.objects.select_for_update()
            .filter(workstation=ws, status=AgentCommand.Status.PENDING)
            .order_by("created_at", "id")
        )
        for entry in entries:
            entry.status = AgentCommand.Status.DELIVERED
            entry.delivered_at = current
            entry.save(update_fields=["status", "delivered_at"])
        return entries


def ack_command(
    *,
    workstation_id: int,
    command_id: int,
    status: str,
    result: str = "",
    now=None,
) -> AgentCommand:
    if status not in (AgentCommand.Status.COMPLETED, AgentCommand.Status.FAILED):
        raise KioskError("invalid_status")
    current = now or timezone.now()
    with transaction.atomic():
        entry = (
            AgentCommand.objects.select_for_update()
            .filter(pk=command_id, workstation_id=workstation_id)
            .first()
        )
        if entry is None:
            raise KioskError("command_not_found")
        if entry.status in (AgentCommand.Status.COMPLETED, AgentCommand.Status.FAILED):
            return entry
        entry.status = status
        entry.result = (result or "")[:2000]
        entry.delivered_at = entry.delivered_at or current
        entry.completed_at = current
        entry.save(
            update_fields=["status", "result", "delivered_at", "completed_at"]
        )
        log_action(
            actor=None,
            action="command.ack",
            entity=entry,
            metadata={"workstation_id": workstation_id, "status": status},
        )
    return entry


def start_session(
    *,
    workstation_id: int,
    member_no: str = "",
    guest_name: str = "",
    duration_minutes: int | None = None,
    actor,
    now=None,
) -> KioskSession:
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    current = now or timezone.now()
    today = timezone.localdate(current)
    policy = get_active_policy()
    if duration_minutes in (None, ""):
        duration = policy.default_session_minutes
    else:
        try:
            duration = int(duration_minutes)
        except (TypeError, ValueError) as exc:
            raise KioskError("invalid_duration") from exc
    if duration < 1 or duration > 240:
        raise KioskError("invalid_duration")
    clean_member = (member_no or "").strip()
    clean_guest = (guest_name or "").strip()
    if len(clean_guest) > 100:
        raise KioskError("guest_name_too_long")

    from patrons.models import Patron

    with transaction.atomic():
        workstation = Workstation.objects.select_for_update().filter(pk=workstation_id).first()
        if workstation is None:
            raise KioskError("workstation_not_found")
        if not workstation.is_active:
            raise KioskError("workstation_inactive")
        active = (
            KioskSession.objects.select_for_update()
            .filter(workstation=workstation, status=KioskSession.Status.ACTIVE)
            .first()
        )
        if active is not None:
            if active.ends_at <= current:
                expire_session_if_needed(active, current, actor=actor, workstation=workstation)
            else:
                raise KioskError("session_active")
        patron = None
        if clean_member:
            patron = Patron.objects.select_for_update().filter(member_no=clean_member).first()
            if patron is None:
                raise KioskError("patron_not_found")
            if not patron.is_active:
                raise KioskError("patron_inactive")
            if patron.membership_expires_at < today:
                raise KioskError("patron_expired")
            if patron.has_active_restriction(today):
                raise KioskError("patron_restricted")
            if policy.max_daily_minutes_per_patron > 0:
                day_start = timezone.make_aware(
                    datetime.combine(today, time.min),
                    timezone.get_current_timezone(),
                )
                day_end = day_start + timedelta(days=1)
                used_seconds = 0.0
                sessions = KioskSession.objects.filter(
                    patron=patron, started_at__gte=day_start, started_at__lt=day_end
                )
                for item in sessions:
                    end_at = item.ended_at or current
                    end_at = min(end_at, item.ends_at)
                    if end_at > item.started_at:
                        used_seconds += (end_at - item.started_at).total_seconds()
                if used_seconds + duration * 60 > policy.max_daily_minutes_per_patron * 60:
                    raise KioskError("daily_quota_exceeded")
        else:
            if not policy.allow_guest:
                raise KioskError("guest_not_allowed")
            clean_guest = clean_guest or "Tamu"
        session = KioskSession.objects.create(
            workstation=workstation,
            patron=patron,
            guest_name="" if patron is not None else clean_guest,
            started_at=current,
            ends_at=current + timedelta(minutes=duration),
            status=KioskSession.Status.ACTIVE,
        )
        workstation.status = Workstation.Status.IN_SESSION
        workstation.save(update_fields=["status", "updated_at"])
        log_action(
            actor=actor,
            action="session.start",
            entity=session,
            metadata={
                "workstation": workstation.code,
                "duration_minutes": duration,
                "member_no": patron.member_no if patron else None,
                "guest_name": None if patron else clean_guest,
            },
        )
    return session


def end_session(*, session_id: int, actor, now=None) -> KioskSession:
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    current = now or timezone.now()
    with transaction.atomic():
        session = KioskSession.objects.select_for_update().filter(pk=session_id).first()
        if session is None:
            raise KioskError("session_not_found")
        if session.status != KioskSession.Status.ACTIVE or session.ended_at is not None:
            raise KioskError("session_already_ended")
        session.ended_at = current
        session.status = KioskSession.Status.ENDED
        session.save(update_fields=["ended_at", "status", "updated_at"])
        workstation = Workstation.objects.select_for_update().get(pk=session.workstation_id)
        if workstation.status == Workstation.Status.IN_SESSION:
            workstation.status = Workstation.Status.ONLINE
            workstation.save(update_fields=["status", "updated_at"])
        log_action(
            actor=actor,
            action="session.end",
            entity=session,
            metadata={"workstation": workstation.code},
        )
    return session


def extend_session(*, session_id: int, minutes: int, actor, now=None) -> KioskSession:
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    current = now or timezone.now()
    try:
        extra = int(minutes)
    except (TypeError, ValueError) as exc:
        raise KioskError("invalid_duration") from exc
    if extra < 1 or extra > 240:
        raise KioskError("invalid_duration")
    with transaction.atomic():
        session = KioskSession.objects.select_for_update().filter(pk=session_id).first()
        if session is None:
            raise KioskError("session_not_found")
        if session.status != KioskSession.Status.ACTIVE or session.ended_at is not None:
            raise KioskError("session_already_ended")
        if current >= session.ends_at:
            raise KioskError("session_expired")
        session.ends_at = session.ends_at + timedelta(minutes=extra)
        session.extended_minutes += extra
        session.save(update_fields=["ends_at", "extended_minutes", "updated_at"])
        log_action(
            actor=actor,
            action="session.extend",
            entity=session,
            metadata={"minutes": extra},
        )
    return session

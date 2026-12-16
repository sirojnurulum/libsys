# Import json untuk parsing body request agen.
import json

# Import transaction untuk transaksi atomik dan penguncian baris.
from django.db import transaction

# Import JsonResponse untuk respons JSON API.
from django.http import JsonResponse

# Import timezone untuk waktu server.
from django.utils import timezone

# Import csrf_exempt karena agen memanggil endpoint tanpa CSRF token.
from django.views.decorators.csrf import csrf_exempt

# Import require_POST agar endpoint hanya menerima POST.
from django.views.decorators.http import require_POST

# Import model untuk query langsung di handler.
from .models import KioskSession, Workstation

# Import service kiosk untuk logika domain.
from .services import (
    KioskError,
    ack_command,
    authenticate_agent,
    claim_commands,
    expire_session_if_needed,
    get_active_policy,
)


# Helper respons 401 bila token agen tidak valid/tidak ada.
def _unauthorized():
    return JsonResponse({"error": "unauthorized"}, status=401)


# Helper parsing body JSON menjadi dict; body kosong dianggap {}.
def _parse_json(request) -> dict:
    # Tidak ada body -> dict kosong.
    if not request.body:
        return {}
    # Coba decode UTF-8 lalu parse JSON.
    try:
        data = json.loads(request.body.decode("utf-8"))
    # JSON tidak valid / encoding salah -> KioskError invalid_json.
    except (ValueError, UnicodeDecodeError) as exc:
        raise KioskError("invalid_json") from exc
    # Hanya objek JSON (dict) yang diterima.
    if not isinstance(data, dict):
        raise KioskError("invalid_json")
    return data


# Endpoint heartbeat agen: update status workstation, kembalikan sesi/klaim perintah/policy.
@csrf_exempt
@require_POST
def heartbeat(request):
    # Autentikasi agen dari header token; None bila gagal.
    workstation = authenticate_agent(request)
    # Token tidak valid/agent tidak aktif -> 401.
    if workstation is None:
        return _unauthorized()
    # Parse body JSON; gagal -> 400 invalid_json.
    try:
        data = _parse_json(request)
    except KioskError:
        return JsonResponse({"error": "invalid_json"}, status=400)
    # Waktu server sekarang (timezone-aware).
    now = timezone.now()
    # Transaksi atomik untuk update workstation + sesi + klaim perintah.
    with transaction.atomic():
        # Kunci baris workstation agar tidak race dengan permintaan lain.
        ws = Workstation.objects.select_for_update().get(pk=workstation.pk)
        # Ambil versi agen dari payload, trim, maksimal 32 karakter.
        agent_version = str(data.get("agent_version") or "").strip()[:32]
        # Hanya update agent_version bila payload mengirim nilai non-kosong.
        if agent_version:
            ws.agent_version = agent_version
        # Ambil status yang dilaporkan agen.
        status = data.get("status")
        # Hanya terima status yang benar-benar valid di enum Workstation.Status.
        if status in Workstation.Status.values:
            ws.status = status
        # Catat waktu heartbeat terakhir.
        ws.last_seen_at = now
        # Simpan hanya kolom yang berubah.
        ws.save(update_fields=["agent_version", "status", "last_seen_at", "updated_at"])

        # Cari sesi ACTIVE untuk workstation ini (dikunci).
        session = (
            KioskSession.objects.select_for_update()
            .filter(workstation=ws, status=KioskSession.Status.ACTIVE)
            .first()
        )
        # Bila sesi sudah melewati ends_at -> tandai expired dan anggap tidak ada sesi.
        if session is not None and session.ends_at <= now:
            expire_session_if_needed(session, now, workstation=ws)
            session = None
        # Siapkan data sesi untuk respons (None jika tidak ada sesi aktif).
        session_data = None
        # Hanya bentuk data sesi bila sesi masih aktif.
        if session is not None:
            # Sisa detik sesi (minimal 0).
            remaining = max(0, int((session.ends_at - now).total_seconds()))
            # Payload sesi yang dikirim ke agen.
            session_data = {
                "id": session.pk,
                "ends_at": session.ends_at.isoformat(),
                "remaining_seconds": remaining,
                "label": session.label,
            }
        # Ambil kebijakan aktif untuk dikirim ke agen.
        policy = get_active_policy()
        # Klaim perintah PENDING untuk workstation ini (Tandai delivered).
        claimed = claim_commands(workstation=ws, now=now)
        # Sederhanakan perintah yang diklaim ke list dict.
        commands = [
            {"id": c.pk, "command": c.command, "payload": c.payload}
            for c in claimed
        ]
        # Simpan referensi ws ke variabel workstation untuk respons di luar transaksi.
        workstation = ws
    # Kembalikan respons JSON lengkap ke agen.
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
                "browsing_mode": policy.browsing_mode,
            },
            "server_time": now.isoformat(),
        }
    )


# Endpoint ack agen untuk hasil eksekusi perintah berdasarkan command_id.
@csrf_exempt
@require_POST
def command_ack(request, command_id: int):
    # Autentikasi agen; gagal -> 401.
    workstation = authenticate_agent(request)
    if workstation is None:
        return _unauthorized()
    # Parse JSON dan catat hasil perintah lewat service ack_command.
    try:
        data = _parse_json(request)
        entry = ack_command(
            workstation_id=workstation.pk,
            command_id=command_id,
            status=str(data.get("status") or ""),
            result=str(data.get("result") or ""),
        )
    # Tangani error domain: command_not_found -> 404, lainnya 400.
    except KioskError as exc:
        status_code = 404 if exc.code == "command_not_found" else 400
        return JsonResponse({"error": exc.code}, status=status_code)
    # Respons sukses berisi status dan result perintah terbaru.
    return JsonResponse(
        {"ok": True, "command": {"id": entry.pk, "status": entry.status, "result": entry.result}}
    )

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from core.audit import log_action
from core.decorators import staff_permission_required

from .forms import KioskPolicyForm, SessionStartForm, WorkstationForm
from .models import AgentCommand, KioskSession, Workstation
from .services import (
    KioskError,
    create_workstation,
    end_session,
    extend_session,
    get_active_policy,
    issue_command,
    reset_workstation_token,
    start_session,
)

ERROR_MESSAGES = {
    "invalid_input": "Data workstation tidak valid.",
    "code_taken": "Kode workstation sudah dipakai.",
    "workstation_not_found": "Workstation tidak ditemukan.",
    "workstation_inactive": "Workstation tidak aktif.",
    "invalid_command": "Perintah tidak dikenal.",
    "session_active": "Workstation ini masih memiliki sesi aktif.",
    "patron_not_found": "Anggota tidak ditemukan.",
    "patron_inactive": "Akun anggota tidak aktif.",
    "patron_expired": "Masa berlaku keanggotaan sudah habis.",
    "patron_restricted": "Anggota sedang dibatasi.",
    "guest_not_allowed": "Sesi tamu tidak diizinkan oleh kebijakan.",
    "daily_quota_exceeded": "Kuota penggunaan harian anggota sudah tidak mencukupi.",
    "invalid_duration": "Durasi sesi tidak valid.",
    "session_not_found": "Sesi tidak ditemukan.",
    "session_already_ended": "Sesi sudah berakhir.",
    "session_expired": "Sesi sudah melewati batas waktu.",
    "guest_name_too_long": "Nama tamu maksimal 100 karakter.",
    "workstation_offline": "Workstation sedang offline.",
}


def _error_message(code: str) -> str:
    return ERROR_MESSAGES.get(code, f"Terjadi kesalahan: {code}")


@staff_permission_required("kiosk.view_workstation")
def staff_kiosk_dashboard(request):
    workstations = list(Workstation.objects.all())
    active = {
        session.workstation_id: session
        for session in KioskSession.objects.filter(
            status=KioskSession.Status.ACTIVE
        ).select_related("patron")
    }
    rows = [{"workstation": ws, "session": active.get(ws.pk)} for ws in workstations]
    recent_commands = AgentCommand.objects.select_related("workstation", "issued_by").order_by(
        "-created_at", "-id"
    )[:20]
    return render(
        request,
        "staff/kiosk_dashboard.html",
        {
            "rows": rows,
            "commands": AgentCommand.Command.choices,
            "policy": get_active_policy(),
            "recent_commands": recent_commands,
        },
    )


@staff_permission_required("kiosk.add_workstation")
def staff_kiosk_workstation_create(request):
    form = WorkstationForm(request.POST or None)
    new_token = None
    workstation = None
    if request.method == "POST" and form.is_valid():
        try:
            workstation, new_token = create_workstation(
                name=form.cleaned_data["name"],
                code=form.cleaned_data["code"],
                location=form.cleaned_data["location"],
                actor=request.user,
            )
        except KioskError as exc:
            form.add_error(None, _error_message(exc.code))
        else:
            messages.success(request, "Workstation berhasil ditambahkan.")
    return render(
        request,
        "staff/kiosk_workstation_form.html",
        {"form": form, "new_token": new_token, "workstation": workstation},
    )


@staff_permission_required("kiosk.change_workstation")
@require_POST
def staff_kiosk_reset_token(request, pk: int):
    workstation = get_object_or_404(Workstation, pk=pk)
    try:
        token = reset_workstation_token(workstation_id=workstation.pk, actor=request.user)
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
        return redirect("staff_kiosk_dashboard")
    messages.success(request, "Token agen berhasil direset. Simpan token baru sekarang.")
    return render(
        request,
        "staff/kiosk_workstation_form.html",
        {"form": None, "new_token": token, "workstation": workstation},
    )


@staff_permission_required("kiosk.change_kioskpolicy")
def staff_kiosk_policy(request):
    policy = get_active_policy()
    form = KioskPolicyForm(request.POST or None, instance=policy)
    if request.method == "POST" and form.is_valid():
        policy = form.save()
        log_action(
            actor=request.user,
            action="kioskpolicy.update",
            entity=policy,
            metadata={"changed": form.changed_data},
        )
        messages.success(request, "Kebijakan kiosk berhasil disimpan.")
        return redirect("staff_kiosk_policy")
    return render(request, "staff/kiosk_policy_form.html", {"form": form, "policy": policy})


@staff_permission_required("kiosk.change_workstation")
@require_POST
def staff_kiosk_command(request, pk: int):
    workstation = get_object_or_404(Workstation, pk=pk)
    command = request.POST.get("command", "")
    try:
        issue_command(
            workstation_id=workstation.pk, command=command, actor=request.user
        )
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, f"Perintah {command} dikirim ke {workstation.code}.")
    return redirect("staff_kiosk_dashboard")


@staff_permission_required("kiosk.add_kiosksession")
@require_POST
def staff_kiosk_start_session(request, pk: int):
    workstation = get_object_or_404(Workstation, pk=pk)
    form = SessionStartForm(request.POST)
    if not form.is_valid():
        first_errors = [msg for errors in form.errors.values() for msg in errors]
        messages.error(
            request,
            first_errors[0] if first_errors else _error_message("invalid_duration"),
        )
        return redirect("staff_kiosk_dashboard")
    try:
        start_session(
            workstation_id=workstation.pk,
            member_no=form.cleaned_data["member_no"],
            guest_name=form.cleaned_data["guest_name"],
            duration_minutes=form.cleaned_data["duration_minutes"],
            actor=request.user,
        )
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, f"Sesi baru dimulai di {workstation.code}.")
    return redirect("staff_kiosk_dashboard")


@staff_permission_required("kiosk.change_kiosksession")
@require_POST
def staff_kiosk_end_session(request, pk: int):
    session = get_object_or_404(KioskSession, pk=pk)
    try:
        end_session(session_id=session.pk, actor=request.user)
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, "Sesi berhasil diakhiri.")
    return redirect("staff_kiosk_dashboard")


@staff_permission_required("kiosk.change_kiosksession")
@require_POST
def staff_kiosk_extend_session(request, pk: int):
    session = get_object_or_404(KioskSession, pk=pk)
    try:
        extend_session(
            session_id=session.pk,
            minutes=request.POST.get("minutes", 15),
            actor=request.user,
        )
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, "Sesi berhasil diperpanjang.")
    return redirect("staff_kiosk_dashboard")

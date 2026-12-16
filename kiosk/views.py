# Import timedelta untuk menghitung end_at booking dari durasi.
from datetime import timedelta

# Import messages untuk flash message ke user.
from django.contrib import messages

# Import login_required untuk view anggota yang wajib login.
from django.contrib.auth.decorators import login_required

# Import PermissionDenied untuk menolak akses tanpa profil patron.
from django.core.exceptions import PermissionDenied

# Import shortcut response view.
from django.shortcuts import get_object_or_404, redirect, render

# Import require_POST agar aksi mutasi hanya via POST.
from django.views.decorators.http import require_POST

# Import log_action untuk audit trail aksi petugas.
from core.audit import log_action

# Import decorator permission staff.
from core.decorators import staff_permission_required

# Import form kiosk.
from .forms import (
    BookingForm,
    KioskPolicyForm,
    SessionStartForm,
    WaitlistForm,
    WorkstationForm,
)

# Import model kiosk untuk query/tampilan.
from .models import (
    AgentCommand,
    BookingWaitlist,
    KioskSession,
    Workstation,
    WorkstationBooking,
)

# Import service kiosk untuk semua operasi domain.
from .services import (
    KioskError,
    cancel_booking,
    cancel_waitlist,
    create_booking,
    create_workstation,
    end_session,
    expire_missed_bookings,
    expire_waitlist_offers,
    extend_session,
    get_active_policy,
    issue_command,
    join_waitlist,
    reset_workstation_token,
    start_session,
)

# Mapping kode error service -> pesan ramah pengguna.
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
    "booking_past": "Waktu booking tidak boleh di masa lalu.",
    "invalid_booking_duration": "Durasi booking tidak valid (minimal 15 menit, maksimal 240 menit).",
    "booking_conflict": "Slot workstation sudah dipesan. Pilih waktu lain.",
    "patron_booking_conflict": "Anda sudah memiliki booking pada waktu tersebut.",
    "booking_not_cancellable": "Booking tidak dapat dibatalkan karena statusnya sudah berubah.",
    "booking_not_found": "Booking tidak ditemukan.",
    "workstation_booked": "Workstation sedang dibooking anggota lain pada slot ini.",
    "workstation_booked_soon": "Workstation akan segera dibooking anggota lain.",
    "workstation_in_use": "Workstation sedang digunakan sesi aktif pada slot tersebut.",
    "slot_available": "Slot workstation masih tersedia, silakan langsung buat booking.",
    "already_waitlisted": "Anda sudah masuk antrean untuk slot tersebut.",
    "waitlist_not_found": "Antrean booking tidak ditemukan.",
    "waitlist_not_cancellable": "Antrean tidak dapat dibatalkan karena statusnya sudah berubah.",
}


# Helper mengambil pesan error dari mapping; fallback bila kode tak dikenal.
def _error_message(code: str) -> str:
    return ERROR_MESSAGES.get(code, f"Terjadi kesalahan: {code}")


# Dashboard staff kiosk: daftar workstation, sesi aktif, perintah terbaru, kebijakan.
@staff_permission_required("kiosk.view_workstation")
def staff_kiosk_dashboard(request):
    # Tandai booking yang terlewat sebagai EXPIRED sebelum menampilkan data.
    expire_missed_bookings()
    # Tandai penawaran antrean yang lewat batas waktu sebagai EXPIRED.
    expire_waitlist_offers()
    # Ambil semua workstation.
    workstations = list(Workstation.objects.all())
    # Kelompokkan workstation per lokasi untuk bagian peta PC di dashboard.
    floor_map = []
    floor_groups = {}
    for ws in workstations:
        # Lokasi kosong ditampilkan sebagai "Tanpa lokasi".
        location = ws.location or "Tanpa lokasi"
        if location not in floor_groups:
            floor_groups[location] = {"location": location, "workstations": []}
            floor_map.append(floor_groups[location])
        floor_groups[location]["workstations"].append(ws)
    # Peta workstation_id -> sesi ACTIVE (beserta patron-nya).
    active = {
        session.workstation_id: session
        for session in KioskSession.objects.filter(
            status=KioskSession.Status.ACTIVE
        ).select_related("patron")
    }
    # Susun baris dashboard: tiap workstation dengan sesi aktifnya (bila ada).
    rows = [{"workstation": ws, "session": active.get(ws.pk)} for ws in workstations]
    # Ambil 20 perintah terbaru beserta workstation dan pengirimnya.
    recent_commands = AgentCommand.objects.select_related("workstation", "issued_by").order_by(
        "-created_at", "-id"
    )[:20]
    # Daftar booking aktif untuk ditampilkan di dashboard.
    bookings = (
        WorkstationBooking.objects.filter(status=WorkstationBooking.Status.BOOKED)
        .select_related("workstation", "patron")
        .order_by("start_at")
    )
    # Daftar antrean booking aktif (menunggu atau sedang ditawarkan slot).
    waitlist_entries = (
        BookingWaitlist.objects.filter(
            status__in=(BookingWaitlist.Status.WAITING, BookingWaitlist.Status.OFFERED)
        )
        .select_related("workstation", "patron")
        .order_by("created_at", "id")
    )
    # Render template dashboard staff.
    return render(
        request,
        "staff/kiosk_dashboard.html",
        {
            "rows": rows,
            "commands": AgentCommand.Command.choices,
            "policy": get_active_policy(),
            "recent_commands": recent_commands,
            "bookings": bookings,
            "waitlist_entries": waitlist_entries,
            "floor_map": floor_map,
        },
    )


# Halaman/form tambah workstation baru; token agen hanya ditampilkan sekali setelah create.
@staff_permission_required("kiosk.add_workstation")
def staff_kiosk_workstation_create(request):
    # Form terisi dari POST atau kosong untuk GET.
    form = WorkstationForm(request.POST or None)
    # Token baru (plaintext) untuk ditampilkan sekali bila create sukses.
    new_token = None
    # Workstation yang baru dibuat (untuk ditampilkan).
    workstation = None
    # Jika POST dan form valid, panggil service create_workstation.
    if request.method == "POST" and form.is_valid():
        try:
            workstation, new_token = create_workstation(
                name=form.cleaned_data["name"],
                code=form.cleaned_data["code"],
                location=form.cleaned_data["location"],
                actor=request.user,
            )
        # Error domain -> tambahkan sebagai error non-field di form.
        except KioskError as exc:
            form.add_error(None, _error_message(exc.code))
        # Sukses -> pesan sukses.
        else:
            messages.success(request, "Workstation berhasil ditambahkan.")
    # Render form (sekaligus menampilkan token baru bila ada).
    return render(
        request,
        "staff/kiosk_workstation_form.html",
        {"form": form, "new_token": new_token, "workstation": workstation},
    )


# Aksi POST reset token agen workstation (token lama langsung tidak berlaku).
@staff_permission_required("kiosk.change_workstation")
@require_POST
def staff_kiosk_reset_token(request, pk: int):
    # Ambil workstation atau 404.
    workstation = get_object_or_404(Workstation, pk=pk)
    try:
        # Reset token lewat service; mengembalikan plaintext token baru.
        token = reset_workstation_token(workstation_id=workstation.pk, actor=request.user)
    # Error domain -> flash error dan kembali ke dashboard.
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
        return redirect("staff_kiosk_dashboard")
    # Sukses -> pesan peringatan agar token disimpan sekarang.
    messages.success(request, "Token agen berhasil direset. Simpan token baru sekarang.")
    # Render form dengan token baru (hanya sekali tampil).
    response = render(
        request,
        "staff/kiosk_workstation_form.html",
        {"form": None, "new_token": token, "workstation": workstation},
    )
    response["Cache-Control"] = "no-store, private"
    return response


# Halaman/form kebijakan kiosk; menyimpan policy aktif dan mencatat audit perubahan.
@staff_permission_required("kiosk.change_kioskpolicy")
def staff_kiosk_policy(request):
    # Ambil policy default/aktif (dibuat jika belum ada).
    policy = get_active_policy()
    # Bind form ke instance policy.
    form = KioskPolicyForm(request.POST or None, instance=policy)
    # Jika POST valid -> simpan dan audit.
    if request.method == "POST" and form.is_valid():
        policy = form.save()
        # Catat audit perubahan policy beserta daftar field yang berubah.
        log_action(
            actor=request.user,
            action="kioskpolicy.update",
            entity=policy,
            metadata={"changed": form.changed_data},
        )
        # Flash sukses lalu redirect (PRG).
        messages.success(request, "Kebijakan kiosk berhasil disimpan.")
        return redirect("staff_kiosk_policy")
    # Render form kebijakan.
    return render(request, "staff/kiosk_policy_form.html", {"form": form, "policy": policy})


# Aksi POST kirim perintah (lock/unlock/restart/logoff/shutdown) ke workstation.
@staff_permission_required("kiosk.change_workstation")
@require_POST
def staff_kiosk_command(request, pk: int):
    # Ambil workstation atau 404.
    workstation = get_object_or_404(Workstation, pk=pk)
    # Ambil jenis perintah dari body POST.
    command = request.POST.get("command", "")
    try:
        # Buat AgentCommand PENDING lewat service (cek validitas/online).
        issue_command(
            workstation_id=workstation.pk, command=command, actor=request.user
        )
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, f"Perintah {command} dikirim ke {workstation.code}.")
    # Kembali ke dashboard staff.
    return redirect("staff_kiosk_dashboard")


# Aksi POST mulai sesi kiosk dari dashboard staff.
@staff_permission_required("kiosk.add_kiosksession")
@require_POST
def staff_kiosk_start_session(request, pk: int):
    # Ambil workstation atau 404.
    workstation = get_object_or_404(Workstation, pk=pk)
    # Validasi form sesi.
    form = SessionStartForm(request.POST)
    # Bila form tidak valid -> tampilkan error pertama sebagai flash.
    if not form.is_valid():
        # Kumpulkan semua pesan error dari semua field.
        first_errors = [msg for errors in form.errors.values() for msg in errors]
        messages.error(
            request,
            first_errors[0] if first_errors else _error_message("invalid_duration"),
        )
        return redirect("staff_kiosk_dashboard")
    try:
        # Jalankan start_session dengan data form.
        start_session(
            workstation_id=workstation.pk,
            member_no=form.cleaned_data["member_no"],
            guest_name=form.cleaned_data["guest_name"],
            duration_minutes=form.cleaned_data["duration_minutes"],
            actor=request.user,
        )
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, f"Sesi baru dimulai di {workstation.code}.")
    return redirect("staff_kiosk_dashboard")


# Aksi POST akhiri sesi kiosk (oleh staff) berdasarkan id sesi.
@staff_permission_required("kiosk.change_kiosksession")
@require_POST
def staff_kiosk_end_session(request, pk: int):
    # Ambil sesi atau 404.
    session = get_object_or_404(KioskSession, pk=pk)
    try:
        # Akhiri sesi lewat service (update status + status workstation).
        end_session(session_id=session.pk, actor=request.user)
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, "Sesi berhasil diakhiri.")
    return redirect("staff_kiosk_dashboard")


# Aksi POST perpanjang sesi kiosk aktif selama sejumlah menit.
@staff_permission_required("kiosk.change_kiosksession")
@require_POST
def staff_kiosk_extend_session(request, pk: int):
    # Ambil sesi atau 404.
    session = get_object_or_404(KioskSession, pk=pk)
    try:
        # Perpanjang via service; menit diambil dari POST (default 15).
        extend_session(
            session_id=session.pk,
            minutes=request.POST.get("minutes", 15),
            actor=request.user,
        )
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, "Sesi berhasil diperpanjang.")
    return redirect("staff_kiosk_dashboard")


# Helper penerjemah kode error booking ke pesan (delegasi ke mapping umum).
def _booking_error_message(code: str) -> str:
    return _error_message(code)


# Aksi POST anggota membuat booking workstation.
@login_required
@require_POST
def member_booking_create(request):
    # Ambil profil patron milik user yang login.
    patron = getattr(request.user, "patron", None)
    # User tanpa profil patron tidak boleh membuat booking.
    if patron is None:
        raise PermissionDenied
    # Validasi form booking.
    form = BookingForm(request.POST)
    # Bila invalid -> flash error pertama lalu kembali ke akun anggota.
    if not form.is_valid():
        first_errors = next(iter(form.errors.values()))
        messages.error(request, str(first_errors[0]))
        return redirect("member_account")
    # Ambil start_at dan durasi tervalidasi.
    start_at = form.cleaned_data["start_at"]
    duration = form.cleaned_data["duration_minutes"]
    try:
        # Buat booking: end_at = start_at + durasi.
        create_booking(
            workstation_id=form.cleaned_data["workstation"].pk,
            patron=patron,
            start_at=start_at,
            end_at=start_at + timedelta(minutes=duration),
            actor=request.user,
        )
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _booking_error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, "Booking workstation berhasil dibuat.")
    return redirect("member_account")


# Aksi POST anggota membatalkan booking miliknya sendiri.
@login_required
@require_POST
def member_booking_cancel(request, pk: int):
    # Ambil profil patron user.
    patron = getattr(request.user, "patron", None)
    # User non-anggota ditolak.
    if patron is None:
        raise PermissionDenied
    # Pastikan booking milik patron ini (jika bukan -> 404).
    booking = get_object_or_404(WorkstationBooking, pk=pk, patron=patron)
    try:
        # Batalkan booking lewat service.
        cancel_booking(booking_id=booking.pk, actor=request.user)
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _booking_error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, "Booking berhasil dibatalkan.")
    return redirect("member_account")


# Aksi POST staff membatalkan booking mana pun.
@staff_permission_required("kiosk.change_kiosksession")
@require_POST
def staff_kiosk_cancel_booking(request, pk: int):
    # Ambil booking atau 404.
    booking = get_object_or_404(WorkstationBooking, pk=pk)
    try:
        # Batalkan booking via service.
        cancel_booking(booking_id=booking.pk, actor=request.user)
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _booking_error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, "Booking berhasil dibatalkan.")
    return redirect("staff_kiosk_dashboard")


# Aksi POST anggota masuk antrean booking untuk slot yang sudah penuh dipesan.
@login_required
@require_POST
def member_waitlist_create(request):
    # Ambil profil patron milik user yang login.
    patron = getattr(request.user, "patron", None)
    # User tanpa profil patron tidak boleh masuk antrean.
    if patron is None:
        raise PermissionDenied
    # Validasi form antrean booking.
    form = WaitlistForm(request.POST)
    # Bila invalid -> flash error pertama lalu kembali ke akun anggota.
    if not form.is_valid():
        first_errors = next(iter(form.errors.values()))
        messages.error(request, str(first_errors[0]))
        return redirect("member_account")
    # Ambil start_at dan durasi tervalidasi.
    start_at = form.cleaned_data["start_at"]
    duration = form.cleaned_data["duration_minutes"]
    try:
        # Masuk antrean: end_at = start_at + durasi.
        join_waitlist(
            workstation_id=form.cleaned_data["workstation"].pk,
            patron=patron,
            start_at=start_at,
            end_at=start_at + timedelta(minutes=duration),
            actor=request.user,
        )
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _booking_error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, "Berhasil masuk antrean booking workstation.")
    return redirect("member_account")


# Aksi POST anggota membatalkan entri antrean booking miliknya sendiri.
@login_required
@require_POST
def member_waitlist_cancel(request, pk: int):
    # Ambil profil patron user.
    patron = getattr(request.user, "patron", None)
    # User non-anggota ditolak.
    if patron is None:
        raise PermissionDenied
    try:
        # Batalkan antrean lewat service (kepemilikan diperiksa di service).
        cancel_waitlist(waitlist_id=pk, actor=request.user, patron=patron)
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _booking_error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, "Antrean booking berhasil dibatalkan.")
    return redirect("member_account")


# Aksi POST staff membatalkan entri antrean booking mana pun.
@staff_permission_required("kiosk.change_kiosksession")
@require_POST
def staff_kiosk_cancel_waitlist(request, pk: int):
    try:
        # Batalkan antrean lewat service.
        cancel_waitlist(waitlist_id=pk, actor=request.user)
    # Error domain -> flash error.
    except KioskError as exc:
        messages.error(request, _booking_error_message(exc.code))
    # Sukses -> flash sukses.
    else:
        messages.success(request, "Antrean booking berhasil dibatalkan.")
    return redirect("staff_kiosk_dashboard")

# Import hashlib untuk hash SHA-256 token agen.
import hashlib

# Import secrets untuk generate token acak aman.
import secrets

# Import utilitas waktu untuk perhitungan batas tanggal/hari.
from datetime import datetime, time, timedelta

# Import transaction untuk transaksi atomik dan select_for_update.
from django.db import IntegrityError, transaction

# Import timezone untuk waktu lokal/aware.
from django.utils import timezone

# Import log_action untuk audit trail.
from core.audit import log_action

# Import model kiosk yang dikelola service ini.
from .models import (
    AgentCommand,
    BookingWaitlist,
    KioskPolicy,
    KioskSession,
    Workstation,
    WorkstationBooking,
)

# TTL perintah PENDING (detik) sebelum ditandai FAILED jika belum diambil agen.
COMMAND_TTL_SECONDS = 300
# Durasi minimum satu booking (menit).
MIN_BOOKING_MINUTES = 15
# Durasi maksimum satu booking (menit).
MAX_BOOKING_MINUTES = 240
# Lama penawaran slot ke anggota terdepan di antrean booking (menit).
WAITLIST_OFFER_MINUTES = 30


# Exception domain kiosk yang membawa kode error (dipetakan ke pesan di view/API).
class KioskError(Exception):
    def __init__(self, code: str):
        # Simpan kode error sebagai atribut.
        self.code = code
        # Teruskan kode sebagai argumen pesan Exception bawaan.
        super().__init__(code)


# Helper hash token agen dengan SHA-256 hex (64 karakter).
def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# Hitung total detik pemakaian sesi patron pada hari lokal `today`.
def _used_seconds_today(patron, current, today) -> float:
    # Batas awal hari lokal dan awal hari berikutnya.
    day_start = timezone.make_aware(
        datetime.combine(today, time.min),
        timezone.get_current_timezone(),
    )
    day_end = day_start + timedelta(days=1)
    # Akumulasi detik pemakaian sesi patron hari ini.
    used_seconds = 0.0
    sessions = KioskSession.objects.filter(
        patron=patron, started_at__gte=day_start, started_at__lt=day_end
    )
    for item in sessions:
        # Akhir efektif sesi: ended_at (atau sekarang) dan dibatasi ends_at.
        end_at = item.ended_at or current
        end_at = min(end_at, item.ends_at)
        # Hanya hitung durasi positif.
        if end_at > item.started_at:
            used_seconds += (end_at - item.started_at).total_seconds()
    return used_seconds


# Ambil kebijakan aktif "default"; buat otomatis bila belum ada.
def get_active_policy() -> KioskPolicy:
    policy, _ = KioskPolicy.objects.get_or_create(name="default")
    return policy


# Buat workstation baru dan generate token agen plaintext (hanya hash yang disimpan).
def create_workstation(*, name: str, code: str, location: str = "", actor):
    # Trim input nama/kode/lokasi.
    clean_name = (name or "").strip()
    clean_code = (code or "").strip()
    clean_location = (location or "").strip()
    # Nama dan kode wajib tidak kosong.
    if not clean_name or not clean_code:
        raise KioskError("invalid_input")
    # Generate token acak URL-safe 32 byte.
    token = secrets.token_urlsafe(32)
    # Transaksi atomik untuk cek duplikat + create + audit.
    with transaction.atomic():
        # Tolak bila kode sudah dipakai workstation lain.
        if Workstation.objects.filter(code=clean_code).exists():
            raise KioskError("code_taken")
        # Buat workstation dengan hash token (plaintext tidak disimpan).
        try:
            workstation = Workstation.objects.create(
                name=clean_name,
                code=clean_code,
                location=clean_location,
                agent_token_hash=_hash_token(token),
            )
        except IntegrityError as exc:
            raise KioskError("code_taken") from exc
        # Catat audit pembuatan workstation.
        log_action(
            actor=actor,
            action="workstation.create",
            entity=workstation,
            metadata={"code": clean_code, "name": clean_name},
        )
    # Kembalikan objek workstation dan token plaintext (ditampilkan sekali ke staff).
    return workstation, token


# Reset token agen: token lama jadi tidak berlaku, kembalikan token baru plaintext.
def reset_workstation_token(*, workstation_id: int, actor) -> str:
    # Generate token baru.
    token = secrets.token_urlsafe(32)
    # Transaksi atomik dengan lock baris workstation.
    with transaction.atomic():
        workstation = Workstation.objects.select_for_update().filter(pk=workstation_id).first()
        # Workstation tidak ada -> error domain.
        if workstation is None:
            raise KioskError("workstation_not_found")
        # Timpa hash token dengan hash token baru.
        workstation.agent_token_hash = _hash_token(token)
        workstation.save(update_fields=["agent_token_hash", "updated_at"])
        # Catat audit reset token.
        log_action(
            actor=actor,
            action="workstation.token_reset",
            entity=workstation,
            metadata={"code": workstation.code},
        )
    # Kembalikan token plaintext baru.
    return token


# Autentikasi agen dari header X-Agent-Token atau Authorization Bearer/Token.
def authenticate_agent(request) -> Workstation | None:
    # Ambil token dari header X-Agent-Token (di-trim).
    token = (request.headers.get("X-Agent-Token") or "").strip()
    # Fallback ke header Authorization bila X-Agent-Token kosong.
    if not token:
        auth = (request.headers.get("Authorization") or "").strip()
        # Cek prefix "Token " atau "Bearer ".
        for prefix in ("Token ", "Bearer "):
            if auth.startswith(prefix):
                # Ambil bagian setelah prefix.
                token = auth[len(prefix):].strip()
                break
    # Token tetap kosong -> gagal auth.
    if not token:
        return None
    # Cari workstation aktif yang hash token-nya cocok.
    return Workstation.objects.filter(
        agent_token_hash=_hash_token(token), is_active=True
    ).first()


# Petugas mengirim perintah ke workstation (dibuat status PENDING menunggu heartbeat agen).
def issue_command(*, workstation_id: int, command: str, actor, payload: dict | None = None) -> AgentCommand:
    # Tolak perintah yang tidak ada di enum Command.
    if command not in AgentCommand.Command.values:
        raise KioskError("invalid_command")
    # Transaksi atomik dengan lock workstation.
    with transaction.atomic():
        workstation = Workstation.objects.select_for_update().filter(pk=workstation_id).first()
        # Workstation tidak ada.
        if workstation is None:
            raise KioskError("workstation_not_found")
        # Workstation nonaktif tidak boleh dikirimi perintah.
        if not workstation.is_active:
            raise KioskError("workstation_inactive")
        # Workstation harus online (heartbeat <= 120 detik) agar perintah bisa diambil.
        if not workstation.is_online:
            raise KioskError("workstation_offline")
        # Buat entri perintah PENDING.
        entry = AgentCommand.objects.create(
            workstation=workstation,
            command=command,
            payload=payload or {},
            issued_by=actor,
        )
        # Catat audit pengiriman perintah.
        log_action(
            actor=actor,
            action="command.issue",
            entity=entry,
            metadata={"workstation": workstation.code, "command": command},
        )
    return entry


# Tandai sesi ACTIVE sebagai EXPIRED bila sudah lewat ends_at; kembalikan True bila berubah.
def expire_session_if_needed(session, now=None, *, actor=None, workstation=None) -> bool:
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Hanya proses sesi yang benar-benar ACTIVE dan belum ended.
    if session.status != KioskSession.Status.ACTIVE or session.ended_at is not None:
        return False
    # Belum lewat batas waktu -> tidak ada perubahan.
    if session.ends_at > current:
        return False
    # Tandai sesi EXPIRED dan ended_at diset sama dengan ends_at.
    session.status = KioskSession.Status.EXPIRED
    session.ended_at = session.ends_at
    session.save(update_fields=["status", "ended_at", "updated_at"])
    # Ambil workstation (kunci barisnya bila belum diberikan pemanggil).
    ws = workstation or Workstation.objects.select_for_update().get(pk=session.workstation_id)
    # Bila workstation masih IN_SESSION -> kembalikan ke ONLINE.
    if ws.status == Workstation.Status.IN_SESSION:
        ws.status = Workstation.Status.ONLINE
        ws.save(update_fields=["status", "updated_at"])
    # Catat audit kedaluwarsa sesi.
    log_action(
        actor=actor,
        action="session.expire",
        entity=session,
        metadata={"workstation": ws.code},
    )
    return True


# Ambil semua perintah PENDING untuk workstation: yang kedaluwarsa di-FAILED, sisanya di-DELIVERED.
def claim_commands(*, workstation, now=None) -> list[AgentCommand]:
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Transaksi atomik dengan lock workstation agar klaim tidak ganda.
    with transaction.atomic():
        ws = Workstation.objects.select_for_update().get(pk=workstation.pk)
        # Batas waktu: perintah yang dibuat lebih lama dari TTL dianggap kedaluwarsa.
        cutoff = current - timedelta(seconds=COMMAND_TTL_SECONDS)
        # Tandai perintah PENDING yang melewati TTL sebagai FAILED.
        AgentCommand.objects.select_for_update().filter(
            workstation=ws,
            status=AgentCommand.Status.PENDING,
            created_at__lt=cutoff,
        ).update(
            status=AgentCommand.Status.FAILED,
            result="Kedaluwarsa",
            completed_at=current,
        )
        # Ambil sisa perintah PENDING, urut tertua lebih dulu.
        entries = list(
            AgentCommand.objects.select_for_update()
            .filter(workstation=ws, status=AgentCommand.Status.PENDING)
            .order_by("created_at", "id")
        )
        # Tandai setiap perintah yang akan dikirim sebagai DELIVERED.
        for entry in entries:
            entry.status = AgentCommand.Status.DELIVERED
            entry.delivered_at = current
            entry.save(update_fields=["status", "delivered_at"])
        # Kembalikan daftar perintah yang diklaim (untuk dikirim di respons heartbeat).
        return entries


# Agen melaporkan hasil eksekusi perintah (status completed/failed + result).
def ack_command(
    *,
    workstation_id: int,
    command_id: int,
    status: str,
    result: str = "",
    now=None,
) -> AgentCommand:
    # Status ack hanya boleh completed atau failed.
    if status not in (AgentCommand.Status.COMPLETED, AgentCommand.Status.FAILED):
        raise KioskError("invalid_status")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Transaksi atomik dengan lock baris perintah.
    with transaction.atomic():
        # Cari perintah milik workstation ini; selain itu dianggap tidak ada.
        entry = (
            AgentCommand.objects.select_for_update()
            .filter(pk=command_id, workstation_id=workstation_id)
            .first()
        )
        # Perintah tidak ditemukan / bukan milik workstation ini.
        if entry is None:
            raise KioskError("command_not_found")
        # Idempoten: bila sudah completed/failed, kembalikan apa adanya.
        if entry.status in (AgentCommand.Status.COMPLETED, AgentCommand.Status.FAILED):
            return entry
        # Simpan status akhir dan result (dipotong maksimal 2000 karakter).
        entry.status = status
        entry.result = (result or "")[:2000]
        # Pastikan delivered_at terisi dan catat completed_at.
        entry.delivered_at = entry.delivered_at or current
        entry.completed_at = current
        entry.save(
            update_fields=["status", "result", "delivered_at", "completed_at"]
        )
        # Catat audit ack perintah.
        log_action(
            actor=None,
            action="command.ack",
            entity=entry,
            metadata={"workstation_id": workstation_id, "status": status},
        )
    return entry


# Mulai sesi kiosk baru pada workstation untuk anggota (member_no) atau tamu.
def start_session(
    *,
    workstation_id: int,
    member_no: str = "",
    guest_name: str = "",
    duration_minutes: int | None = None,
    actor,
    now=None,
) -> KioskSession:
    # Parameter waktu harus timezone-aware bila diberikan.
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    # Waktu acuan dan tanggal lokal untuk cek masa berlaku/kuota.
    current = now or timezone.now()
    today = timezone.localdate(current)
    # Ambil kebijakan aktif.
    policy = get_active_policy()
    # Tentukan durasi: default policy bila kosong, atau cast integer.
    if duration_minutes in (None, ""):
        duration = policy.default_session_minutes
    else:
        try:
            duration = int(duration_minutes)
        except (TypeError, ValueError) as exc:
            raise KioskError("invalid_duration") from exc
    # Durasi harus 1..240 menit.
    if duration < 1 or duration > 240:
        raise KioskError("invalid_duration")
    # Trim input member dan guest.
    clean_member = (member_no or "").strip()
    clean_guest = (guest_name or "").strip()
    # Nama tamu maksimal 100 karakter.
    if len(clean_guest) > 100:
        raise KioskError("guest_name_too_long")

    # Import lokal model Patron untuk menghindari circular import.
    from patrons.models import Patron

    # Transaksi atomik dengan lock workstation.
    with transaction.atomic():
        workstation = Workstation.objects.select_for_update().filter(pk=workstation_id).first()
        # Workstation tidak ada / nonaktif.
        if workstation is None:
            raise KioskError("workstation_not_found")
        if not workstation.is_active:
            raise KioskError("workstation_inactive")
        # Cek sesi ACTIVE yang ada di workstation ini.
        active = (
            KioskSession.objects.select_for_update()
            .filter(workstation=workstation, status=KioskSession.Status.ACTIVE)
            .first()
        )
        # Bila ada sesi aktif: kedaluwarsakan bila lewat waktu, atau tolak sesi baru.
        if active is not None:
            if active.ends_at <= current:
                expire_session_if_needed(active, current, actor=actor, workstation=workstation)
            else:
                raise KioskError("session_active")
        # Siapkan variabel patron (None untuk sesi tamu).
        patron = None
        # Jika member_no diisi -> validasi anggota.
        if clean_member:
            # Cari patron berdasarkan member_no (dikunci).
            patron = Patron.objects.select_for_update().filter(member_no=clean_member).first()
            # Validasi: ada, aktif, belum kedaluwarsa, tidak dibatasi.
            if patron is None:
                raise KioskError("patron_not_found")
            if not patron.is_active:
                raise KioskError("patron_inactive")
            if patron.membership_expires_at < today:
                raise KioskError("patron_expired")
            if patron.has_active_restriction(today):
                raise KioskError("patron_restricted")
            # Cek kuota harian bila policy menetapkan batas > 0.
            if policy.max_daily_minutes_per_patron > 0:
                # Hitung pemakaian sesi patron hari ini dengan helper bersama.
                used_seconds = _used_seconds_today(patron, current, today)
                # Tolak bila pemakaian + durasi baru melebihi kuota harian.
                if used_seconds + duration * 60 > policy.max_daily_minutes_per_patron * 60:
                    raise KioskError("daily_quota_exceeded")
        # Selain itu -> sesi tamu.
        else:
            # Tamu ditolak bila policy allow_guest False.
            if not policy.allow_guest:
                raise KioskError("guest_not_allowed")
            # Fallback nama tamu "Tamu" bila kosong.
            clean_guest = clean_guest or "Tamu"
        # Cek booking aktif yang sedang berlangsung di workstation ini.
        matched_booking = (
            WorkstationBooking.objects.select_for_update()
            .filter(
                workstation=workstation,
                status=WorkstationBooking.Status.BOOKED,
                start_at__lte=current,
                end_at__gt=current,
            )
            .first()
        )
        # Bila ada booking & bukan milik patron ini (atau sesi tamu) -> tolak.
        if matched_booking is not None and (
            patron is None or matched_booking.patron_id != patron.pk
        ):
            raise KioskError("workstation_booked")
        # Batasi durasi sesi yang memenuhi booking agar tidak melewati akhir slot booking.
        session_end = current + timedelta(minutes=duration)
        if matched_booking is not None and session_end > matched_booking.end_at:
            raise KioskError("invalid_duration")
        # Tolak sesi walk-in yang akan menabrak booking lain yang akan datang.
        upcoming = WorkstationBooking.objects.filter(
            workstation=workstation,
            status=WorkstationBooking.Status.BOOKED,
            start_at__lt=session_end,
            end_at__gt=current,
        )
        if matched_booking is not None:
            upcoming = upcoming.exclude(pk=matched_booking.pk)
        if upcoming.exists():
            raise KioskError("workstation_booked_soon")
        # Buat sesi baru dengan ends_at = sekarang + durasi.
        session = KioskSession.objects.create(
            workstation=workstation,
            patron=patron,
            guest_name="" if patron is not None else clean_guest,
            started_at=current,
            ends_at=session_end,
            status=KioskSession.Status.ACTIVE,
        )
        # Set status workstation menjadi IN_SESSION.
        workstation.status = Workstation.Status.IN_SESSION
        workstation.save(update_fields=["status", "updated_at"])
        # Bila sesi memenuhi booking -> update booking dan audit fulfill.
        if matched_booking is not None:
            matched_booking.status = WorkstationBooking.Status.FULFILLED
            matched_booking.fulfilled_session = session
            matched_booking.save(
                update_fields=["status", "fulfilled_session", "updated_at"]
            )
            log_action(
                actor=actor,
                action="booking.fulfill",
                entity=matched_booking,
                metadata={"session_id": session.pk, "workstation": workstation.code},
            )
        # Catat audit mulai sesi beserta detail durasi dan identitas pemakai.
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


# Akhiri sesi kiosk aktif secara manual (staff) dan kembalikan workstation ke ONLINE.
def end_session(*, session_id: int, actor, now=None) -> KioskSession:
    # Parameter waktu harus timezone-aware bila diberikan.
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Transaksi atomik dengan lock sesi.
    with transaction.atomic():
        session = KioskSession.objects.select_for_update().filter(pk=session_id).first()
        # Sesi tidak ada.
        if session is None:
            raise KioskError("session_not_found")
        # Hanya sesi ACTIVE yang belum ended yang bisa diakhiri.
        if session.status != KioskSession.Status.ACTIVE or session.ended_at is not None:
            raise KioskError("session_already_ended")
        # Tandai sesi ENDED dengan ended_at = sekarang.
        session.ended_at = current
        session.status = KioskSession.Status.ENDED
        session.save(update_fields=["ended_at", "status", "updated_at"])
        # Kembalikan workstation dari IN_SESSION ke ONLINE.
        workstation = Workstation.objects.select_for_update().get(pk=session.workstation_id)
        if workstation.status == Workstation.Status.IN_SESSION:
            workstation.status = Workstation.Status.ONLINE
            workstation.save(update_fields=["status", "updated_at"])
        # Catat audit akhir sesi.
        log_action(
            actor=actor,
            action="session.end",
            entity=session,
            metadata={"workstation": workstation.code},
        )
    return session


# Perpanjang sesi kiosk aktif selama `minutes` menit (1..240).
def extend_session(*, session_id: int, minutes: int, actor, now=None) -> KioskSession:
    # Parameter waktu harus timezone-aware bila diberikan.
    if now is not None and timezone.is_naive(now):
        raise ValueError("now must be timezone-aware")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Konversi menit ke integer, gagal -> invalid_duration.
    try:
        extra = int(minutes)
    except (TypeError, ValueError) as exc:
        raise KioskError("invalid_duration") from exc
    # Perpanjangan harus 1..240 menit.
    if extra < 1 or extra > 240:
        raise KioskError("invalid_duration")
    # Transaksi atomik; kunci workstation lalu sesi agar urutan lock konsisten.
    with transaction.atomic():
        workstation_id = (
            KioskSession.objects.filter(pk=session_id)
            .values_list("workstation_id", flat=True)
            .first()
        )
        if workstation_id is None:
            raise KioskError("session_not_found")
        Workstation.objects.select_for_update().get(pk=workstation_id)
        session = KioskSession.objects.select_for_update().filter(pk=session_id).first()
        # Sesi tidak ada.
        if session is None:
            raise KioskError("session_not_found")
        # Sesi harus ACTIVE dan belum ended.
        if session.status != KioskSession.Status.ACTIVE or session.ended_at is not None:
            raise KioskError("session_already_ended")
        # Sesi yang sudah melewati ends_at tidak bisa diperpanjang.
        if current >= session.ends_at:
            raise KioskError("session_expired")
        # Cek ulang kuota harian anggota bila policy menetapkan batas > 0.
        if session.patron_id is not None:
            policy = get_active_policy()
            if policy.max_daily_minutes_per_patron > 0:
                today = timezone.localdate(current)
                # Pemakaian hari ini + menit tambahan tidak boleh melebihi kuota.
                used_seconds = _used_seconds_today(session.patron, current, today)
                if used_seconds + extra * 60 > policy.max_daily_minutes_per_patron * 60:
                    raise KioskError("daily_quota_exceeded")
        # Tolak perpanjangan yang melewati booking aktif berikutnya.
        new_ends_at = session.ends_at + timedelta(minutes=extra)
        if WorkstationBooking.objects.filter(
            workstation_id=workstation_id,
            status=WorkstationBooking.Status.BOOKED,
            start_at__lt=new_ends_at,
            end_at__gt=current,
        ).exists():
            raise KioskError("workstation_booked_soon")
        # Geser ends_at dan akumulasikan extended_minutes.
        session.ends_at = new_ends_at
        session.extended_minutes += extra
        session.save(update_fields=["ends_at", "extended_minutes", "updated_at"])
        # Catat audit perpanjangan sesi.
        log_action(
            actor=actor,
            action="session.extend",
            entity=session,
            metadata={"minutes": extra},
        )
    return session


# Helper validasi nilai waktu harus timezone-aware.
def _validate_aware(value, name: str = "time"):
    if value is not None and timezone.is_naive(value):
        raise ValueError(f"{name} must be timezone-aware")


# Buat booking workstation oleh anggota untuk slot start_at..end_at.
def create_booking(
    *,
    workstation_id: int,
    patron,
    start_at,
    end_at,
    actor,
    now=None,
) -> WorkstationBooking:
    # Validasi semua waktu aware.
    _validate_aware(now, "now")
    _validate_aware(start_at, "start_at")
    _validate_aware(end_at, "end_at")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Booking tidak boleh mulai di masa lalu.
    if start_at < current:
        raise KioskError("booking_past")
    # Durasi harus 15..240 menit.
    duration = end_at - start_at
    if (
        duration < timedelta(minutes=MIN_BOOKING_MINUTES)
        or duration > timedelta(minutes=MAX_BOOKING_MINUTES)
    ):
        raise KioskError("invalid_booking_duration")
    # Tanggal lokal untuk cek masa berlaku/restriction.
    today = timezone.localdate(current)
    # Import lokal model Patron.
    from patrons.models import Patron

    # Transaksi atomik.
    with transaction.atomic():
        workstation = Workstation.objects.select_for_update().filter(pk=workstation_id).first()
        # Validasi workstation ada dan aktif.
        if workstation is None:
            raise KioskError("workstation_not_found")
        if not workstation.is_active:
            raise KioskError("workstation_inactive")
        # Kunci baris patron dan validasi statusnya.
        locked_patron = Patron.objects.select_for_update().filter(pk=patron.pk).first()
        if locked_patron is None:
            raise KioskError("patron_not_found")
        if not locked_patron.is_active:
            raise KioskError("patron_inactive")
        if locked_patron.membership_expires_at < today:
            raise KioskError("patron_expired")
        if locked_patron.has_active_restriction(today):
            raise KioskError("patron_restricted")
        # Tolak bila slot overlap dengan sesi kiosk yang sedang aktif (walk-in).
        if KioskSession.objects.filter(
            workstation=workstation,
            status=KioskSession.Status.ACTIVE,
            started_at__lt=end_at,
            ends_at__gt=start_at,
        ).exists():
            raise KioskError("workstation_in_use")
        # Cek bentrok dengan booking lain di workstation yang sama (overlap interval).
        if WorkstationBooking.objects.filter(
            workstation=workstation,
            status=WorkstationBooking.Status.BOOKED,
            start_at__lt=end_at,
            end_at__gt=start_at,
        ).exists():
            raise KioskError("booking_conflict")
        # Cek bentrok dengan booking lain milik patron yang sama.
        if WorkstationBooking.objects.filter(
            patron=locked_patron,
            status=WorkstationBooking.Status.BOOKED,
            start_at__lt=end_at,
            end_at__gt=start_at,
        ).exists():
            raise KioskError("patron_booking_conflict")
        # Buat booking berstatus default BOOKED.
        booking = WorkstationBooking.objects.create(
            workstation=workstation,
            patron=locked_patron,
            start_at=start_at,
            end_at=end_at,
            created_by=actor,
        )
        # Catat audit pembuatan booking.
        log_action(
            actor=actor,
            action="booking.create",
            entity=booking,
            metadata={
                "workstation": workstation.code,
                "member_no": locked_patron.member_no,
                "start_at": start_at.isoformat(),
                "end_at": end_at.isoformat(),
            },
        )
    return booking


# Batalkan booking berstatus BOOKED (oleh anggota atau staff).
def cancel_booking(*, booking_id: int, actor, now=None) -> WorkstationBooking:
    # Validasi waktu aware.
    _validate_aware(now, "now")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Transaksi atomik dengan lock booking.
    with transaction.atomic():
        booking = (
            WorkstationBooking.objects.select_for_update().filter(pk=booking_id).first()
        )
        # Booking tidak ada.
        if booking is None:
            raise KioskError("booking_not_found")
        # Hanya booking berstatus BOOKED yang bisa dibatalkan.
        if booking.status != WorkstationBooking.Status.BOOKED:
            raise KioskError("booking_not_cancellable")
        # Tandai CANCELLED dan catat waktu pembatalan.
        booking.status = WorkstationBooking.Status.CANCELLED
        booking.cancelled_at = current
        booking.save(update_fields=["status", "cancelled_at", "updated_at"])
        # Catat audit pembatalan booking.
        log_action(actor=actor, action="booking.cancel", entity=booking)
        # Tawarkan slot yang dilepas ke antrean booking paling awal (best-effort).
        _safe_offer_waitlist(booking=booking, actor=actor, now=current)
    return booking


# Tandai semua booking BOOKED yang sudah lewat end_at sebagai EXPIRED; kembalikan jumlahnya.
def expire_missed_bookings(*, now=None) -> int:
    # Validasi waktu aware.
    _validate_aware(now, "now")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Transaksi atomik dengan lock booking terkait.
    with transaction.atomic():
        bookings = list(
            WorkstationBooking.objects.select_for_update().filter(
                status=WorkstationBooking.Status.BOOKED, end_at__lte=current
            )
        )
        # Ubah tiap booking menjadi EXPIRED dan catat audit.
        for booking in bookings:
            booking.status = WorkstationBooking.Status.EXPIRED
            booking.save(update_fields=["status", "updated_at"])
            log_action(actor=None, action="booking.expire", entity=booking)
            # Tawarkan slot yang kedaluwarsa ke antrean booking paling awal (best-effort).
            _safe_offer_waitlist(booking=booking, actor=None, now=current)
    # Kembalikan jumlah booking yang kedaluwarsa.
    return len(bookings)


# ===== Antrean booking (waitlist) =====


# Panggil penawaran slot ke antrean secara aman (error tidak menggagalkan pembatalan booking).
def _safe_offer_waitlist(*, booking, actor=None, now=None):
    try:
        offer_waitlist_for_slot(
            workstation_id=booking.workstation_id,
            start_at=booking.start_at,
            end_at=booking.end_at,
            actor=actor,
            now=now,
        )
    except Exception:  # noqa: BLE001 - penawaran antrean bersifat best-effort
        # Abaikan error: pembatalan/kedaluwarsa booking tetap dianggap sukses.
        return


# Anggota masuk antrean booking untuk slot yang sudah penuh dipesan anggota lain.
def join_waitlist(
    *,
    workstation_id: int,
    patron,
    start_at,
    end_at,
    actor,
    now=None,
) -> BookingWaitlist:
    # Validasi semua waktu aware.
    _validate_aware(now, "now")
    _validate_aware(start_at, "start_at")
    _validate_aware(end_at, "end_at")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Antrean tidak boleh mulai di masa lalu.
    if start_at < current:
        raise KioskError("booking_past")
    # Durasi slot harus 15..240 menit.
    duration = end_at - start_at
    if (
        duration < timedelta(minutes=MIN_BOOKING_MINUTES)
        or duration > timedelta(minutes=MAX_BOOKING_MINUTES)
    ):
        raise KioskError("invalid_booking_duration")
    # Tanggal lokal untuk cek masa berlaku/restriction.
    today = timezone.localdate(current)
    # Import lokal model Patron.
    from patrons.models import Patron

    # Transaksi atomik dengan lock workstation & patron.
    with transaction.atomic():
        workstation = Workstation.objects.select_for_update().filter(pk=workstation_id).first()
        # Validasi workstation ada dan aktif.
        if workstation is None:
            raise KioskError("workstation_not_found")
        if not workstation.is_active:
            raise KioskError("workstation_inactive")
        # Kunci baris patron dan validasi kelayakannya.
        locked_patron = Patron.objects.select_for_update().filter(pk=patron.pk).first()
        if locked_patron is None:
            raise KioskError("patron_not_found")
        if not locked_patron.is_active:
            raise KioskError("patron_inactive")
        if locked_patron.membership_expires_at < today:
            raise KioskError("patron_expired")
        if locked_patron.has_active_restriction(today):
            raise KioskError("patron_restricted")
        # Antrean hanya masuk akal bila slot sudah dipesan (BOOKED) yang overlap.
        if not WorkstationBooking.objects.filter(
            workstation=workstation,
            status=WorkstationBooking.Status.BOOKED,
            start_at__lt=end_at,
            end_at__gt=start_at,
        ).exists():
            raise KioskError("slot_available")
        # Tolak duplikat antrean aktif yang overlap milik patron yang sama.
        if BookingWaitlist.objects.filter(
            patron=locked_patron,
            status__in=(BookingWaitlist.Status.WAITING, BookingWaitlist.Status.OFFERED),
            start_at__lt=end_at,
            end_at__gt=start_at,
        ).exists():
            raise KioskError("already_waitlisted")
        # Buat entri antrean berstatus default WAITING.
        entry = BookingWaitlist.objects.create(
            workstation=workstation,
            patron=locked_patron,
            start_at=start_at,
            end_at=end_at,
            created_by=actor,
        )
        # Catat audit masuk antrean.
        log_action(
            actor=actor,
            action="waitlist.join",
            entity=entry,
            metadata={
                "workstation": workstation.code,
                "member_no": locked_patron.member_no,
                "start_at": start_at.isoformat(),
                "end_at": end_at.isoformat(),
            },
        )
    return entry


# Batalkan entri antrean booking (oleh anggota pemilik atau petugas).
def cancel_waitlist(*, waitlist_id: int, actor, patron=None, now=None) -> BookingWaitlist:
    # Validasi waktu aware.
    _validate_aware(now, "now")
    # Transaksi atomik dengan lock entri antrean.
    with transaction.atomic():
        entry = BookingWaitlist.objects.select_for_update().filter(pk=waitlist_id).first()
        # Entri tidak ada, atau bukan milik patron yang diminta -> dianggap tidak ditemukan.
        if entry is None or (patron is not None and entry.patron_id != patron.pk):
            raise KioskError("waitlist_not_found")
        # Hanya antrean waiting/offered yang bisa dibatalkan.
        if entry.status not in (
            BookingWaitlist.Status.WAITING,
            BookingWaitlist.Status.OFFERED,
        ):
            raise KioskError("waitlist_not_cancellable")
        # Tandai CANCELLED dan catat audit.
        entry.status = BookingWaitlist.Status.CANCELLED
        entry.save(update_fields=["status", "updated_at"])
        log_action(actor=actor, action="waitlist.cancel", entity=entry)
    return entry


# Tawarkan slot yang dilepas ke entri antrean WAITING paling awal yang overlap.
def offer_waitlist_for_slot(
    *,
    workstation_id: int,
    start_at,
    end_at,
    actor=None,
    now=None,
) -> BookingWaitlist | None:
    # Validasi semua waktu aware.
    _validate_aware(now, "now")
    _validate_aware(start_at, "start_at")
    _validate_aware(end_at, "end_at")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Transaksi atomik dengan lock entri antrean terdepan.
    with transaction.atomic():
        entry = (
            BookingWaitlist.objects.select_for_update()
            .filter(
                workstation_id=workstation_id,
                status=BookingWaitlist.Status.WAITING,
                start_at__lt=end_at,
                end_at__gt=start_at,
            )
            .order_by("created_at", "id")
            .first()
        )
        # Tidak ada antrean yang cocok -> tidak ada penawaran.
        if entry is None:
            return None
        # Ubah status menjadi OFFERED dengan batas waktu penawaran.
        entry.status = BookingWaitlist.Status.OFFERED
        entry.offered_until = current + timedelta(minutes=WAITLIST_OFFER_MINUTES)
        entry.save(update_fields=["status", "offered_until", "updated_at"])
        # Catat audit penawaran slot.
        log_action(
            actor=actor,
            action="waitlist.offer",
            entity=entry,
            metadata={
                "workstation_id": workstation_id,
                "offered_until": entry.offered_until.isoformat(),
            },
        )
    return entry


# Tandai penawaran antrean yang lewat offered_until sebagai EXPIRED; kembalikan jumlahnya.
def expire_waitlist_offers(now=None) -> int:
    # Validasi waktu aware.
    _validate_aware(now, "now")
    # Waktu acuan (default sekarang).
    current = now or timezone.now()
    # Transaksi atomik dengan lock entri OFFERED yang sudah lewat batas.
    with transaction.atomic():
        entries = list(
            BookingWaitlist.objects.select_for_update().filter(
                status=BookingWaitlist.Status.OFFERED,
                offered_until__lte=current,
            )
        )
        # Ubah tiap penawaran menjadi EXPIRED dan catat audit.
        for entry in entries:
            entry.status = BookingWaitlist.Status.EXPIRED
            entry.save(update_fields=["status", "updated_at"])
            log_action(actor=None, action="waitlist.expire", entity=entry)
    # Kembalikan jumlah penawaran yang kedaluwarsa.
    return len(entries)

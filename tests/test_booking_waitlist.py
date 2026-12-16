from datetime import date, datetime, timedelta

import pytest
from django.contrib.auth.models import Group, User
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import AuditLog
from core.roles import ensure_roles
from kiosk.models import BookingWaitlist
from kiosk.services import (
    KioskError,
    cancel_booking,
    cancel_waitlist,
    create_booking,
    create_workstation,
    expire_missed_bookings,
    expire_waitlist_offers,
    join_waitlist,
    offer_waitlist_for_slot,
)
from patrons.models import Patron


def make_patron(member_no="W001"):
    user = User.objects.create_user(
        member_no, email=f"{member_no.lower()}@example.id", password="rahasia123"
    )
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=f"Anggota {member_no}",
        email=f"{member_no.lower()}@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
    )


def make_staff(username="petugas", role="Petugas Kiosk"):
    ensure_roles()
    staff = User.objects.create_user(username, password="x", is_staff=True)
    staff.groups.add(Group.objects.get(name=role))
    return User.objects.get(pk=staff.pk)


def make_workstation(code="PC-W1", location="Lantai 1"):
    staff, _ = User.objects.get_or_create(
        username="pembuat-wl", defaults={"is_staff": True, "password": "x"}
    )
    ws, _ = create_workstation(name=f"PC {code}", code=code, location=location, actor=staff)
    return ws


def aware(year=2026, month=12, day=16, hour=8, minute=0):
    return timezone.make_aware(datetime(year, month, day, hour, minute))


@pytest.mark.django_db
def test_join_waitlist_requires_conflict_and_validates_inputs():
    staff = make_staff()
    ws = make_workstation("PC-W1")
    other_ws = make_workstation("PC-W2")
    patron = make_patron("W001")
    other = make_patron("W002")
    now = aware()
    start = now + timedelta(hours=1)
    end = start + timedelta(hours=1)

    # Belum ada booking yang overlap -> slot masih tersedia.
    with pytest.raises(KioskError) as exc:
        join_waitlist(
            workstation_id=ws.pk, patron=patron, start_at=start, end_at=end,
            actor=staff, now=now,
        )
    assert exc.value.code == "slot_available"

    # Buat booking milik patron lain pada slot yang sama.
    create_booking(
        workstation_id=ws.pk, patron=other, start_at=start, end_at=end, actor=staff, now=now
    )

    entry = join_waitlist(
        workstation_id=ws.pk, patron=patron, start_at=start, end_at=end, actor=staff, now=now
    )
    assert entry.status == BookingWaitlist.Status.WAITING
    assert entry.offered_until is None
    assert entry.created_by == staff
    assert entry.patron == patron
    assert AuditLog.objects.filter(action="waitlist.join", entity_id=str(entry.pk)).exists()

    # Duplikat aktif yang overlap milik patron sama ditolak.
    with pytest.raises(KioskError) as exc:
        join_waitlist(
            workstation_id=ws.pk, patron=patron,
            start_at=start + timedelta(minutes=15),
            end_at=end + timedelta(minutes=15), actor=staff, now=now,
        )
    assert exc.value.code == "already_waitlisted"

    # Validasi waktu & durasi.
    with pytest.raises(ValueError):
        join_waitlist(
            workstation_id=ws.pk, patron=patron,
            start_at=datetime(2026, 12, 16, 10, 0), end_at=end, actor=staff, now=now,
        )
    with pytest.raises(KioskError) as exc:
        join_waitlist(
            workstation_id=ws.pk, patron=patron,
            start_at=now - timedelta(minutes=5), end_at=now + timedelta(hours=1),
            actor=staff, now=now,
        )
    assert exc.value.code == "booking_past"
    with pytest.raises(KioskError) as exc:
        join_waitlist(
            workstation_id=ws.pk, patron=patron, start_at=start,
            end_at=start + timedelta(minutes=10), actor=staff, now=now,
        )
    assert exc.value.code == "invalid_booking_duration"
    with pytest.raises(KioskError) as exc:
        join_waitlist(
            workstation_id=ws.pk, patron=patron, start_at=start,
            end_at=start + timedelta(minutes=241), actor=staff, now=now,
        )
    assert exc.value.code == "invalid_booking_duration"

    # Workstation nonaktif & anggota nonaktif ditolak.
    ws.is_active = False
    ws.save()
    with pytest.raises(KioskError) as exc:
        join_waitlist(
            workstation_id=ws.pk, patron=patron, start_at=start, end_at=end,
            actor=staff, now=now,
        )
    assert exc.value.code == "workstation_inactive"
    patron.is_active = False
    patron.save()
    with pytest.raises(KioskError) as exc:
        join_waitlist(
            workstation_id=other_ws.pk, patron=patron, start_at=start, end_at=end,
            actor=staff, now=now,
        )
    assert exc.value.code == "patron_inactive"


@pytest.mark.django_db
def test_cancel_waitlist_enforces_ownership_and_status():
    staff = make_staff()
    ws = make_workstation("PC-W3")
    other = make_patron("W003")
    patron = make_patron("W004")
    now = aware()
    start = now + timedelta(hours=1)
    end = start + timedelta(hours=1)
    create_booking(
        workstation_id=ws.pk, patron=other, start_at=start, end_at=end, actor=staff, now=now
    )
    entry = join_waitlist(
        workstation_id=ws.pk, patron=patron, start_at=start, end_at=end, actor=staff, now=now
    )

    # Patron lain tidak boleh membatalkan (dilaporkan tidak ditemukan).
    with pytest.raises(KioskError) as exc:
        cancel_waitlist(waitlist_id=entry.pk, actor=other.user, patron=other, now=now)
    assert exc.value.code == "waitlist_not_found"
    entry.refresh_from_db()
    assert entry.status == BookingWaitlist.Status.WAITING

    with pytest.raises(KioskError) as exc:
        cancel_waitlist(waitlist_id=99999, actor=staff, now=now)
    assert exc.value.code == "waitlist_not_found"

    cancelled = cancel_waitlist(
        waitlist_id=entry.pk, actor=patron.user, patron=patron, now=now
    )
    assert cancelled.status == BookingWaitlist.Status.CANCELLED
    assert AuditLog.objects.filter(
        action="waitlist.cancel", entity_id=str(entry.pk)
    ).exists()

    with pytest.raises(KioskError) as exc:
        cancel_waitlist(waitlist_id=entry.pk, actor=staff, now=now)
    assert exc.value.code == "waitlist_not_cancellable"

    # Staff boleh membatalkan entri milik siapa pun (tanpa patron).
    entry2 = BookingWaitlist.objects.create(
        workstation=ws, patron=patron, start_at=start, end_at=end,
        status=BookingWaitlist.Status.OFFERED, offered_until=now + timedelta(minutes=30),
    )
    staff_cancelled = cancel_waitlist(waitlist_id=entry2.pk, actor=staff, now=now)
    assert staff_cancelled.status == BookingWaitlist.Status.CANCELLED


@pytest.mark.django_db
def test_cancel_booking_offers_waitlist_to_earliest_waiting():
    staff = make_staff()
    ws = make_workstation("PC-W5")
    owner = make_patron("W005")
    first = make_patron("W006")
    second = make_patron("W007")
    now = aware()
    start = now + timedelta(hours=1)
    end = start + timedelta(hours=1)
    booking = create_booking(
        workstation_id=ws.pk, patron=owner, start_at=start, end_at=end, actor=staff, now=now
    )
    # Tanpa antrean: pembatalan tetap berjalan tanpa error.
    lonely = create_booking(
        workstation_id=ws.pk, patron=owner, start_at=end, end_at=end + timedelta(hours=1),
        actor=staff, now=now,
    )
    assert cancel_booking(booking_id=lonely.pk, actor=staff, now=now).status == "cancelled"

    join_waitlist(
        workstation_id=ws.pk, patron=first, start_at=start, end_at=end, actor=staff, now=now
    )
    join_waitlist(
        workstation_id=ws.pk, patron=second, start_at=start, end_at=end, actor=staff, now=now
    )

    cancelled = cancel_booking(booking_id=booking.pk, actor=staff, now=now)
    assert cancelled.status == "cancelled"
    entries = list(BookingWaitlist.objects.order_by("created_at", "id"))
    assert entries[0].patron == first
    assert entries[0].status == BookingWaitlist.Status.OFFERED
    assert entries[0].offered_until == now + timedelta(minutes=30)
    assert entries[1].status == BookingWaitlist.Status.WAITING
    assert AuditLog.objects.filter(action="waitlist.offer").exists()


@pytest.mark.django_db
def test_expire_missed_bookings_offers_waitlist_and_offer_expiry():
    staff = make_staff()
    ws = make_workstation("PC-W6")
    owner = make_patron("W008")
    waiting = make_patron("W009")
    now = aware()
    start = now + timedelta(hours=1)
    end = start + timedelta(hours=1)
    create_booking(
        workstation_id=ws.pk, patron=owner, start_at=start, end_at=end, actor=staff, now=now
    )
    entry = join_waitlist(
        workstation_id=ws.pk, patron=waiting, start_at=start, end_at=end, actor=staff, now=now
    )

    expired_at = end + timedelta(minutes=1)
    assert expire_missed_bookings(now=expired_at) == 1
    entry.refresh_from_db()
    assert entry.status == BookingWaitlist.Status.OFFERED
    assert entry.offered_until == expired_at + timedelta(minutes=30)

    # Sebelum batas penawaran -> belum kedaluwarsa.
    assert expire_waitlist_offers(now=entry.offered_until - timedelta(seconds=1)) == 0
    entry.refresh_from_db()
    assert entry.status == BookingWaitlist.Status.OFFERED

    # Tepat/lewat batas -> kedaluwarsa + audit.
    assert expire_waitlist_offers(now=entry.offered_until) == 1
    entry.refresh_from_db()
    assert entry.status == BookingWaitlist.Status.EXPIRED
    assert AuditLog.objects.filter(
        action="waitlist.expire", entity_id=str(entry.pk)
    ).exists()
    assert expire_waitlist_offers(now=entry.offered_until) == 0


@pytest.mark.django_db
def test_offer_waitlist_for_slot_returns_none_when_empty():
    ws = make_workstation("PC-W7")
    now = aware()
    result = offer_waitlist_for_slot(
        workstation_id=ws.pk, start_at=now + timedelta(hours=1),
        end_at=now + timedelta(hours=2), actor=None, now=now,
    )
    assert result is None


@pytest.mark.django_db
def test_member_waitlist_ui_flow(client):
    staff = make_staff("petugas-ui")
    ws = make_workstation("PC-W8")
    other = make_patron("W010")
    patron = make_patron("W011")
    client.force_login(patron.user)

    page = client.get("/akun/")
    assert page.status_code == 200
    assert b'data-testid="waitlist-form"' in page.content
    assert b"waitlist-workstation-select" in page.content
    assert b"waitlist-start-input" in page.content
    assert b"waitlist-duration-input" in page.content
    assert b"waitlist-submit-button" in page.content

    start_dt = timezone.now() + timedelta(hours=3)
    start_str = timezone.localtime(start_dt).strftime("%Y-%m-%dT%H:%M")

    # Slot masih tersedia -> pesan ramah, tidak membuat antrean.
    available = client.post(
        "/akun/booking/antrean/",
        {"workstation": ws.pk, "start_at": start_str, "duration_minutes": 60},
        follow=True,
    )
    assert available.status_code == 200
    assert "masih tersedia" in available.content.decode()
    assert BookingWaitlist.objects.count() == 0

    # Buat booking milik patron lain pada slot tersebut.
    booking_start = aware(2030, 1, 15, 8, 0)
    create_booking(
        workstation_id=ws.pk, patron=other, start_at=booking_start,
        end_at=booking_start + timedelta(hours=1), actor=staff,
        now=booking_start - timedelta(hours=1),
    )
    join_str = timezone.localtime(booking_start).strftime("%Y-%m-%dT%H:%M")
    joined = client.post(
        "/akun/booking/antrean/",
        {"workstation": ws.pk, "start_at": join_str, "duration_minutes": 60},
        follow=True,
    )
    assert joined.status_code == 200
    entry = BookingWaitlist.objects.get(patron=patron)
    assert entry.status == BookingWaitlist.Status.WAITING
    assert b'data-testid="waitlist-cancel-button"' in joined.content

    # Patron lain tidak bisa membatalkan antrean milik patron ini.
    client.force_login(other.user)
    client.post(f"/akun/booking/antrean/{entry.pk}/batalin/")
    entry.refresh_from_db()
    assert entry.status == BookingWaitlist.Status.WAITING

    # Pemilik bisa membatalkan antrean.
    client.force_login(patron.user)
    cancelled = client.post(f"/akun/booking/antrean/{entry.pk}/batalin/", follow=True)
    assert cancelled.status_code == 200
    entry.refresh_from_db()
    assert entry.status == BookingWaitlist.Status.CANCELLED
    assert "dibatalkan" in cancelled.content.decode().lower()

    # Durasi tidak valid ditolak dengan pesan.
    invalid = client.post(
        "/akun/booking/antrean/",
        {"workstation": ws.pk, "start_at": join_str, "duration_minutes": 10},
        follow=True,
    )
    assert invalid.status_code == 200
    assert BookingWaitlist.objects.filter(patron=patron).count() == 1

    # Anonim diarahkan ke halaman login.
    client.logout()
    anon = client.post("/akun/booking/antrean/", {"workstation": ws.pk})
    assert anon.status_code == 302
    assert "/masuk/" in anon.url


@pytest.mark.django_db
def test_staff_dashboard_waitlist_cancel_and_floor_map(client):
    petugas = make_staff("petugas-wl", "Petugas Kiosk")
    ws1 = make_workstation("PC-M1", "Lantai 1")
    ws2 = make_workstation("PC-M2", "Lantai 2")
    ws3 = make_workstation("PC-M3", "Lantai 1")
    ws4 = make_workstation("PC-M4", "")
    patron = make_patron("W012")
    now = timezone.now()
    BookingWaitlist.objects.create(
        workstation=ws1, patron=patron, start_at=now + timedelta(hours=1),
        end_at=now + timedelta(hours=2), status=BookingWaitlist.Status.WAITING,
    )
    BookingWaitlist.objects.create(
        workstation=ws2, patron=patron, start_at=now + timedelta(hours=1),
        end_at=now + timedelta(hours=2), status=BookingWaitlist.Status.OFFERED,
        offered_until=now + timedelta(minutes=30),
    )

    client.force_login(petugas)
    response = client.get("/staf/kiosk/")
    assert response.status_code == 200
    content = response.content
    assert b'data-testid="kiosk-waitlist-list"' in content
    assert b'data-testid="kiosk-waitlist-cancel-button"' in content
    assert b"W012" in content
    assert b"PC-M1" in content
    assert b"Menunggu" in content
    assert b"Ditawarkan" in content

    # Peta PC dikelompokkan berdasarkan lokasi.
    assert b'data-testid="kiosk-floor-map"' in content
    for ws in (ws1, ws2, ws3, ws4):
        assert f'data-testid="kiosk-map-tile-{ws.pk}"'.encode() in content
    floor_map = response.context["floor_map"]
    groups = {group["location"]: [ws.pk for ws in group["workstations"]] for group in floor_map}
    assert set(groups["Lantai 1"]) == {ws1.pk, ws3.pk}
    assert groups["Lantai 2"] == [ws2.pk]
    assert groups["Tanpa lokasi"] == [ws4.pk]

    # Aksi batal staf: wajib izin + POST.
    entry = BookingWaitlist.objects.get(workstation=ws1)
    cancel_url = f"/staf/kiosk/booking/antrean/{entry.pk}/batal/"
    no_perm = User.objects.create_user("stafbiasa-wl", password="x", is_staff=True)
    client.force_login(no_perm)
    assert client.post(cancel_url).status_code == 403

    client.force_login(petugas)
    assert client.get(cancel_url).status_code == 405
    assert client.post(cancel_url).status_code == 302
    entry.refresh_from_db()
    assert entry.status == BookingWaitlist.Status.CANCELLED


@pytest.mark.django_db
def test_waitlist_check_constraint_rejects_non_positive_interval():
    ws = make_workstation("PC-W9")
    patron = make_patron("W013")
    start = aware()
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            BookingWaitlist.objects.create(
                workstation=ws, patron=patron, start_at=start, end_at=start
            )

from datetime import UTC, date, datetime, timedelta

import pytest
from django.contrib.auth.models import Group, User
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models import AuditLog
from core.roles import ensure_roles
from kiosk.models import WorkstationBooking
from kiosk.services import (
    KioskError,
    cancel_booking,
    create_booking,
    create_workstation,
    expire_missed_bookings,
    start_session,
)
from patrons.models import Patron


def make_patron(member_no="M001"):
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


def make_workstation(code="PC-01"):
    staff = User.objects.create_user(f"creator-{code}", password="x", is_staff=True)
    ws, _ = create_workstation(name=f"PC {code}", code=code, location="Lantai 1", actor=staff)
    return ws


@pytest.mark.django_db
def test_create_booking_validates_and_audits():
    staff = make_staff()
    ws = make_workstation()
    patron = make_patron()
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    start = now + timedelta(hours=1)
    end = start + timedelta(hours=2)
    booking = create_booking(
        workstation_id=ws.pk, patron=patron, start_at=start, end_at=end, actor=staff, now=now
    )
    assert booking.status == "booked"
    assert booking.patron == patron
    assert booking.workstation == ws
    assert AuditLog.objects.filter(action="booking.create", entity_id=str(booking.pk)).exists()

    with pytest.raises(KioskError) as exc:
        create_booking(
            workstation_id=ws.pk,
            patron=patron,
            start_at=now - timedelta(minutes=10),
            end_at=now + timedelta(hours=1),
            actor=staff,
            now=now,
        )
    assert exc.value.code == "booking_past"

    with pytest.raises(KioskError) as exc:
        create_booking(
            workstation_id=ws.pk,
            patron=patron,
            start_at=start,
            end_at=start + timedelta(minutes=241),
            actor=staff,
            now=now,
        )
    assert exc.value.code == "invalid_booking_duration"


@pytest.mark.django_db
def test_booking_conflict_and_patron_validation():
    staff = make_staff()
    ws = make_workstation("PC-02")
    other_ws = make_workstation("PC-03")
    p1 = make_patron("M001")
    p2 = make_patron("M002")
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    start = now + timedelta(hours=1)
    end = start + timedelta(hours=1)
    create_booking(
        workstation_id=ws.pk, patron=p1, start_at=start, end_at=end, actor=staff, now=now
    )
    with pytest.raises(KioskError) as exc:
        create_booking(
            workstation_id=ws.pk,
            patron=p2,
            start_at=start + timedelta(minutes=30),
            end_at=end + timedelta(minutes=30),
            actor=staff,
            now=now,
        )
    assert exc.value.code == "booking_conflict"
    with pytest.raises(KioskError) as exc:
        create_booking(
            workstation_id=other_ws.pk,
            patron=p1,
            start_at=start + timedelta(minutes=30),
            end_at=end,
            actor=staff,
            now=now,
        )
    assert exc.value.code == "patron_booking_conflict"

    p2.is_active = False
    p2.save()
    with pytest.raises(KioskError) as exc:
        create_booking(
            workstation_id=other_ws.pk,
            patron=p2,
            start_at=start,
            end_at=end,
            actor=staff,
            now=now,
        )
    assert exc.value.code == "patron_inactive"

    with pytest.raises(KioskError) as exc:
        create_booking(
            workstation_id=other_ws.pk,
            patron=p1,
            start_at=start,
            end_at=end,
            actor=staff,
            now=now,
        )
    assert exc.value.code == "patron_booking_conflict"


@pytest.mark.django_db
def test_cancel_booking_and_expire_missed():
    staff = make_staff()
    ws = make_workstation("PC-04")
    patron = make_patron("M003")
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    start = now + timedelta(hours=1)
    booking = create_booking(
        workstation_id=ws.pk,
        patron=patron,
        start_at=start,
        end_at=start + timedelta(hours=1),
        actor=staff,
        now=now,
    )
    cancelled = cancel_booking(booking_id=booking.pk, actor=staff, now=now)
    assert cancelled.status == "cancelled"
    assert cancelled.cancelled_at == now
    assert AuditLog.objects.filter(action="booking.cancel").exists()
    with pytest.raises(KioskError) as exc:
        cancel_booking(booking_id=booking.pk, actor=staff, now=now)
    assert exc.value.code == "booking_not_cancellable"

    booking2 = create_booking(
        workstation_id=ws.pk,
        patron=patron,
        start_at=start,
        end_at=start + timedelta(hours=1),
        actor=staff,
        now=now,
    )
    count = expire_missed_bookings(now=start + timedelta(hours=2))
    assert count == 1
    booking2.refresh_from_db()
    assert booking2.status == "expired"
    assert AuditLog.objects.filter(action="booking.expire").exists()


@pytest.mark.django_db
def test_start_session_fulfills_matching_booking_and_rejects_conflicting():
    staff = make_staff()
    ws = make_workstation("PC-05")
    p1 = make_patron("M004")
    make_patron("M005")
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    booking = create_booking(
        workstation_id=ws.pk,
        patron=p1,
        start_at=now - timedelta(minutes=5),
        end_at=now + timedelta(hours=1),
        actor=staff,
        now=now - timedelta(hours=2),
    )
    with pytest.raises(KioskError) as exc:
        start_session(workstation_id=ws.pk, member_no="M005", actor=staff, now=now)
    assert exc.value.code == "workstation_booked"

    session = start_session(
        workstation_id=ws.pk, member_no="M004", duration_minutes=30, actor=staff, now=now
    )
    booking.refresh_from_db()
    assert booking.status == "fulfilled"
    assert booking.fulfilled_session_id == session.pk
    assert AuditLog.objects.filter(action="booking.fulfill").exists()


@pytest.mark.django_db
def test_member_booking_views_and_permissions(client):
    staff = make_staff()
    ws = make_workstation("PC-06")
    patron = make_patron("M006")
    other = make_patron("M007")
    client.force_login(patron.user)
    page = client.get("/akun/")
    assert page.status_code == 200
    assert b'data-testid="booking-form"' in page.content
    start = timezone.localtime(timezone.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")
    response = client.post(
        "/akun/booking/",
        {"workstation": ws.pk, "start_at": start, "duration_minutes": 60},
        follow=True,
    )
    assert response.status_code == 200
    booking = WorkstationBooking.objects.get(patron=patron, workstation=ws)
    assert booking.status == "booked"
    assert b'data-testid="booking-cancel-button"' in response.content

    other_booking = create_booking(
        workstation_id=ws.pk,
        patron=other,
        start_at=timezone.now() + timedelta(hours=5),
        end_at=timezone.now() + timedelta(hours=6),
        actor=staff,
    )
    assert client.post(f"/akun/booking/{other_booking.pk}/batalin/").status_code == 404
    assert client.post(f"/akun/booking/{booking.pk}/batalin/", follow=True).status_code == 200
    booking.refresh_from_db()
    assert booking.status == "cancelled"

    client.force_login(staff)
    dashboard = client.get("/staf/kiosk/")
    assert dashboard.status_code == 200
    assert b'data-testid="kiosk-booking-list"' in dashboard.content
    assert client.post(f"/staf/kiosk/booking/{other_booking.pk}/batal/", follow=True).status_code == 200
    other_booking.refresh_from_db()
    assert other_booking.status == "cancelled"


@pytest.mark.django_db
def test_booking_validation_messages_and_anonymous_redirect(client):
    ws = make_workstation("PC-07")
    patron = make_patron("M008")
    client.force_login(patron.user)
    past = (timezone.now() - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    response = client.post(
        "/akun/booking/",
        {"workstation": ws.pk, "start_at": past, "duration_minutes": 60},
        follow=True,
    )
    assert response.status_code == 200
    assert WorkstationBooking.objects.count() == 0
    assert b"lampau" in response.content.lower() or b"masa lalu" in response.content.lower()

    client.logout()
    anon = client.post("/akun/booking/", {"workstation": ws.pk})
    assert anon.status_code == 302
    assert "/masuk/" in anon.url


def main_html(response):
    text = response.content.decode()
    return text.split("<main", 1)[1].split("</main>", 1)[0]


def title_html(response):
    text = response.content.decode()
    if "<title>" not in text:
        return ""
    return text.split("<title>", 1)[1].split("</title>", 1)[0]


@pytest.mark.django_db
def test_booking_markup_is_rendered_inside_main_not_title(client):
    ws = make_workstation("PC-08")
    patron = make_patron("M009")
    staff = make_staff()
    start = timezone.now() + timedelta(hours=2)
    create_booking(
        workstation_id=ws.pk,
        patron=patron,
        start_at=start,
        end_at=start + timedelta(hours=1),
        actor=staff,
    )

    client.force_login(patron.user)
    member_page = client.get("/akun/")
    member_main = main_html(member_page)
    assert 'data-testid="booking-form"' in member_main
    assert 'data-testid="booking-cancel-button"' in member_main
    assert "booking-form" not in title_html(member_page)
    assert "Booking Komputer" not in title_html(member_page)

    client.force_login(staff)
    dashboard = client.get("/staf/kiosk/")
    dash_main = main_html(dashboard)
    assert 'data-testid="kiosk-booking-list"' in dash_main
    assert patron.full_name in dash_main
    assert patron.member_no in dash_main
    assert 'data-testid="kiosk-booking-cancel-button"' in dash_main
    assert "kiosk-booking-list" not in title_html(dashboard)


@pytest.mark.django_db
def test_booking_error_codes_have_indonesian_messages(client):
    staff = make_staff()
    ws = make_workstation("PC-09")
    p1 = make_patron("M010")
    p2 = make_patron("M011")
    start = timezone.localtime(timezone.now() + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M")
    client.force_login(p1.user)
    first = client.post(
        "/akun/booking/",
        {"workstation": ws.pk, "start_at": start, "duration_minutes": 60},
    )
    assert first.status_code == 302
    client.force_login(p2.user)
    conflict = client.post(
        "/akun/booking/",
        {"workstation": ws.pk, "start_at": start, "duration_minutes": 60},
        follow=True,
    )
    content = conflict.content.decode()
    assert "Slot workstation sudah dipesan" in content
    assert "booking_conflict" not in content

    booking = WorkstationBooking.objects.get(patron=p1)
    client.force_login(p1.user)
    cancelled = client.post(f"/akun/booking/{booking.pk}/batalin/", follow=True)
    assert cancelled.status_code == 200
    twice = client.post(f"/akun/booking/{booking.pk}/batalin/", follow=True)
    assert "tidak dapat dibatalkan" in twice.content.decode().lower()
    assert "booking_not_cancellable" not in twice.content.decode()

    # Petugas Kiosk mencoba memulai sesi tamu saat booking patron lain aktif.
    now = timezone.now()
    WorkstationBooking.objects.create(
        workstation=ws,
        patron=p1,
        start_at=now - timedelta(minutes=5),
        end_at=now + timedelta(hours=1),
        status="booked",
        created_by=staff,
    )
    client.force_login(staff)
    blocked = client.post(
        f"/staf/kiosk/workstation/{ws.pk}/sesi/mulai/",
        {"guest_name": "Tamu", "duration_minutes": 30},
        follow=True,
    )
    assert "dibooking" in blocked.content.decode().lower()
    assert "workstation_booked" not in blocked.content.decode()


@pytest.mark.django_db
def test_start_session_blocks_walkin_that_overlaps_upcoming_booking():
    staff = make_staff()
    ws = make_workstation("PC-10")
    p1 = make_patron("M012")
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    create_booking(
        workstation_id=ws.pk,
        patron=p1,
        start_at=now + timedelta(minutes=30),
        end_at=now + timedelta(hours=1, minutes=30),
        actor=staff,
        now=now - timedelta(hours=1),
    )
    with pytest.raises(KioskError) as exc:
        start_session(
            workstation_id=ws.pk, guest_name="Tamu", duration_minutes=60, actor=staff, now=now
        )
    assert exc.value.code == "workstation_booked_soon"

    session = start_session(
        workstation_id=ws.pk, guest_name="Tamu", duration_minutes=30, actor=staff, now=now
    )
    assert session.ends_at == now + timedelta(minutes=30)


@pytest.mark.django_db
def test_fulfilled_booking_limits_session_duration_to_booking_end():
    staff = make_staff()
    ws = make_workstation("PC-11")
    patron = make_patron("M013")
    now = timezone.make_aware(datetime(2026, 12, 16, 10, 0))
    booking = create_booking(
        workstation_id=ws.pk,
        patron=patron,
        start_at=now - timedelta(minutes=5),
        end_at=now + timedelta(minutes=30),
        actor=staff,
        now=now - timedelta(hours=1),
    )
    with pytest.raises(KioskError) as exc:
        start_session(
            workstation_id=ws.pk,
            member_no="M013",
            duration_minutes=31,
            actor=staff,
            now=now,
        )
    assert exc.value.code == "invalid_duration"
    assert booking.status == "booked"

    session = start_session(
        workstation_id=ws.pk,
        member_no="M013",
        duration_minutes=30,
        actor=staff,
        now=now,
    )
    assert session.ends_at == booking.end_at
    booking.refresh_from_db()
    assert booking.status == "fulfilled"


@pytest.mark.django_db
def test_extend_session_blocked_by_upcoming_booking():
    staff = make_staff()
    ws = make_workstation("PC-12")
    patron = make_patron("M014")
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    session = start_session(
        workstation_id=ws.pk, guest_name="Tamu", duration_minutes=30, actor=staff, now=now
    )
    create_booking(
        workstation_id=ws.pk,
        patron=patron,
        start_at=now + timedelta(hours=1),
        end_at=now + timedelta(hours=2),
        actor=staff,
        now=now,
    )
    from kiosk.services import extend_session

    with pytest.raises(KioskError) as exc:
        extend_session(session_id=session.pk, minutes=40, actor=staff, now=now)
    assert exc.value.code == "workstation_booked_soon"
    extended = extend_session(session_id=session.pk, minutes=30, actor=staff, now=now)
    assert extended.ends_at == now + timedelta(hours=1)


@pytest.mark.django_db
def test_create_booking_rejects_overlap_with_active_session_and_allows_adjacent():
    staff = make_staff()
    ws = make_workstation("PC-13")
    patron = make_patron("M015")
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    start_session(
        workstation_id=ws.pk, guest_name="Tamu", duration_minutes=60, actor=staff, now=now
    )
    with pytest.raises(KioskError) as exc:
        create_booking(
            workstation_id=ws.pk,
            patron=patron,
            start_at=now + timedelta(minutes=10),
            end_at=now + timedelta(minutes=40),
            actor=staff,
            now=now,
        )
    assert exc.value.code == "workstation_in_use"

    # Sesi walk-in tidak diperpanjang di sini; booking di luar sesi boleh.
    booking = create_booking(
        workstation_id=ws.pk,
        patron=patron,
        start_at=now + timedelta(hours=2),
        end_at=now + timedelta(hours=3),
        actor=staff,
        now=now,
    )
    assert booking.status == "booked"

    # Booking bersebelahan boleh (end-exclusive).
    other = make_patron("M016")
    adjacent = create_booking(
        workstation_id=ws.pk,
        patron=other,
        start_at=now + timedelta(hours=3),
        end_at=now + timedelta(hours=4),
        actor=staff,
        now=now,
    )
    assert adjacent.status == "booked"


@pytest.mark.django_db
def test_staff_cancel_booking_requires_permission_and_post(client):
    booking = None
    ws = make_workstation("PC-14")
    patron = make_patron("M017")
    staff = make_staff()
    start = timezone.now() + timedelta(hours=2)
    booking = create_booking(
        workstation_id=ws.pk,
        patron=patron,
        start_at=start,
        end_at=start + timedelta(hours=1),
        actor=staff,
    )
    no_perm = User.objects.create_user("stafbiasa", password="x", is_staff=True)
    client.force_login(no_perm)
    url = f"/staf/kiosk/booking/{booking.pk}/batal/"
    assert client.post(url).status_code == 403
    client.force_login(staff)
    assert client.get(url).status_code == 405
    assert client.post(url).status_code == 302
    booking.refresh_from_db()
    assert booking.status == "cancelled"


@pytest.mark.django_db
def test_booking_str_uses_jakarta_localtime():
    staff = make_staff()
    ws = make_workstation("PC-B1")
    patron = make_patron("M030")
    start = datetime(2030, 1, 15, 1, 0, tzinfo=UTC)
    booking = create_booking(
        workstation_id=ws.pk,
        patron=patron,
        start_at=start,
        end_at=start + timedelta(hours=1),
        actor=staff,
        now=start - timedelta(hours=1),
    )
    assert "2030-01-15 08:00" in str(booking)
    assert "2030-01-15 01:00" not in str(booking)


@pytest.mark.django_db
def test_booking_minimum_duration_is_15_minutes():
    staff = make_staff()
    ws = make_workstation("PC-B2")
    patron = make_patron("M031")
    now = timezone.make_aware(datetime(2030, 1, 15, 8, 0))
    start = now + timedelta(hours=1)
    with pytest.raises(KioskError) as exc:
        create_booking(
            workstation_id=ws.pk,
            patron=patron,
            start_at=start,
            end_at=start + timedelta(minutes=10),
            actor=staff,
            now=now,
        )
    assert exc.value.code == "invalid_booking_duration"

    booking = create_booking(
        workstation_id=ws.pk,
        patron=patron,
        start_at=start,
        end_at=start + timedelta(minutes=15),
        actor=staff,
        now=now,
    )
    assert booking.status == "booked"
    assert booking.end_at - booking.start_at == timedelta(minutes=15)


@pytest.mark.django_db
def test_booking_check_constraint_rejects_non_positive_interval():
    ws = make_workstation("PC-B3")
    patron = make_patron("M032")
    start = timezone.make_aware(datetime(2030, 1, 15, 9, 0))
    with pytest.raises(IntegrityError):
        with transaction.atomic():
            WorkstationBooking.objects.create(
                workstation=ws,
                patron=patron,
                start_at=start,
                end_at=start,
            )


@pytest.mark.django_db
def test_extend_session_enforces_daily_quota():
    from kiosk.services import extend_session, get_active_policy

    staff = make_staff("petugas-quota")
    ws = make_workstation("PC-Q1")
    patron = make_patron("M040")
    policy = get_active_policy()
    policy.max_daily_minutes_per_patron = 30
    policy.save()
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    session = start_session(
        workstation_id=ws.pk, member_no=patron.member_no, duration_minutes=20,
        actor=staff, now=now,
    )

    # 15 menit sudah terpakai + 20 menit tambahan = 35 > kuota 30 menit.
    with pytest.raises(KioskError) as exc:
        extend_session(
            session_id=session.pk, minutes=20, actor=staff,
            now=now + timedelta(minutes=15),
        )
    assert exc.value.code == "daily_quota_exceeded"

    # 15 menit terpakai + 15 menit tambahan = 30, tepat di batas -> boleh.
    extended = extend_session(
        session_id=session.pk, minutes=15, actor=staff, now=now + timedelta(minutes=15)
    )
    assert extended.extended_minutes == 15


@pytest.mark.django_db
def test_extend_session_guest_and_unlimited_policy_skip_quota():
    from kiosk.services import extend_session, get_active_policy

    staff = make_staff("petugas-quota2")
    ws = make_workstation("PC-Q2")
    policy = get_active_policy()
    policy.max_daily_minutes_per_patron = 10
    policy.allow_guest = True
    policy.save()
    now = timezone.make_aware(datetime(2026, 12, 16, 9, 0))
    session = start_session(
        workstation_id=ws.pk, guest_name="Tamu", duration_minutes=20, actor=staff, now=now
    )
    extended = extend_session(
        session_id=session.pk, minutes=30, actor=staff, now=now + timedelta(minutes=5)
    )
    assert extended.extended_minutes == 30

    # Kuota 0 berarti tanpa batas untuk sesi anggota.
    policy.max_daily_minutes_per_patron = 0
    policy.save()
    patron = make_patron("M041")
    later = now + timedelta(minutes=60)
    session2 = start_session(
        workstation_id=ws.pk, member_no=patron.member_no, duration_minutes=30,
        actor=staff, now=later,
    )
    extended2 = extend_session(
        session_id=session2.pk, minutes=60, actor=staff,
        now=later + timedelta(minutes=5),
    )
    assert extended2.extended_minutes == 60

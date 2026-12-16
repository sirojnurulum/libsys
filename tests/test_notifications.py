from datetime import date, datetime, timedelta
from io import StringIO

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Hold, Loan
from notifications.models import NotificationLog
from notifications.services import send_notifications
from patrons.models import Patron


def make_patron(member_no="M001", email="m1@example.id", opt_in=True, phone=""):
    user = User.objects.create_user(member_no, email=email or f"{member_no}@x.id", password="x")
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=f"Anggota {member_no}",
        email=email,
        phone=phone,
        category="general",
        membership_expires_at=date(2030, 12, 31),
        history_retention_opt_in=opt_in,
    )


def make_loan(patron, *, due_date, returned=False, barcode="BC-1"):
    bib = BibliographicRecord.objects.create(title=f"Buku {barcode}")
    item = Item.objects.create(bib=bib, barcode=barcode, status="available" if returned else "on_loan")
    now = timezone.now()
    return Loan.objects.create(
        item=item,
        patron=patron,
        checked_out_at=now - timedelta(days=3),
        due_at=due_date,
        returned_at=now if returned else None,
    )


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_send_notifications_builds_three_kinds_and_is_idempotent():
    patron = make_patron()
    today = date(2026, 12, 16)
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-DUE")
    make_loan(patron, due_date=today - timedelta(days=2), barcode="BC-LATE")
    make_loan(patron, due_date=today - timedelta(days=5), returned=True, barcode="BC-RET")
    hold_bib = BibliographicRecord.objects.create(title="Buku Reservasi")
    Hold.objects.create(
        bib=hold_bib,
        patron=patron,
        status="ready",
        position=1,
        expires_at=today + timedelta(days=2),
    )
    # expired ready hold should not notify
    expired_bib = BibliographicRecord.objects.create(title="Reservasi Kedaluwarsa")
    Hold.objects.create(
        bib=expired_bib,
        patron=patron,
        status="ready",
        position=1,
        expires_at=today - timedelta(days=1),
    )

    stats = send_notifications(now=now)
    assert stats.sent == 3
    assert stats.failed == 0
    assert len(mail.outbox) == 3
    kinds = set(NotificationLog.objects.values_list("kind", flat=True))
    assert kinds == {"due_soon", "overdue", "hold_ready"}
    assert NotificationLog.objects.filter(status="sent", attempts=1).count() == 3
    assert NotificationLog.objects.filter(recipient="m1@example.id").count() == 3
    assert any("BC-DUE" not in m.subject for m in mail.outbox)
    assert any("Buku BC-DUE" in m.subject for m in mail.outbox)
    uniq = set(NotificationLog.objects.values_list("dedupe_key", flat=True))
    assert len(uniq) == 3

    again = send_notifications(now=now)
    assert again.sent == 0
    assert again.skipped == 3
    assert len(mail.outbox) == 3


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_notifications_skip_missing_patron_or_email_and_anonymized():
    today = date(2026, 12, 16)
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    no_email = make_patron("M002", email="")
    make_loan(no_email, due_date=today + timedelta(days=1), barcode="BC-NOEMAIL")
    # anonymized open loan (patron null) must be skipped
    bib = BibliographicRecord.objects.create(title="Anon")
    item = Item.objects.create(bib=bib, barcode="BC-ANON")
    Loan.objects.create(
        item=item, patron=None, checked_out_at=now, due_at=today + timedelta(days=1)
    )
    stats = send_notifications(now=now)
    assert stats.sent == 0
    assert NotificationLog.objects.count() == 0
    assert mail.outbox == []


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_failed_send_is_logged_and_retried(monkeypatch):
    patron = make_patron()
    today = date(2026, 12, 16)
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-FAIL")

    from django.core.mail import send_mail as real_send_mail

    def broken_send(*args, **kwargs):
        raise RuntimeError("smtp down")

    monkeypatch.setattr("notifications.services.send_mail", broken_send)
    stats = send_notifications(now=now)
    assert stats.failed == 1
    log = NotificationLog.objects.get()
    assert log.status == "failed"
    assert log.attempts == 1
    assert "smtp down" in log.error

    monkeypatch.setattr("notifications.services.send_mail", real_send_mail)
    retry = send_notifications(now=now)
    assert retry.sent == 1
    log.refresh_from_db()
    assert log.status == "sent"
    assert log.attempts == 2
    assert log.sent_at == now
    assert len(mail.outbox) == 1


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_send_notifications_command_and_log_page(client):
    patron = make_patron()
    today = timezone.localdate()
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-CMD")
    out = StringIO()
    call_command("send_notifications", stdout=out)
    assert "Terkirim: 1" in out.getvalue()
    assert NotificationLog.objects.filter(kind="due_soon", status="sent").exists()

    anon = client.get("/staf/notifikasi/")
    assert anon.status_code == 302
    member = User.objects.create_user("member", password="x")
    client.force_login(member)
    assert client.get("/staf/notifikasi/").status_code == 403
    from django.contrib.auth.models import Permission

    staff = User.objects.create_user("staf", password="x", is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename="view_patron"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    page = client.get("/staf/notifikasi/")
    assert page.status_code == 200
    assert b"BC-CMD" in page.content
    assert b'data-testid="notification-log-table"' in page.content


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_notification_subject_is_sanitized_and_long_newline_titles_do_not_break_batch():
    patron = make_patron()
    today = date(2026, 12, 16)
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    long_bib = BibliographicRecord.objects.create(title="A" * 255)
    Item.objects.create(bib=long_bib, barcode="BC-LONG", status="on_loan")
    Loan.objects.create(
        item=Item.objects.get(barcode="BC-LONG"), patron=patron,
        checked_out_at=now - timedelta(days=1), due_at=today + timedelta(days=1),
    )
    newline_bib = BibliographicRecord.objects.create(title="Judul\nBaris Dua\rEkstra")
    Item.objects.create(bib=newline_bib, barcode="BC-NL", status="on_loan")
    Loan.objects.create(
        item=Item.objects.get(barcode="BC-NL"), patron=patron,
        checked_out_at=now - timedelta(days=1), due_at=today + timedelta(days=1),
    )
    stats = send_notifications(now=now)
    assert stats.sent == 2
    assert stats.failed == 0
    logs = list(NotificationLog.objects.order_by("id"))
    assert len(logs) == 2
    for log in logs:
        assert len(log.subject) <= 255
        assert "\n" not in log.subject and "\r" not in log.subject
    assert len(mail.outbox) == 2


@pytest.mark.django_db(transaction=True)
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_concurrent_send_notifications_does_not_send_duplicate(monkeypatch):
    import threading

    from django.db import close_old_connections

    patron = make_patron()
    today = date(2026, 12, 16)
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-RACE")

    entered = threading.Event()
    release = threading.Event()
    calls = []
    calls_lock = threading.Lock()

    def fake_send_mail(subject, body, from_email, recipient_list, fail_silently=False):
        with calls_lock:
            calls.append(recipient_list)
        entered.set()
        release.wait(timeout=5)
        return 1

    monkeypatch.setattr("notifications.services.send_mail", fake_send_mail)
    results = []

    def worker():
        close_old_connections()
        try:
            results.append(send_notifications(now=now))
        finally:
            close_old_connections()

    t1 = threading.Thread(target=worker)
    t1.start()
    assert entered.wait(timeout=5)
    t2 = threading.Thread(target=worker)
    t2.start()
    release.set()
    t1.join(timeout=10)
    t2.join(timeout=10)
    assert not t1.is_alive() and not t2.is_alive()
    assert len(calls) == 1
    assert NotificationLog.objects.count() == 1
    log = NotificationLog.objects.get()
    assert log.status == "sent" and log.attempts == 1
    assert sum(r.sent for r in results) == 1
    assert sum(r.skipped for r in results) == 1


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_custom_notification_template_rendering_for_loan_and_hold():
    from notifications.models import NotificationTemplate

    patron = make_patron()
    today = date(2026, 12, 16)
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-TPL")
    hold_bib = BibliographicRecord.objects.create(title="Buku Template")
    Hold.objects.create(
        bib=hold_bib,
        patron=patron,
        status="ready",
        position=1,
        expires_at=today + timedelta(days=2),
    )
    NotificationTemplate.objects.create(
        kind="due_soon",
        subject_template="Halo {member_name}: {title}",
        body_template="Buku {title} ({barcode}) jatuh tempo {due_date}.",
    )
    NotificationTemplate.objects.create(
        kind="hold_ready",
        subject_template="Reservasi {title} siap",
        body_template="Halo {member_name}, ambil {title} sampai {expiry}.",
    )
    stats = send_notifications(now=now)
    assert stats.sent == 2
    due_log = NotificationLog.objects.get(kind="due_soon")
    assert due_log.subject == "Halo Anggota M001: Buku BC-TPL"
    assert due_log.body == "Buku Buku BC-TPL (BC-TPL) jatuh tempo 2026-12-17."
    hold_log = NotificationLog.objects.get(kind="hold_ready")
    assert hold_log.subject == "Reservasi Buku Template siap"
    assert hold_log.body == "Halo Anggota M001, ambil Buku Template sampai 2026-12-18."


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_notification_template_fallback_on_bad_placeholder_or_inactive():
    from notifications.models import NotificationTemplate

    patron = make_patron()
    today = date(2026, 12, 16)
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-FALLBACK")
    # Placeholder tidak dikenal -> fallback ke teks bawaan Indonesia
    NotificationTemplate.objects.create(
        kind="due_soon",
        subject_template="Halo {tidak_ada}",
        body_template="Halo {member_name} {judul_salah}",
    )
    send_notifications(now=now)
    log = NotificationLog.objects.get(kind="due_soon")
    assert log.subject == "Pengingat jatuh tempo: Buku BC-FALLBACK"
    assert log.body.startswith('Halo Anggota M001, buku "Buku BC-FALLBACK"')

    # Format spec tidak valid -> fallback
    NotificationTemplate.objects.filter(kind="due_soon").update(
        subject_template="{title!z}", body_template="{0}"
    )
    NotificationLog.objects.all().delete()
    mail.outbox.clear()
    send_notifications(now=now)
    log = NotificationLog.objects.get(kind="due_soon")
    assert log.subject == "Pengingat jatuh tempo: Buku BC-FALLBACK"
    assert log.body.startswith("Halo Anggota M001")

    # Template nonaktif diabaikan -> teks bawaan
    NotificationTemplate.objects.filter(kind="due_soon").update(
        is_active=False, subject_template="Kustom", body_template="Kustom"
    )
    NotificationLog.objects.all().delete()
    mail.outbox.clear()
    send_notifications(now=now)
    log = NotificationLog.objects.get(kind="due_soon")
    assert log.subject == "Pengingat jatuh tempo: Buku BC-FALLBACK"


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    NOTIFICATION_DAILY_LIMIT=1,
)
def test_notification_daily_rate_limit_per_recipient_and_kind():
    patron = make_patron()
    now = timezone.now()
    today = timezone.localdate(now)
    make_loan(patron, due_date=today - timedelta(days=2), barcode="BC-OVERDUE-1")
    make_loan(patron, due_date=today - timedelta(days=3), barcode="BC-OVERDUE-2")

    stats = send_notifications(now=now)
    assert stats.sent == 1
    assert stats.skipped == 1
    assert NotificationLog.objects.filter(kind="overdue", status="sent").count() == 1
    assert len(mail.outbox) == 1

    # Jenis lain (due_soon) tetap boleh dikirim pada hari yang sama
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-DUE-LIMIT")
    stats2 = send_notifications(now=now)
    assert stats2.sent == 1
    assert NotificationLog.objects.filter(kind="due_soon", status="sent").exists()
    assert NotificationLog.objects.filter(kind="overdue", status="sent").count() == 1

    # Log hari sebelumnya tidak dihitung ke kuota hari ini -> overdue boleh dikirim lagi
    NotificationLog.objects.update(created_at=now - timedelta(days=1))
    stats3 = send_notifications(now=now)
    assert stats3.sent == 1
    assert NotificationLog.objects.filter(kind="overdue", status="sent").count() == 2


def test_systemd_notification_and_hold_expiry_units_exist():
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent
    service = (root / "deploy/libsys-notifications.service").read_text()
    timer = (root / "deploy/libsys-notifications.timer").read_text()
    assert "send_notifications" in service
    assert "docker compose -f docker-compose.prod.yml --env-file .env.prod exec -T web" in service
    assert "python manage.py send_notifications" in service
    assert "WorkingDirectory=" in service
    assert "OnCalendar=" in timer

    hold_service = (root / "deploy/libsys-expire-holds.service").read_text()
    hold_timer = (root / "deploy/libsys-expire-holds.timer").read_text()
    assert "python manage.py expire_holds" in hold_service
    assert "docker compose -f docker-compose.prod.yml --env-file .env.prod exec -T web" in hold_service
    assert "WorkingDirectory=" in hold_service
    assert "OnCalendar=" in hold_timer


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WHATSAPP_API_URL="https://wa.example.test/send",
    WHATSAPP_API_TOKEN="tok",
)
def test_whatsapp_command_sends_to_patrons_with_phone_and_logs_channel(monkeypatch):
    calls = []

    def fake_send(*, phone, body, **kwargs):
        calls.append((phone, body))

    monkeypatch.setattr("notifications.services.send_whatsapp_message", fake_send)
    patron = make_patron("W001", email="w1@example.id", phone="0812-3456 7890")
    today = timezone.localdate()
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-WA")
    out = StringIO()
    call_command("send_whatsapp_notifications", stdout=out)
    assert "Terkirim: 1" in out.getvalue()
    assert len(calls) == 1
    assert calls[0][0] == "6281234567890"
    assert "BC-WA" in calls[0][1]
    log = NotificationLog.objects.get()
    assert log.channel == "whatsapp"
    assert log.recipient == "6281234567890"
    assert log.dedupe_key.startswith("wa:due_soon:")
    assert log.status == "sent"
    assert log.attempts == 1
    assert mail.outbox == []

    out2 = StringIO()
    call_command("send_whatsapp_notifications", stdout=out2)
    assert "Terkirim: 0" in out2.getvalue()
    assert "Dilewati: 1" in out2.getvalue()
    assert len(calls) == 1
    assert NotificationLog.objects.count() == 1


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WHATSAPP_API_URL="https://wa.example.test/send",
    WHATSAPP_API_TOKEN="tok",
)
def test_whatsapp_command_skips_patrons_without_phone(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "notifications.services.send_whatsapp_message",
        lambda **kw: calls.append(kw),
    )
    today = timezone.localdate()
    no_phone = make_patron("W002", email="w2@example.id", phone="")
    make_loan(no_phone, due_date=today + timedelta(days=1), barcode="BC-NOPHONE")
    with_phone = make_patron("W003", email="w3@example.id", phone="0812345")
    make_loan(with_phone, due_date=today + timedelta(days=1), barcode="BC-PHONE")
    out = StringIO()
    call_command("send_whatsapp_notifications", stdout=out)
    assert "Terkirim: 1" in out.getvalue()
    assert len(calls) == 1
    assert calls[0]["phone"] == "62812345"
    logs = list(NotificationLog.objects.all())
    assert len(logs) == 1
    assert logs[0].channel == "whatsapp"
    assert logs[0].recipient == "62812345"


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WHATSAPP_API_URL="",
    WHATSAPP_API_TOKEN="",
)
def test_whatsapp_command_not_configured_is_skipped(monkeypatch):
    monkeypatch.delenv("WHATSAPP_API_URL", raising=False)
    monkeypatch.delenv("WHATSAPP_API_TOKEN", raising=False)
    calls = []
    monkeypatch.setattr(
        "notifications.services.send_whatsapp_message",
        lambda **kw: calls.append(kw),
    )
    patron = make_patron("W004", email="w4@example.id", phone="0812345")
    today = timezone.localdate()
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-NOCFG")
    out = StringIO()
    call_command("send_whatsapp_notifications", stdout=out)
    assert "belum dikonfigurasi" in out.getvalue().lower()
    assert calls == []
    assert NotificationLog.objects.count() == 0


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WHATSAPP_API_URL="https://wa.example.test/send",
    WHATSAPP_API_TOKEN="tok",
)
def test_whatsapp_failure_is_logged_and_retried(monkeypatch):
    from notifications.services import send_whatsapp_notifications

    attempts = []

    def flaky(*, phone, body, **kwargs):
        attempts.append(phone)
        if len(attempts) == 1:
            raise RuntimeError("gateway down")

    monkeypatch.setattr("notifications.services.send_whatsapp_message", flaky)
    patron = make_patron("W005", email="w5@example.id", phone="0812345")
    today = timezone.localdate()
    now = timezone.now()
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-WAFAIL")
    stats = send_whatsapp_notifications(now=now)
    assert stats.failed == 1
    log = NotificationLog.objects.get(channel="whatsapp")
    assert log.status == "failed"
    assert log.attempts == 1
    assert "gateway down" in log.error

    retry = send_whatsapp_notifications(now=now)
    assert retry.sent == 1
    log.refresh_from_db()
    assert log.status == "sent"
    assert log.attempts == 2
    assert log.sent_at == now


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WHATSAPP_API_URL="https://wa.example.test/send",
    WHATSAPP_API_TOKEN="tok",
    NOTIFICATION_DAILY_LIMIT=1,
)
def test_whatsapp_respects_daily_rate_limit(monkeypatch):
    from notifications.services import send_whatsapp_notifications

    calls = []
    monkeypatch.setattr(
        "notifications.services.send_whatsapp_message",
        lambda **kw: calls.append(kw),
    )
    patron = make_patron("W006", email="w6@example.id", phone="0812345")
    now = timezone.now()
    today = timezone.localdate(now)
    make_loan(patron, due_date=today - timedelta(days=2), barcode="BC-WA-OD1")
    make_loan(patron, due_date=today - timedelta(days=3), barcode="BC-WA-OD2")
    stats = send_whatsapp_notifications(now=now)
    assert stats.sent == 1
    assert stats.skipped == 1
    assert len(calls) == 1
    assert NotificationLog.objects.filter(channel="whatsapp", status="sent").count() == 1


@pytest.mark.django_db
@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    WHATSAPP_API_URL="https://wa.example.test/send",
    WHATSAPP_API_TOKEN="tok",
)
def test_email_and_whatsapp_channels_dedupe_independently(monkeypatch):
    from notifications.services import send_whatsapp_notifications

    calls = []
    monkeypatch.setattr(
        "notifications.services.send_whatsapp_message",
        lambda **kw: calls.append(kw),
    )
    patron = make_patron("W007", email="w7@example.id", phone="0812345")
    today = timezone.localdate()
    make_loan(patron, due_date=today + timedelta(days=1), barcode="BC-BOTH")
    send_whatsapp_notifications()
    assert NotificationLog.objects.filter(channel="whatsapp").count() == 1
    assert mail.outbox == []

    stats = send_notifications()
    assert stats.sent == 1
    assert len(mail.outbox) == 1
    assert NotificationLog.objects.filter(channel="email").count() == 1
    assert NotificationLog.objects.filter(channel="whatsapp").count() == 1
    assert len(calls) == 1

    again = send_notifications()
    assert again.sent == 0
    assert len(mail.outbox) == 1
    assert len(calls) == 1


@pytest.mark.django_db
def test_notification_log_page_shows_channel_and_keeps_permissions(client):
    from django.contrib.auth.models import Permission

    NotificationLog.objects.create(
        kind="due_soon",
        channel="whatsapp",
        recipient="628123",
        dedupe_key="wa:page",
        subject="WA Page",
        body="Isi pesan",
    )
    assert client.get("/staf/notifikasi/").status_code == 302
    member = User.objects.create_user("member2", password="x")
    client.force_login(member)
    assert client.get("/staf/notifikasi/").status_code == 403
    staff = User.objects.create_user("staf2", password="x", is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename="view_patron"))
    staff = User.objects.get(pk=staff.pk)
    client.force_login(staff)
    page = client.get("/staf/notifikasi/")
    assert page.status_code == 200
    assert b'data-testid="notification-log-table"' in page.content
    assert b'data-testid="notification-channel"' in page.content
    assert b"WhatsApp" in page.content

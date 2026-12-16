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


def make_patron(member_no="M001", email="m1@example.id", opt_in=True):
    user = User.objects.create_user(member_no, email=email or f"{member_no}@x.id", password="x")
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=f"Anggota {member_no}",
        email=email,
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

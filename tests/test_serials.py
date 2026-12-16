from datetime import date, timedelta
from io import StringIO

import pytest
from django.contrib import admin
from django.contrib.auth.models import Group, Permission, User
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.utils import timezone

from catalog.models import BibliographicRecord
from core.models import AuditLog
from core.roles import ensure_roles
from serials.models import SerialIssue, SerialSubscription
from serials.services import (
    SerialError,
    add_issue,
    claim_overdue_issues,
    create_subscription,
    receive_issue,
    skip_issue,
    update_subscription,
)

# Daftar codename permission default model serials yang dipakai helper staf.
DEFAULT_SERIAL_CODENAMES = (
    "view_serialsubscription",
    "add_serialsubscription",
    "change_serialsubscription",
    "delete_serialsubscription",
    "view_serialissue",
    "add_serialissue",
    "change_serialissue",
    "delete_serialissue",
)

LIST_URL = "/staf/serials/"
CREATE_URL = "/staf/serials/tambah/"
CLAIM_URL = "/staf/serials/klaim/"


def grant_serial_perms(user, *codenames):
    # Beri permission app serials tertentu lalu kembalikan instance user segar (cache bersih).
    perms = Permission.objects.filter(content_type__app_label="serials", codename__in=codenames)
    user.user_permissions.add(*perms)
    return User.objects.get(pk=user.pk)


def serial_staff(username="staf_serials", *codenames):
    # Buat staf dengan permission serials; tanpa argumen beri semua permission alur utama.
    user = User.objects.create_user(username, password="x", is_staff=True)
    return grant_serial_perms(user, *(codenames or DEFAULT_SERIAL_CODENAMES))


def make_bib(title="Jurnal Perpustakaan"):
    # Helper membuat satu bibliografi katalog untuk langganan terbitan.
    return BibliographicRecord.objects.create(title=title)


@pytest.mark.django_db
def test_subscription_crud_views_and_audit(client):
    bib = make_bib()
    other_bib = make_bib("Majalah Ilmu")
    staff = serial_staff()
    client.force_login(staff)

    # Halaman daftar menampilkan tautan tambah dan tombol klaim.
    resp = client.get(LIST_URL)
    assert resp.status_code == 200
    html = resp.content.decode()
    assert "Langganan Terbitan" in html
    assert 'data-testid="serial-subscription-add-link"' in html
    assert 'data-testid="serial-claim-button"' in html

    # Form tambah punya label Indonesia & data-testid sesuai kontrak.
    resp = client.get(CREATE_URL)
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="serial-subscription-bib-select"' in html
    assert 'data-testid="serial-subscription-frequency-select"' in html
    assert "Frekuensi" in html
    assert "Bulanan" in html

    # Validasi bibliografi kosong -> 200 + pesan Indonesia, tidak membuat data.
    resp = client.post(
        CREATE_URL,
        {
            "bib": "",
            "frequency": "monthly",
            "start_date": "2026-01-01",
            "claim_after_days": "7",
        },
    )
    assert resp.status_code == 200
    assert "Bibliografi wajib dipilih." in resp.content.decode()
    assert SerialSubscription.objects.count() == 0

    # Validasi tanggal akhir sebelum tanggal mulai ditolak.
    resp = client.post(
        CREATE_URL,
        {
            "bib": bib.pk,
            "frequency": "monthly",
            "start_date": "2026-06-01",
            "end_date": "2026-05-01",
            "claim_after_days": "7",
        },
    )
    assert resp.status_code == 200
    assert "Tanggal akhir tidak boleh sebelum tanggal mulai." in resp.content.decode()
    assert SerialSubscription.objects.count() == 0

    # Buat langganan baru dengan data lengkap.
    resp = client.post(
        CREATE_URL,
        {
            "bib": bib.pk,
            "vendor_name": "Agen Jurnal Nusantara",
            "issn": "1234-5678",
            "frequency": "quarterly",
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "claim_after_days": "10",
            "is_active": "on",
            "notes": "Kirim tiap triwulan",
        },
    )
    assert resp.status_code == 302
    assert resp.url == LIST_URL
    sub = SerialSubscription.objects.get(bib=bib)
    assert sub.vendor_name == "Agen Jurnal Nusantara"
    assert sub.issn == "1234-5678"
    assert sub.frequency == "quarterly"
    assert sub.start_date == date(2026, 1, 1)
    assert sub.end_date == date(2026, 12, 31)
    assert sub.claim_after_days == 10
    assert sub.is_active is True
    assert sub.notes == "Kirim tiap triwulan"

    entry = AuditLog.objects.get(action="serial_subscription.create")
    assert entry.actor == staff
    assert entry.entity_type == "serials.serialsubscription"
    assert entry.entity_id == str(sub.pk)
    assert entry.metadata["bib_id"] == bib.pk
    assert entry.metadata["frequency"] == "quarterly"

    # Daftar menampilkan judul bibliografi + tautan detail & ubah.
    html = client.get(LIST_URL).content.decode()
    assert "Jurnal Perpustakaan" in html
    assert "Agen Jurnal Nusantara" in html
    assert 'data-testid="serial-subscription-edit-link"' in html

    # Detail menampilkan ringkasan dan form tambah terbitan.
    resp = client.get(f"/staf/serials/{sub.pk}/")
    assert resp.status_code == 200
    html = resp.content.decode()
    assert "Jurnal Perpustakaan" in html
    assert "Triwulanan" in html
    assert 'data-testid="serial-issue-number-input"' in html
    assert 'data-testid="serial-issue-add-button"' in html
    assert 'data-testid="serial-subscription-edit-link"' in html

    # Form ubah terisi data lama.
    resp = client.get(f"/staf/serials/{sub.pk}/ubah/")
    assert resp.status_code == 200
    assert "Agen Jurnal Nusantara" in resp.content.decode()

    # Ubah langganan; checkbox is_active tidak dikirim -> False.
    resp = client.post(
        f"/staf/serials/{sub.pk}/ubah/",
        {
            "bib": other_bib.pk,
            "vendor_name": "Agen Baru",
            "issn": "9999-0000",
            "frequency": "weekly",
            "start_date": "2026-02-01",
            "end_date": "",
            "claim_after_days": "3",
            "notes": "",
        },
    )
    assert resp.status_code == 302
    assert resp.url == LIST_URL
    sub.refresh_from_db()
    assert sub.bib_id == other_bib.pk
    assert sub.vendor_name == "Agen Baru"
    assert sub.frequency == "weekly"
    assert sub.end_date is None
    assert sub.claim_after_days == 3
    assert sub.is_active is False
    entry = AuditLog.objects.get(action="serial_subscription.update")
    assert entry.actor == staff
    assert entry.entity_id == str(sub.pk)


@pytest.mark.django_db
def test_subscription_and_issue_service_validation():
    bib = make_bib()
    actor = User.objects.create_user("pustakawan_serials", password="x", is_staff=True)

    # Validasi domain saat membuat langganan.
    with pytest.raises(SerialError) as exc:
        create_subscription(
            actor=actor, bib_id=999999, frequency="monthly", start_date=date(2026, 1, 1)
        )
    assert exc.value.code == "bib_not_found"

    with pytest.raises(SerialError) as exc:
        create_subscription(
            actor=actor, bib_id=bib.pk, frequency="harian", start_date=date(2026, 1, 1)
        )
    assert exc.value.code == "invalid_frequency"

    with pytest.raises(SerialError) as exc:
        create_subscription(actor=actor, bib_id=bib.pk, frequency="monthly", start_date=None)
    assert exc.value.code == "start_date_required"

    with pytest.raises(SerialError) as exc:
        create_subscription(
            actor=actor,
            bib_id=bib.pk,
            frequency="monthly",
            start_date=date(2026, 5, 1),
            end_date=date(2026, 4, 1),
        )
    assert exc.value.code == "invalid_date_range"

    with pytest.raises(SerialError) as exc:
        create_subscription(
            actor=actor,
            bib_id=bib.pk,
            frequency="monthly",
            start_date=date(2026, 1, 1),
            claim_after_days=-1,
        )
    assert exc.value.code == "invalid_claim_after_days"

    with pytest.raises(SerialError) as exc:
        create_subscription(
            actor=actor, bib_id=bib.pk, frequency="monthly", start_date="2026-01-01"
        )
    assert exc.value.code == "invalid_start_date"

    assert SerialSubscription.objects.count() == 0

    # Update langganan: not found, validasi, lalu berhasil.
    with pytest.raises(SerialError) as exc:
        update_subscription(
            999999, actor=actor, bib_id=bib.pk, frequency="monthly", start_date=date(2026, 1, 1)
        )
    assert exc.value.code == "subscription_not_found"

    sub = create_subscription(
        actor=actor,
        bib_id=bib.pk,
        frequency="monthly",
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
    )
    assert sub.is_active is True
    assert sub.claim_after_days == 7
    entry = AuditLog.objects.get(action="serial_subscription.create")
    assert entry.actor == actor
    assert entry.entity_id == str(sub.pk)

    # Update dengan rentang tanggal tidak valid ditolak.
    with pytest.raises(SerialError) as exc:
        update_subscription(
            sub.pk,
            actor=actor,
            bib_id=bib.pk,
            frequency="monthly",
            start_date=date(2026, 6, 1),
            end_date=date(2026, 5, 1),
        )
    assert exc.value.code == "invalid_date_range"

    updated = update_subscription(
        sub.pk,
        actor=actor,
        bib_id=bib.pk,
        frequency="quarterly",
        start_date=date(2026, 2, 1),
        end_date=None,
        claim_after_days=14,
        vendor_name="Vendor Q",
        notes="Catatan",
    )
    assert updated.frequency == "quarterly"
    assert updated.end_date is None
    assert updated.claim_after_days == 14
    assert updated.vendor_name == "Vendor Q"
    assert AuditLog.objects.filter(
        action="serial_subscription.update", entity_id=str(sub.pk)
    ).exists()


@pytest.mark.django_db
def test_issue_lifecycle_services_and_audit():
    bib = make_bib()
    actor = User.objects.create_user("pustakawan_issue", password="x", is_staff=True)
    sub = create_subscription(
        actor=actor, bib_id=bib.pk, frequency="monthly", start_date=date(2026, 1, 1)
    )

    # Tambah terbitan pertama.
    issue = add_issue(
        sub.pk,
        actor=actor,
        volume="1",
        issue_number="1",
        expected_date=date(2026, 2, 1),
        notes="Edisi perdana",
    )
    assert issue.status == SerialIssue.Status.EXPECTED
    assert issue.received_date is None
    assert issue.claimed_at is None
    assert issue.notes == "Edisi perdana"
    entry = AuditLog.objects.get(action="serial_issue.create")
    assert entry.actor == actor
    assert entry.entity_type == "serials.serialissue"
    assert entry.entity_id == str(issue.pk)

    # Duplikat (volume + nomor sama pada langganan sama) ditolak.
    with pytest.raises(SerialError) as exc:
        add_issue(
            sub.pk,
            actor=actor,
            volume="1",
            issue_number="1",
            expected_date=date(2026, 2, 1),
        )
    assert exc.value.code == "duplicate_issue"

    # Tanggal perkiraan wajib diisi.
    with pytest.raises(SerialError) as exc:
        add_issue(sub.pk, actor=actor, volume="1", issue_number="2", expected_date=None)
    assert exc.value.code == "expected_date_required"

    with pytest.raises(SerialError) as exc:
        add_issue(sub.pk, actor=actor, volume="1", issue_number="2", expected_date="2026-03-01")
    assert exc.value.code == "invalid_expected_date"

    # Langganan tidak ditemukan.
    with pytest.raises(SerialError) as exc:
        add_issue(999999, actor=actor, volume="1", issue_number="1", expected_date=date(2026, 3, 1))
    assert exc.value.code == "subscription_not_found"

    # Terbitan pada langganan nonaktif ditolak.
    inactive = create_subscription(
        actor=actor,
        bib_id=bib.pk,
        frequency="monthly",
        start_date=date(2026, 1, 1),
        is_active=False,
    )
    with pytest.raises(SerialError) as exc:
        add_issue(
            inactive.pk, actor=actor, volume="1", issue_number="1", expected_date=date(2026, 3, 1)
        )
    assert exc.value.code == "subscription_inactive"

    # Terbitan pada langganan yang sudah berakhir ditolak.
    ended = create_subscription(
        actor=actor,
        bib_id=bib.pk,
        frequency="monthly",
        start_date=date(2025, 1, 1),
        end_date=date(2025, 12, 31),
    )
    with pytest.raises(SerialError) as exc:
        add_issue(
            ended.pk, actor=actor, volume="1", issue_number="1", expected_date=date(2026, 3, 1)
        )
    assert exc.value.code == "subscription_ended"

    # Terima terbitan: expected -> received, isi received_date + received_at, audit.
    received = receive_issue(issue.pk, actor=actor)
    assert received.status == SerialIssue.Status.RECEIVED
    assert received.received_date == timezone.localdate()
    assert received.received_at is not None
    entry = AuditLog.objects.get(action="serial.issue_receive")
    assert entry.actor == actor
    assert entry.entity_id == str(issue.pk)
    assert entry.metadata["subscription_id"] == sub.pk

    # Terima ulang ditolak.
    with pytest.raises(SerialError) as exc:
        receive_issue(issue.pk, actor=actor)
    assert exc.value.code == "invalid_status"

    # Lewati terbitan: expected -> skipped.
    issue2 = add_issue(
        sub.pk, actor=actor, volume="1", issue_number="2", expected_date=date(2026, 3, 1)
    )
    skipped = skip_issue(issue2.pk, actor=actor)
    assert skipped.status == SerialIssue.Status.SKIPPED
    assert AuditLog.objects.filter(action="serial.issue_skip", entity_id=str(issue2.pk)).exists()
    with pytest.raises(SerialError) as exc:
        skip_issue(issue2.pk, actor=actor)
    assert exc.value.code == "invalid_status"
    with pytest.raises(SerialError) as exc:
        receive_issue(issue2.pk, actor=actor)
    assert exc.value.code == "invalid_status"

    # Terbitan yang sudah diterima tidak bisa dilewati.
    with pytest.raises(SerialError) as exc:
        skip_issue(issue.pk, actor=actor)
    assert exc.value.code == "invalid_status"

    # Not found untuk aksi terbitan.
    with pytest.raises(SerialError) as exc:
        receive_issue(999999, actor=actor)
    assert exc.value.code == "issue_not_found"
    with pytest.raises(SerialError) as exc:
        skip_issue(999999, actor=actor)
    assert exc.value.code == "issue_not_found"

    # Terbitan berstatus claimed boleh diterima.
    issue3 = add_issue(
        sub.pk, actor=actor, volume="1", issue_number="3", expected_date=date(2026, 4, 1)
    )
    issue3.status = SerialIssue.Status.CLAIMED
    issue3.claimed_at = timezone.now()
    issue3.save(update_fields=["status", "claimed_at"])
    received3 = receive_issue(issue3.pk, actor=actor, received_date=date(2026, 4, 20))
    assert received3.status == SerialIssue.Status.RECEIVED
    assert received3.received_date == date(2026, 4, 20)


@pytest.mark.django_db
def test_claim_overdue_issues_filters_and_audit():
    bib = make_bib()
    actor = User.objects.create_user("pustakawan_klaim", password="x", is_staff=True)
    today = date(2026, 6, 15)

    active = create_subscription(
        actor=actor,
        bib_id=bib.pk,
        frequency="monthly",
        start_date=date(2026, 1, 1),
        claim_after_days=7,
    )
    # Batas cutoff = 15 Juni - 7 hari = 8 Juni; expected_date harus < 8 Juni.
    overdue = add_issue(
        active.pk, actor=actor, volume="1", issue_number="1", expected_date=date(2026, 6, 7)
    )
    on_boundary = add_issue(
        active.pk, actor=actor, volume="1", issue_number="2", expected_date=date(2026, 6, 8)
    )
    recent = add_issue(
        active.pk, actor=actor, volume="1", issue_number="3", expected_date=date(2026, 6, 14)
    )
    already_received = add_issue(
        active.pk, actor=actor, volume="1", issue_number="4", expected_date=date(2026, 6, 1)
    )
    already_received.status = SerialIssue.Status.RECEIVED
    already_received.received_date = date(2026, 6, 2)
    already_received.save(update_fields=["status", "received_date"])
    already_claimed = add_issue(
        active.pk, actor=actor, volume="1", issue_number="5", expected_date=date(2026, 6, 1)
    )
    already_claimed.status = SerialIssue.Status.CLAIMED
    already_claimed.save(update_fields=["status"])

    # Langganan nonaktif tidak ikut diklaim.
    inactive = create_subscription(
        actor=actor,
        bib_id=bib.pk,
        frequency="monthly",
        start_date=date(2026, 1, 1),
        claim_after_days=7,
        is_active=False,
    )
    # Data lama pada langganan nonaktif/berakhir dibuat langsung (service menolak tambah baru).
    inactive_issue = SerialIssue.objects.create(
        subscription=inactive, volume="1", issue_number="1", expected_date=date(2026, 6, 1)
    )

    # Langganan yang sudah berakhir tidak ikut diklaim.
    ended = create_subscription(
        actor=actor,
        bib_id=bib.pk,
        frequency="monthly",
        start_date=date(2025, 1, 1),
        end_date=date(2026, 6, 14),
        claim_after_days=7,
    )
    ended_issue = SerialIssue.objects.create(
        subscription=ended, volume="1", issue_number="1", expected_date=date(2026, 6, 1)
    )

    # Langganan dengan end_date = hari ini masih aktif -> ikut diklaim.
    ends_today = create_subscription(
        actor=actor,
        bib_id=bib.pk,
        frequency="weekly",
        start_date=date(2026, 1, 1),
        end_date=today,
        claim_after_days=3,
    )
    ends_today_issue = SerialIssue.objects.create(
        subscription=ends_today,
        volume="2",
        issue_number="1",
        expected_date=date(2026, 6, 11),
    )

    count = claim_overdue_issues(now=today)
    assert count == 2

    for obj in (overdue, ends_today_issue):
        obj.refresh_from_db()
        assert obj.status == SerialIssue.Status.CLAIMED
        assert obj.claimed_at is not None
    for obj in (
        on_boundary,
        recent,
        already_received,
        already_claimed,
        inactive_issue,
        ended_issue,
    ):
        obj.refresh_from_db()
    assert on_boundary.status == SerialIssue.Status.EXPECTED
    assert recent.status == SerialIssue.Status.EXPECTED
    assert already_received.status == SerialIssue.Status.RECEIVED
    assert already_received.claimed_at is None
    assert already_claimed.claimed_at is None
    assert inactive_issue.status == SerialIssue.Status.EXPECTED
    assert ended_issue.status == SerialIssue.Status.EXPECTED

    claim_logs = AuditLog.objects.filter(action="serial.issue_claim")
    assert claim_logs.count() == 2
    assert set(claim_logs.values_list("entity_id", flat=True)) == {
        str(overdue.pk),
        str(ends_today_issue.pk),
    }
    for log in claim_logs:
        assert log.entity_type == "serials.serialissue"
        assert log.metadata["subscription_id"] in {active.pk, ends_today.pk}

    # Panggilan kedua tidak mengklaim ulang.
    assert claim_overdue_issues(now=today) == 0


@pytest.mark.django_db
def test_claim_serials_management_command_output():
    bib = make_bib()
    actor = User.objects.create_user("pustakawan_cmd", password="x", is_staff=True)
    today = timezone.localdate()
    sub = create_subscription(
        actor=actor,
        bib_id=bib.pk,
        frequency="monthly",
        start_date=today - timedelta(days=120),
        claim_after_days=7,
    )
    issue = add_issue(
        sub.pk,
        actor=actor,
        volume="1",
        issue_number="1",
        expected_date=today - timedelta(days=30),
    )

    out = StringIO()
    call_command("claim_serials", stdout=out)
    output = out.getvalue()
    assert "1" in output
    assert "klaim" in output.lower()
    issue.refresh_from_db()
    assert issue.status == SerialIssue.Status.CLAIMED
    assert AuditLog.objects.filter(action="serial.issue_claim", entity_id=str(issue.pk)).exists()

    # Saat tidak ada yang terlambat, command mencetak 0.
    out = StringIO()
    call_command("claim_serials", stdout=out)
    assert "0" in out.getvalue()


@pytest.mark.django_db
def test_issue_views_actions_claim_and_csrf(client):
    bib = make_bib()
    staff = serial_staff("staf_serials_ui")
    client.force_login(staff)
    sub = create_subscription(
        actor=staff,
        bib_id=bib.pk,
        frequency="monthly",
        start_date=date(2026, 1, 1),
    )
    detail_url = f"/staf/serials/{sub.pk}/"

    # Tambah terbitan lewat form di halaman detail.
    resp = client.post(
        f"/staf/serials/{sub.pk}/terbitan/tambah/",
        {
            "volume": "1",
            "issue_number": "1",
            "expected_date": "2026-02-01",
            "notes": "Edisi Februari",
        },
    )
    assert resp.status_code == 302
    assert resp.url == detail_url
    issue = SerialIssue.objects.get(subscription=sub, volume="1", issue_number="1")
    assert issue.expected_date == date(2026, 2, 1)
    assert AuditLog.objects.filter(action="serial_issue.create", entity_id=str(issue.pk)).exists()

    # Duplikat via POST -> kembali ke detail dengan pesan Indonesia.
    resp = client.post(
        f"/staf/serials/{sub.pk}/terbitan/tambah/",
        {"volume": "1", "issue_number": "1", "expected_date": "2026-02-01"},
        follow=True,
    )
    assert resp.status_code == 200
    assert "Terbitan dengan volume dan nomor ini sudah ada." in resp.content.decode()
    assert SerialIssue.objects.filter(subscription=sub).count() == 1

    # Form tidak valid (tanggal kosong) -> pesan validasi Indonesia.
    resp = client.post(
        f"/staf/serials/{sub.pk}/terbitan/tambah/",
        {"volume": "1", "issue_number": "2", "expected_date": ""},
        follow=True,
    )
    assert resp.status_code == 200
    assert "Tanggal perkiraan wajib diisi." in resp.content.decode()

    # Halaman detail menampilkan tombol terima & lewati untuk terbitan expected.
    html = client.get(detail_url).content.decode()
    assert 'data-testid="serial-issue-receive-button"' in html
    assert 'data-testid="serial-issue-skip-button"' in html

    # Terima lewat tombol POST.
    resp = client.post(f"/staf/serials/terbitan/{issue.pk}/terima/")
    assert resp.status_code == 302
    assert resp.url == detail_url
    issue.refresh_from_db()
    assert issue.status == SerialIssue.Status.RECEIVED
    assert issue.received_date == timezone.localdate()

    # Terima ulang -> pesan error Indonesia, status tetap received.
    resp = client.post(f"/staf/serials/terbitan/{issue.pk}/terima/", follow=True)
    assert resp.status_code == 200
    assert "Status terbitan tidak mengizinkan aksi ini." in resp.content.decode()
    issue.refresh_from_db()
    assert issue.status == SerialIssue.Status.RECEIVED

    # Tambah terbitan kedua lalu lewati lewat tombol.
    issue2 = add_issue(
        sub.pk, actor=staff, volume="1", issue_number="2", expected_date=date(2026, 3, 1)
    )
    resp = client.post(f"/staf/serials/terbitan/{issue2.pk}/lewati/")
    assert resp.status_code == 302
    issue2.refresh_from_db()
    assert issue2.status == SerialIssue.Status.SKIPPED

    # Klaim semua terbitan terlambat lewat tombol di daftar.
    today = timezone.localdate()
    late_sub = create_subscription(
        actor=staff,
        bib_id=bib.pk,
        frequency="monthly",
        start_date=today - timedelta(days=120),
        claim_after_days=7,
    )
    overdue = add_issue(
        late_sub.pk,
        actor=staff,
        volume="1",
        issue_number="1",
        expected_date=today - timedelta(days=30),
    )
    resp = client.post(CLAIM_URL, follow=True)
    assert resp.status_code == 200
    assert "1 terbitan ditandai sebagai klaim." in resp.content.decode()
    overdue.refresh_from_db()
    assert overdue.status == SerialIssue.Status.CLAIMED

    # Endpoint POST-only menolak GET dengan 405.
    for url in (
        f"/staf/serials/{sub.pk}/terbitan/tambah/",
        f"/staf/serials/terbitan/{issue.pk}/terima/",
        f"/staf/serials/terbitan/{issue.pk}/lewati/",
        CLAIM_URL,
    ):
        assert client.get(url).status_code == 405

    # Client yang memeriksa CSRF: POST tanpa token ditolak 403.
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(staff)
    resp = csrf_client.post(CLAIM_URL)
    assert resp.status_code == 403
    resp = csrf_client.get(detail_url)
    assert resp.status_code == 200
    csrf_token = resp.cookies["csrftoken"].value
    resp = csrf_client.post(
        f"/staf/serials/{sub.pk}/terbitan/tambah/",
        {
            "csrfmiddlewaretoken": csrf_token,
            "volume": "2",
            "issue_number": "1",
            "expected_date": "2026-04-01",
        },
    )
    assert resp.status_code == 302
    assert SerialIssue.objects.filter(subscription=sub, volume="2", issue_number="1").exists()


@pytest.mark.django_db
def test_serials_permissions_403_404_405_and_roles(client):
    bib = make_bib()
    sub = SerialSubscription.objects.create(
        bib=bib, frequency="monthly", start_date=date(2026, 1, 1)
    )
    issue = SerialIssue.objects.create(
        subscription=sub, volume="1", issue_number="1", expected_date=date(2026, 2, 1)
    )
    detail_url = f"/staf/serials/{sub.pk}/"
    edit_url = f"/staf/serials/{sub.pk}/ubah/"
    issue_add_url = f"/staf/serials/{sub.pk}/terbitan/tambah/"
    receive_url = f"/staf/serials/terbitan/{issue.pk}/terima/"
    skip_url = f"/staf/serials/terbitan/{issue.pk}/lewati/"

    # Anonymous diarahkan ke halaman login staf.
    resp = client.get(LIST_URL)
    assert resp.status_code == 302
    assert resp.url.startswith("/staf/login/")

    # Staf tanpa permission mendapat 403 di semua halaman & aksi.
    plain = User.objects.create_user("staf_kosong", password="x", is_staff=True)
    client.force_login(plain)
    for url in (LIST_URL, CREATE_URL, detail_url, edit_url, CLAIM_URL):
        assert client.get(url).status_code == 403
    for url in (issue_add_url, receive_url, skip_url, CLAIM_URL):
        assert client.post(url).status_code == 403

    # User non-staf ditolak 403.
    member = User.objects.create_user("anggota_serials", password="x", is_staff=False)
    client.force_login(member)
    assert client.get(LIST_URL).status_code == 403

    # Staf dengan izin lihat saja: boleh GET, ditolak 403 saat POST perubahan.
    viewer = serial_staff("staf_view_saja", "view_serialsubscription", "view_serialissue")
    client.force_login(viewer)
    assert client.get(LIST_URL).status_code == 200
    assert client.get(detail_url).status_code == 200
    assert client.get(edit_url).status_code == 403
    assert client.get(CREATE_URL).status_code == 403
    assert (
        client.post(issue_add_url, {"issue_number": "9", "expected_date": "2026-05-01"}).status_code
        == 403
    )
    assert client.post(receive_url).status_code == 403
    assert client.post(skip_url).status_code == 403
    assert client.post(CLAIM_URL).status_code == 403

    # 404 untuk data yang tidak ditemukan.
    full = serial_staff("staf_lengkap_serials")
    client.force_login(full)
    assert client.get("/staf/serials/999999/").status_code == 404
    assert client.get("/staf/serials/999999/ubah/").status_code == 404
    assert (
        client.post(
            "/staf/serials/999999/terbitan/tambah/",
            {"volume": "1", "issue_number": "1", "expected_date": "2026-02-01"},
        ).status_code
        == 404
    )
    assert client.post("/staf/serials/terbitan/999999/terima/").status_code == 404
    assert client.post("/staf/serials/terbitan/999999/lewati/").status_code == 404

    # Peran Pustakawan mendapat seluruh permission serials dan bisa mengakses halaman.
    ensure_roles()
    serial_codenames = set(
        Permission.objects.filter(content_type__app_label="serials").values_list(
            "codename", flat=True
        )
    )
    assert serial_codenames
    assert {
        "view_serialsubscription",
        "add_serialsubscription",
        "change_serialsubscription",
    } <= serial_codenames
    pustakawan_group = Group.objects.get(name="Pustakawan")
    assert (
        set(
            pustakawan_group.permissions.filter(content_type__app_label="serials").values_list(
                "codename", flat=True
            )
        )
        == serial_codenames
    )
    admin_group = Group.objects.get(name="Admin")
    assert admin_group.permissions.filter(content_type__app_label="serials").count() == len(
        serial_codenames
    )
    sirkulasi_group = Group.objects.get(name="Petugas Sirkulasi")
    assert sirkulasi_group.permissions.filter(content_type__app_label="serials").count() == 0

    pustakawan_user = User.objects.create_user(
        "pustakawan_role_serials", password="x", is_staff=True
    )
    pustakawan_user.groups.add(pustakawan_group)
    client.force_login(User.objects.get(pk=pustakawan_user.pk))
    assert client.get(LIST_URL).status_code == 200
    assert client.get(detail_url).status_code == 200
    assert client.get(CREATE_URL).status_code == 200

    sirkulasi_user = User.objects.create_user("sirkulasi_role_serials", password="x", is_staff=True)
    sirkulasi_user.groups.add(sirkulasi_group)
    client.force_login(User.objects.get(pk=sirkulasi_user.pk))
    assert client.get(LIST_URL).status_code == 403
    assert client.post(CLAIM_URL).status_code == 403


@pytest.mark.django_db
def test_nav_serials_partial_gated_by_permissions():
    rf = RequestFactory()

    no_perm = User.objects.create_user("tanpa_izin_serials", password="x", is_staff=True)
    req = rf.get("/")
    req.user = no_perm
    html = render_to_string("staff/_nav_serials.html", request=req)
    assert 'data-testid="serial-nav-subscriptions"' not in html

    viewer = serial_staff("nav_view_serials", "view_serialsubscription")
    req.user = viewer
    html = render_to_string("staff/_nav_serials.html", request=req)
    assert 'data-testid="serial-nav-subscriptions"' in html
    assert "Langganan Terbitan" in html

    full = serial_staff("nav_lengkap_serials")
    req.user = full
    html = render_to_string("staff/_nav_serials.html", request=req)
    assert 'data-testid="serial-nav-subscriptions"' in html


@pytest.mark.django_db
def test_serial_constraints_rejected_by_database():
    bib = make_bib()

    # end_date tidak boleh sebelum start_date (constraint database).
    with pytest.raises(IntegrityError), transaction.atomic():
        SerialSubscription.objects.create(
            bib=bib,
            frequency="monthly",
            start_date=date(2026, 5, 1),
            end_date=date(2026, 4, 1),
        )

    # end_date null tetap boleh.
    sub = SerialSubscription.objects.create(
        bib=bib,
        frequency="monthly",
        start_date=date(2026, 5, 1),
        end_date=None,
    )

    # Kombinasi langganan + volume + nomor terbitan harus unik.
    SerialIssue.objects.create(
        subscription=sub, volume="1", issue_number="1", expected_date=date(2026, 6, 1)
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        SerialIssue.objects.create(
            subscription=sub, volume="1", issue_number="1", expected_date=date(2026, 7, 1)
        )

    # Langganan lain boleh memakai volume + nomor yang sama.
    other_sub = SerialSubscription.objects.create(
        bib=bib, frequency="monthly", start_date=date(2026, 5, 1)
    )
    SerialIssue.objects.create(
        subscription=other_sub, volume="1", issue_number="1", expected_date=date(2026, 6, 1)
    )
    assert SerialIssue.objects.count() == 2


@pytest.mark.django_db
def test_serial_models_registered_in_admin():
    assert admin.site.is_registered(SerialSubscription)
    assert admin.site.is_registered(SerialIssue)

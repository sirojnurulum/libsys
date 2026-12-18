# Test cakupan i18n untuk pesan Python (form, error service, notifikasi, command, HTTP).
from datetime import date, datetime, timedelta
from io import StringIO
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.test import Client, override_settings
from django.utils import timezone, translation

from catalog.models import BibliographicRecord, Item
from circulation.forms import HolidayForm
from circulation.models import Loan
from circulation.views import _error_message as circulation_error_message
from digital.views import _lending_error_message
from notifications.models import NotificationLog
from notifications.services import _candidates
from patrons.forms import PatronRegistrationForm
from patrons.models import Patron
from sip2.protocol import error_message as sip2_error_message

ROOT = Path(__file__).resolve().parent.parent


# Fixture: pulihkan bahasa aktif ke default (id) agar tidak bocor ke test lain.
@pytest.fixture(autouse=True)
def _reset_language():
    yield
    translation.activate(settings.LANGUAGE_CODE)


def _make_superuser(username="staf_pyi18n"):
    return User.objects.create_superuser(username=username, password="x", email="staf@example.id")


def _make_patron(member_no="MPYI18N"):
    user = User.objects.create_user(
        username=member_no, password="x", email=f"{member_no.lower()}@example.id"
    )
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=f"Anggota {member_no}",
        email=f"{member_no.lower()}@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
    )


def test_locale_mo_files_present_and_non_empty():
    assert settings.USE_I18N is True
    for lang in ("id", "en"):
        mo = ROOT / "locale" / lang / "LC_MESSAGES" / "django.mo"
        po = ROOT / "locale" / lang / "LC_MESSAGES" / "django.po"
        assert po.exists() and mo.exists()
        assert mo.stat().st_size > 0
    # Pastikan msgid baru ada di katalog terjemahan.
    en_po = (ROOT / "locale" / "en" / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8")
    id_po = (ROOT / "locale" / "id" / "LC_MESSAGES" / "django.po").read_text(encoding="utf-8")
    for msgid in ("Eksemplar tidak ditemukan.", "Pengingat jatuh tempo: %(title)s"):
        assert f'msgid "{msgid}"' in en_po
        assert f'msgid "{msgid}"' in id_po


def test_python_error_maps_translate_under_override():
    with translation.override("en"):
        assert str(circulation_error_message("item_not_found")) == "Item not found."
        assert str(circulation_error_message("unknown_code")) == "An error occurred: unknown_code"
        assert (
            str(_lending_error_message("license_unavailable"))
            == "E-book license is currently inactive."
        )
        assert str(sip2_error_message("item_not_found")) == "Item not found."
    with translation.override("id"):
        assert str(circulation_error_message("item_not_found")) == "Eksemplar tidak ditemukan."
        assert (
            str(_lending_error_message("license_unavailable"))
            == "Lisensi e-book sedang tidak aktif."
        )
        assert str(sip2_error_message("item_not_found")) == "Koleksi tidak ditemukan."


def test_form_labels_and_errors_translate():
    with translation.override("en"):
        form = PatronRegistrationForm()
        assert form.fields["member_no"].label == "Member number"
        holiday = HolidayForm(data={})
        assert holiday.is_valid() is False
        assert "Holiday date is required." in str(holiday.errors["date"])
    with translation.override("id"):
        form = PatronRegistrationForm()
        assert form.fields["member_no"].label == "Nomor anggota"
        holiday = HolidayForm(data={})
        assert holiday.is_valid() is False
        assert "Tanggal libur wajib diisi." in str(holiday.errors["date"])


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_notification_subject_and_body_translate_without_sending_email():
    patron = _make_patron()
    today = date(2026, 12, 16)
    bib = BibliographicRecord.objects.create(title="Buku Uji I18N")
    item = Item.objects.create(bib=bib, barcode="BC-I18N", status="on_loan")
    Loan.objects.create(
        item=item,
        patron=patron,
        checked_out_at=timezone.make_aware(datetime(2026, 12, 14, 8, 0)),
        due_at=today + timedelta(days=1),
    )
    now = timezone.make_aware(datetime(2026, 12, 16, 8, 0))
    with translation.override("en"):
        candidates = _candidates(now, NotificationLog.Channel.EMAIL)
        assert len(candidates) == 1
        assert candidates[0].subject == "Due soon reminder: Buku Uji I18N"
        assert candidates[0].body.startswith('Hello Anggota MPYI18N, the book "Buku Uji I18N"')
        assert "is due on" in candidates[0].body
    with translation.override("id"):
        candidates = _candidates(now, NotificationLog.Channel.EMAIL)
        assert candidates[0].subject == "Pengingat jatuh tempo: Buku Uji I18N"
        assert candidates[0].body.startswith('Halo Anggota MPYI18N, buku "Buku Uji I18N"')
    # Tidak mengirim email sungguhan; outbox tetap kosong.
    assert len(mail.outbox) == 0


@pytest.mark.django_db
def test_management_command_output_translates():
    out_en = StringIO()
    with translation.override("en"):
        call_command("claim_serials", stdout=out_en)
    assert "issues marked as claimed" in out_en.getvalue()

    out_id = StringIO()
    with translation.override("id"):
        call_command("claim_serials", stdout=out_id)
    assert "terbitan ditandai sebagai klaim" in out_id.getvalue()


@pytest.mark.django_db
def test_http_staff_checkout_error_translates_by_accept_language():
    staff = _make_superuser()
    client = Client()
    client.force_login(staff)

    en = client.post(
        "/staf/sirkulasi/pinjam/",
        {"member": "TIDAK-ADA", "barcode": "TIDAK-ADA"},
        HTTP_ACCEPT_LANGUAGE="en",
    )
    assert en.status_code == 200
    assert "Item not found." in en.content.decode()

    id_resp = client.post(
        "/staf/sirkulasi/pinjam/",
        {"member": "TIDAK-ADA", "barcode": "TIDAK-ADA"},
        HTTP_ACCEPT_LANGUAGE="id",
    )
    assert id_resp.status_code == 200
    assert "Eksemplar tidak ditemukan." in id_resp.content.decode()


@pytest.mark.django_db
def test_http_patron_registration_form_labels_translate():
    staff = _make_superuser("staf_pyi18n_reg")
    client = Client()
    client.force_login(staff)

    en = client.get("/staf/anggota/daftar/", HTTP_ACCEPT_LANGUAGE="en")
    assert en.status_code == 200
    en_html = en.content.decode()
    assert "Member number" in en_html
    assert "Nomor anggota" not in en_html

    id_resp = client.get("/staf/anggota/daftar/", HTTP_ACCEPT_LANGUAGE="id")
    assert id_resp.status_code == 200
    assert "Nomor anggota" in id_resp.content.decode()


@pytest.mark.django_db
def test_http_oai_error_detail_translates():
    client = Client()
    en = client.get("/oai/?verb=ListSets", HTTP_ACCEPT_LANGUAGE="en")
    assert en.status_code == 200
    assert "This repository does not support sets yet." in en.content.decode()

    id_resp = client.get("/oai/?verb=ListSets", HTTP_ACCEPT_LANGUAGE="id")
    assert id_resp.status_code == 200
    assert "Repositori ini belum mendukung set." in id_resp.content.decode()

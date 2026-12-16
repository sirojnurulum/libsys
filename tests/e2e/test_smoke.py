from datetime import date, timedelta

import pytest
from django.contrib.auth.models import User
from django.core.files.base import ContentFile
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Loan, LoanPolicy
from digital.models import AllowedNetwork, EbookAsset, EbookLicense
from patrons.models import Patron
from patrons.services import register_patron

pytestmark = pytest.mark.e2e


def make_staff(username="staf-e2e", password="rahasia123"):
    return User.objects.create_user(
        username=username, password=password, is_staff=True, is_superuser=True
    )


def make_patron(member_no="E2E-001", password="rahasia123", opt_in=False):
    staff = User.objects.filter(is_superuser=True).first()
    if staff is None:
        staff = make_staff()
    return register_patron(
        member_no=member_no,
        full_name="Anggota E2E",
        email=f"{member_no.lower()}@example.id",
        phone="0812",
        category="general",
        membership_expires_at=date(2030, 12, 31),
        actor=staff,
        initial_password=password,
        history_retention_opt_in=opt_in,
    )


def staff_login(page, live_server, username="staf-e2e", password="rahasia123"):
    page.goto(f"{live_server.url}/staf/login/")
    page.get_by_test_id("staff-login-username-input").fill(username)
    page.get_by_test_id("staff-login-password-input").fill(password)
    page.get_by_test_id("staff-login-submit-button").click()
    page.wait_for_url(f"{live_server.url}/staf/")


def member_login(page, live_server, member_no="E2E-001", password="rahasia123"):
    page.goto(f"{live_server.url}/masuk/")
    page.get_by_test_id("member-login-username-input").fill(member_no)
    page.get_by_test_id("member-login-password-input").fill(password)
    page.get_by_test_id("member-login-submit-button").click()
    page.wait_for_url(f"{live_server.url}/akun/")


@pytest.mark.django_db(transaction=True)
def test_staff_login_checkout_and_checkin_smoke(page, live_server):
    make_staff()
    patron = make_patron()
    bib = BibliographicRecord.objects.create(title="Buku E2E Sirkulasi")
    item = Item.objects.create(bib=bib, barcode="E2E-BC-001")
    LoanPolicy.objects.create(
        patron_category="general",
        item_type="book",
        loan_days=7,
        renewal_days=3,
        max_items=3,
        max_renewals=1,
    )

    staff_login(page, live_server)
    page.goto(f"{live_server.url}/staf/sirkulasi/pinjam/")
    page.get_by_test_id("checkout-member-input").fill(patron.member_no)
    page.get_by_test_id("checkout-barcode-input").fill(item.barcode)
    page.get_by_test_id("checkout-submit-button").click()
    page.get_by_test_id("checkout-result").wait_for()
    assert "Jatuh tempo" in page.get_by_test_id("checkout-result").inner_text()
    assert Loan.objects.filter(item=item, returned_at__isnull=True).count() == 1

    page.goto(f"{live_server.url}/staf/sirkulasi/kembali/")
    page.get_by_test_id("checkin-barcode-input").fill(item.barcode)
    page.get_by_test_id("checkin-submit-button").click()
    page.get_by_test_id("checkin-result").wait_for()
    assert "Tidak ada denda" in page.get_by_test_id("checkin-result").inner_text()
    item.refresh_from_db()
    assert item.status == "available"


@pytest.mark.django_db(transaction=True)
def test_member_register_login_reserve_and_renew_smoke(page, live_server):
    staff = make_staff()
    staff_login(page, live_server, staff.username)
    page.goto(f"{live_server.url}/staf/anggota/daftar/")
    page.get_by_test_id("patron-member-no-input").fill("E2E-REG-1")
    page.get_by_test_id("patron-full-name-input").fill("Anggota Baru E2E")
    page.get_by_test_id("patron-email-input").fill("e2e-reg-1@example.id")
    page.get_by_test_id("patron-category-select").select_option("general")
    page.get_by_test_id("patron-expiry-input").fill("2030-12-31")
    page.get_by_test_id("patron-password-input").fill("rahasia123")
    page.get_by_test_id("patron-register-submit-button").click()
    page.wait_for_url(f"{live_server.url}/staf/")

    patron = Patron.objects.get(member_no="E2E-REG-1")
    bib = BibliographicRecord.objects.create(title="Buku E2E Reservasi")
    item = Item.objects.create(bib=bib, barcode="E2E-BC-RES")
    LoanPolicy.objects.create(
        patron_category="general",
        item_type="book",
        loan_days=7,
        renewal_days=5,
        max_items=3,
        max_renewals=1,
    )
    loan = Loan.objects.create(
        item=item,
        patron=patron,
        checked_out_at=timezone.now(),
        due_at=timezone.localdate() + timedelta(days=2),
    )
    item.status = "on_loan"
    item.save(update_fields=["status"])

    page.context.clear_cookies()
    member_login(page, live_server, "E2E-REG-1")
    page.goto(f"{live_server.url}/katalog/{bib.pk}/")
    page.get_by_test_id("opac-reserve-button").click()
    page.wait_for_url(f"{live_server.url}/katalog/{bib.pk}/")

    page.goto(f"{live_server.url}/akun/")
    page.get_by_test_id("renew-loan-button").click()
    page.wait_for_url(f"{live_server.url}/akun/")
    loan.refresh_from_db()
    assert loan.renewal_count == 1
    assert loan.due_at == timezone.localdate() + timedelta(days=5)


@pytest.mark.django_db(transaction=True)
def test_ebook_borrow_and_read_smoke(page, live_server, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    AllowedNetwork.objects.create(label="E2E Lokal", cidr="127.0.0.0/8")
    patron = make_patron("E2E-EBOOK")
    ebook = EbookAsset(title="E-book E2E", format="pdf", is_published=True)
    ebook.file.save("e2e.pdf", ContentFile(b"%PDF-1.4\n%%EOF\n"), save=False)
    ebook.save()
    EbookLicense.objects.create(ebook=ebook, concurrent_loans=1, loan_days=3, is_active=True)

    page.context.clear_cookies()
    member_login(page, live_server, patron.member_no)
    page.goto(f"{live_server.url}/ebook/{ebook.pk}/")
    page.get_by_test_id("ebook-borrow-button").click()
    page.get_by_test_id("ebook-return-button").wait_for()
    page.get_by_test_id("ebook-read-button").click()
    page.get_by_test_id("ebook-watermark").wait_for()
    assert patron.member_no in page.get_by_test_id("ebook-watermark").inner_text()
    assert page.get_by_test_id("ebook-viewer").get_attribute("src").startswith(
        f"/ebook/{ebook.pk}/stream/"
    )


@pytest.mark.django_db(transaction=True)
def test_kiosk_heartbeat_and_member_booking_smoke(page, live_server):
    make_staff()
    patron = make_patron("E2E-BOOK")
    staff_login(page, live_server)
    page.goto(f"{live_server.url}/staf/kiosk/workstation/baru/")
    page.get_by_test_id("kiosk-workstation-name-input").fill("PC E2E")
    page.get_by_test_id("kiosk-workstation-code-input").fill("E2E-PC-1")
    page.get_by_test_id("kiosk-workstation-location-input").fill("Lobi")
    page.get_by_test_id("kiosk-workstation-submit-button").click()
    token = page.get_by_test_id("kiosk-new-token").inner_text().strip()
    assert token

    heartbeat = page.request.post(
        f"{live_server.url}/api/kiosk/heartbeat/",
        headers={"X-Agent-Token": token},
        data={"agent_version": "e2e", "status": "online"},
    )
    assert heartbeat.status == 200
    assert heartbeat.json()["workstation"]["code"] == "E2E-PC-1"

    page.goto(f"{live_server.url}/staf/kiosk/")
    assert "PC E2E" in page.content()

    page.context.clear_cookies()
    member_login(page, live_server, patron.member_no)
    start = timezone.localtime(timezone.now() + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M")
    page.get_by_test_id("booking-workstation-select").select_option(label="E2E-PC-1 — PC E2E")
    page.get_by_test_id("booking-start-input").fill(start)
    page.get_by_test_id("booking-duration-input").fill("60")
    page.get_by_test_id("booking-submit-button").click()
    page.get_by_test_id("booking-cancel-button").wait_for()


@pytest.mark.django_db(transaction=True)
def test_opac_and_pwa_endpoints_smoke(page, live_server):
    BibliographicRecord.objects.create(title="Buku E2E OPAC")
    page.goto(f"{live_server.url}/katalog/")
    assert page.get_by_test_id("opac-search-input").is_visible()
    assert page.get_by_test_id("offline-banner").count() == 1
    manifest = page.request.get(f"{live_server.url}/manifest.webmanifest")
    assert manifest.status == 200
    assert "application/manifest+json" in manifest.headers["content-type"]
    service_worker = page.request.get(f"{live_server.url}/sw.js")
    assert service_worker.status == 200
    assert service_worker.headers["service-worker-allowed"] == "/"
    offline = page.request.get(f"{live_server.url}/offline/")
    assert offline.status == 200
    assert "offline-page" in offline.text()

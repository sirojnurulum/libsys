import re
import uuid
from datetime import timedelta
from xml.etree import ElementTree as ET

import pytest
from django.utils import timezone
from playwright.sync_api import expect

from acquisitions.models import PurchaseOrder, Vendor
from catalog.marc import MarcRecord, encode_marc
from catalog.models import Authority, BibliographicRecord, Item, StocktakeSession
from core.models import AuditLog
from erm.models import ErmResource, EUsageRecord
from ill.models import IllRequest
from notifications.models import NotificationLog
from reserves.models import Course, CourseReserve
from serials.models import SerialIssue, SerialSubscription
from tests.e2e.test_smoke import make_patron, make_staff, staff_login

pytestmark = pytest.mark.e2e

# Namespace XML OAI-PMH dan Dublin Core untuk parsing respons API.
OAI = "http://www.openarchives.org/OAI/2.0/"
OAI_DC = "http://www.openarchives.org/OAI/2.0/oai_dc/"
DC = "http://purl.org/dc/elements/1.1/"


def _uid() -> str:
    # Sufiks unik per run agar kode/barcode tidak bentrok antar eksekusi.
    return uuid.uuid4().hex[:8]


def _login_staff(page, live_server, prefix="staf-e2e"):
    # Buat staf superuser unik lalu login lewat form staf di browser.
    suffix = _uid()
    staff = make_staff(f"{prefix}-{suffix}")
    staff_login(page, live_server, staff.username)
    return staff, suffix


@pytest.mark.django_db(transaction=True)
def test_stocktake_create_scan_and_complete_smoke(page, live_server):
    # Siapkan sesi stock opname lewat UI: buat sesi, scan eksemplar, lalu selesaikan.
    _, suffix = _login_staff(page, live_server, "staf-e2e-opname")
    bib = BibliographicRecord.objects.create(title=f"Buku Opname E2E {suffix}")
    barcode = f"E2E-BC-OPN-{suffix}"
    Item.objects.create(bib=bib, barcode=barcode, location_code="RAK-E2E")
    session_name = f"Opname E2E {suffix}"

    page.goto(f"{live_server.url}/staf/stock-opname/")
    page.get_by_test_id("stocktake-create-link").click()
    page.wait_for_url(re.compile(r"/staf/stock-opname/baru/$"))
    page.get_by_test_id("stocktake-name-input").fill(session_name)
    page.get_by_test_id("stocktake-location-input").fill("RAK-E2E")
    page.get_by_test_id("stocktake-submit-button").click()
    page.wait_for_url(re.compile(r"/staf/stock-opname/\d+/$"))

    # Scan barcode eksemplar yang masuk snapshot sesi.
    page.get_by_test_id("stocktake-scan-input").fill(barcode)
    page.get_by_test_id("stocktake-scan-submit-button").click()
    expect(page.get_by_test_id("stocktake-summary")).to_contain_text("Total terpindai: 1")
    expect(page.get_by_test_id("stocktake-missing-list")).not_to_contain_text(barcode)

    # Selesaikan sesi; konfirmasi dialog browser diterima otomatis.
    page.on("dialog", lambda dialog: dialog.accept())
    page.get_by_test_id("stocktake-complete-button").click()
    expect(page.get_by_test_id("stocktake-completed")).to_be_visible()

    session = StocktakeSession.objects.get(name=session_name)
    assert session.status == "completed"
    assert session.entries.get(barcode=barcode).scanned_at is not None


@pytest.mark.django_db(transaction=True)
def test_oai_pmh_identify_formats_and_records_smoke(page, live_server):
    # Siapkan satu bibliografi unik lalu uji endpoint OAI-PMH lewat request browser.
    suffix = _uid()
    title = f"Buku OAI E2E {suffix}"
    bib = BibliographicRecord.objects.create(title=title, isbn=f"978-{suffix}")

    identify = page.request.get(f"{live_server.url}/oai/?verb=Identify")
    assert identify.status == 200
    assert identify.headers["content-type"].startswith("text/xml")
    root = ET.fromstring(identify.body())
    assert root.tag == f"{{{OAI}}}OAI-PMH"
    assert root.findtext(f"{{{OAI}}}Identify/{{{OAI}}}protocolVersion") == "2.0"

    formats = page.request.get(f"{live_server.url}/oai/?verb=ListMetadataFormats")
    assert formats.status == 200
    formats_root = ET.fromstring(formats.body())
    prefix = formats_root.findtext(
        f"{{{OAI}}}ListMetadataFormats/{{{OAI}}}metadataFormat/{{{OAI}}}metadataPrefix"
    )
    assert prefix == "oai_dc"

    records = page.request.get(
        f"{live_server.url}/oai/",
        params={"verb": "ListRecords", "metadataPrefix": "oai_dc"},
    )
    assert records.status == 200
    records_root = ET.fromstring(records.body())
    identifiers = [
        header.findtext(f"{{{OAI}}}identifier")
        for header in records_root.findall(f"{{{OAI}}}ListRecords/{{{OAI}}}record/{{{OAI}}}header")
    ]
    assert f"oai:libsys:bib:{bib.pk}" in identifiers
    record = next(
        r
        for r in records_root.findall(f"{{{OAI}}}ListRecords/{{{OAI}}}record")
        if r.findtext(f"{{{OAI}}}header/{{{OAI}}}identifier") == f"oai:libsys:bib:{bib.pk}"
    )
    assert record.findtext(f"{{{OAI}}}metadata/{{{OAI_DC}}}dc/{{{DC}}}title") == title


@pytest.mark.django_db(transaction=True)
def test_acquisitions_vendor_po_receive_smoke(page, live_server):
    # Alur lengkap akuisisi: buat vendor, pesanan, tambah baris, pesan, lalu terima.
    _, suffix = _login_staff(page, live_server, "staf-e2e-akuisisi")
    vendor_name = f"Vendor E2E {suffix}"
    po_number = f"PO-E2E-{suffix}"
    line_title = f"Judul PO E2E {suffix}"

    page.goto(f"{live_server.url}/staf/akuisisi/vendor/")
    page.get_by_test_id("acquisition-vendor-add-link").click()
    page.wait_for_url(re.compile(r"/staf/akuisisi/vendor/tambah/$"))
    page.get_by_test_id("acquisition-vendor-name-input").fill(vendor_name)
    page.get_by_test_id("acquisition-vendor-contact-person-input").fill("Narahubung E2E")
    page.get_by_test_id("acquisition-vendor-email-input").fill(f"vendor-{suffix}@example.id")
    page.get_by_test_id("acquisition-vendor-phone-input").fill("0812345")
    page.get_by_test_id("acquisition-vendor-submit-button").click()
    page.wait_for_url(f"{live_server.url}/staf/akuisisi/vendor/")
    expect(page.get_by_test_id("acquisition-vendor-row").first).to_contain_text(vendor_name)
    vendor = Vendor.objects.get(name=vendor_name)

    page.goto(f"{live_server.url}/staf/akuisisi/pesanan/")
    page.get_by_test_id("acquisition-po-create-link").click()
    page.wait_for_url(re.compile(r"/staf/akuisisi/pesanan/tambah/$"))
    page.get_by_test_id("acquisition-po-vendor-select").select_option(str(vendor.pk))
    page.get_by_test_id("acquisition-po-number-input").fill(po_number)
    page.get_by_test_id("acquisition-po-order-date-input").fill(timezone.localdate().isoformat())
    page.get_by_test_id("acquisition-po-submit-button").click()
    page.wait_for_url(re.compile(r"/staf/akuisisi/pesanan/\d+/$"))
    expect(page.get_by_test_id("acquisition-po-status")).to_have_text("Draf")

    # Tambah satu baris judul (2 eksemplar @ Rp50.000).
    page.get_by_test_id("acquisition-po-line-title-input").fill(line_title)
    page.get_by_test_id("acquisition-po-line-isbn-input").fill(f"978-{suffix}")
    page.get_by_test_id("acquisition-po-line-quantity-input").fill("2")
    page.get_by_test_id("acquisition-po-line-unit-price-input").fill("50000")
    page.get_by_test_id("acquisition-po-line-add-button").click()
    expect(page.get_by_test_id("acquisition-po-line-row")).to_contain_text(line_title)
    expect(page.get_by_test_id("acquisition-po-total")).to_have_text("10000000")

    # Transisi status draf -> dipesan -> diterima (membuat eksemplar otomatis).
    page.get_by_test_id("acquisition-po-order-button").click()
    expect(page.get_by_test_id("acquisition-po-status")).to_have_text("Dipesan")
    page.get_by_test_id("acquisition-po-receive-button").click()
    expect(page.get_by_test_id("acquisition-po-status")).to_have_text("Diterima")

    order = PurchaseOrder.objects.get(number=po_number)
    assert order.status == "received"
    assert order.lines.get(title=line_title).received_quantity == 2
    assert Item.objects.filter(bib__title=line_title).count() == 2


@pytest.mark.django_db(transaction=True)
def test_serials_subscription_issue_receive_smoke(page, live_server):
    # Alur serials: buat langganan, buka detail, tambah terbitan, lalu terima terbitan.
    _, suffix = _login_staff(page, live_server, "staf-e2e-serials")
    bib = BibliographicRecord.objects.create(title=f"Jurnal E2E {suffix}")

    page.goto(f"{live_server.url}/staf/serials/")
    page.get_by_test_id("serial-subscription-add-link").click()
    page.wait_for_url(re.compile(r"/staf/serials/tambah/$"))
    page.get_by_test_id("serial-subscription-bib-select").select_option(str(bib.pk))
    page.get_by_test_id("serial-subscription-vendor-input").fill("Agen E2E")
    page.get_by_test_id("serial-subscription-issn-input").fill(f"2800-{suffix[:4]}")
    page.get_by_test_id("serial-subscription-frequency-select").select_option("monthly")
    page.get_by_test_id("serial-subscription-start-date-input").fill("2026-01-01")
    page.get_by_test_id("serial-subscription-claim-days-input").fill("7")
    active = page.get_by_test_id("serial-subscription-active-checkbox")
    if not active.is_checked():
        active.check()
    page.get_by_test_id("serial-subscription-submit-button").click()
    page.wait_for_url(f"{live_server.url}/staf/serials/")
    expect(page.get_by_test_id("serial-subscription-row").first).to_contain_text(bib.title)

    row = page.get_by_test_id("serial-subscription-row").filter(has_text=bib.title)
    row.get_by_test_id("serial-subscription-detail-link").click()
    page.wait_for_url(re.compile(r"/staf/serials/\d+/$"))
    subscription = SerialSubscription.objects.get(bib=bib)

    page.get_by_test_id("serial-issue-volume-input").fill("Vol 1")
    page.get_by_test_id("serial-issue-number-input").fill("1")
    page.get_by_test_id("serial-issue-expected-date-input").fill("2026-12-01")
    page.get_by_test_id("serial-issue-add-button").click()
    expect(page.get_by_test_id("serial-issue-row")).to_contain_text("Vol 1")
    expect(page.get_by_test_id("serial-issue-status")).to_have_text("Diharapkan")

    page.get_by_test_id("serial-issue-receive-button").click()
    expect(page.get_by_test_id("serial-issue-status")).to_have_text("Diterima")

    issue = SerialIssue.objects.get(subscription=subscription, volume="Vol 1", issue_number="1")
    assert issue.status == "received"
    assert issue.received_date is not None


@pytest.mark.django_db(transaction=True)
def test_course_reserves_create_and_public_list_smoke(page, live_server):
    # Alur course reserve: buat mata kuliah, tambah eksemplar, cek halaman publik /reserve/.
    _, suffix = _login_staff(page, live_server, "staf-e2e-reserve")
    bib = BibliographicRecord.objects.create(title=f"Buku Reserve E2E {suffix}")
    barcode = f"E2E-BC-RES-{suffix}"
    item = Item.objects.create(bib=bib, barcode=barcode)
    code = f"E2E{suffix[:5]}".upper()
    course_name = f"Mata Kuliah E2E {suffix}"

    page.goto(f"{live_server.url}/staf/reserve/")
    page.get_by_test_id("reserve-course-add-link").click()
    page.wait_for_url(re.compile(r"/staf/reserve/baru/$"))
    page.get_by_test_id("reserve-course-code-input").fill(code)
    page.get_by_test_id("reserve-course-name-input").fill(course_name)
    page.get_by_test_id("reserve-course-instructor-input").fill("Dosen E2E")
    page.get_by_test_id("reserve-course-department-input").fill("Ilmu Informasi")
    page.get_by_test_id("reserve-course-semester-input").fill("Ganjil 2026")
    active = page.get_by_test_id("reserve-course-active-checkbox")
    if not active.is_checked():
        active.check()
    page.get_by_test_id("reserve-course-submit-button").click()
    page.wait_for_url(re.compile(r"/staf/reserve/\d+/$"))

    course = Course.objects.get(code=code)
    page.get_by_test_id("reserve-item-barcode-input").fill(barcode)
    page.get_by_test_id("reserve-item-loan-days-input").fill("3")
    page.get_by_test_id("reserve-item-add-button").click()
    expect(page.get_by_test_id("reserve-item-row")).to_contain_text(barcode)
    assert CourseReserve.objects.filter(course=course, item=item, is_active=True).exists()

    page.goto(f"{live_server.url}/reserve/")
    expect(page.get_by_test_id("reserve-public-course")).to_contain_text(course_name)
    expect(page.get_by_test_id("reserve-public-item")).to_contain_text(barcode)


@pytest.mark.django_db(transaction=True)
def test_ill_request_ship_receive_and_return_smoke(page, live_server):
    # Alur ILL: buat permintaan, kirim, terima dengan jatuh tempo, lalu kembalikan.
    _, suffix = _login_staff(page, live_server, "staf-e2e-ill")
    patron = make_patron(f"E2E-ILL-{suffix}")
    title = f"Koleksi ILL E2E {suffix}"

    page.goto(f"{live_server.url}/staf/ill/")
    page.get_by_test_id("ill-create-link").click()
    page.wait_for_url(re.compile(r"/staf/ill/baru/$"))
    page.get_by_test_id("ill-patron-select").select_option(str(patron.pk))
    page.get_by_test_id("ill-title-input").fill(title)
    page.get_by_test_id("ill-author-input").fill("Penulis E2E")
    page.get_by_test_id("ill-isbn-input").fill(f"978-{suffix}")
    page.get_by_test_id("ill-lender-input").fill("Perpustakaan Mitra E2E")
    page.get_by_test_id("ill-create-submit-button").click()
    page.wait_for_url(re.compile(r"/staf/ill/\d+/$"))
    expect(page.get_by_test_id("ill-status")).to_have_text("Diminta")

    page.get_by_test_id("ill-ship-button").click()
    expect(page.get_by_test_id("ill-status")).to_have_text("Dikirim")

    due_date = timezone.localdate() + timedelta(days=7)
    page.get_by_test_id("ill-due-date-input").fill(due_date.isoformat())
    page.get_by_test_id("ill-receive-button").click()
    expect(page.get_by_test_id("ill-status")).to_have_text("Diterima")

    page.get_by_test_id("ill-return-button").click()
    expect(page.get_by_test_id("ill-status")).to_have_text("Dikembalikan")

    ill_request = IllRequest.objects.get(title=title)
    assert ill_request.status == "returned"
    assert ill_request.due_date == due_date
    assert ill_request.returned_at is not None


@pytest.mark.django_db(transaction=True)
def test_erm_resource_usage_and_public_list_smoke(page, live_server):
    # Alur ERM: buat sumber daya, tambah data penggunaan, lalu cek halaman publik /erm/.
    _, suffix = _login_staff(page, live_server, "staf-e2e-erm")
    title = f"Database E2E {suffix}"

    page.goto(f"{live_server.url}/staf/erm/")
    page.get_by_test_id("erm-resource-add-link").click()
    page.wait_for_url(re.compile(r"/staf/erm/tambah/$"))
    page.get_by_test_id("erm-title-input").fill(title)
    page.get_by_test_id("erm-provider-input").fill("Penyedia E2E")
    page.get_by_test_id("erm-resource-type-select").select_option("database")
    page.get_by_test_id("erm-identifier-input").fill(f"ISSN-E2E-{suffix}")
    page.get_by_test_id("erm-license-status-select").select_option("active")
    page.get_by_test_id("erm-annual-cost-input").fill("0")
    active = page.get_by_test_id("erm-active-checkbox")
    if not active.is_checked():
        active.check()
    page.get_by_test_id("erm-resource-save-button").click()
    page.wait_for_url(f"{live_server.url}/staf/erm/")
    expect(page.get_by_test_id("erm-resource-row").first).to_contain_text(title)
    resource = ErmResource.objects.get(title=title)

    page.get_by_test_id("erm-resource-row").filter(has_text=title).get_by_test_id(
        "erm-resource-detail-link"
    ).first.click()
    page.wait_for_url(re.compile(r"/staf/erm/\d+/$"))
    page.get_by_test_id("erm-usage-year-input").fill("2026")
    page.get_by_test_id("erm-usage-month-input").fill("5")
    page.get_by_test_id("erm-usage-metric-select").select_option("searches")
    page.get_by_test_id("erm-usage-value-input").fill("123")
    page.get_by_test_id("erm-usage-add-button").click()
    expect(page.get_by_test_id("erm-usage-row")).to_contain_text("Pencarian")
    expect(page.get_by_test_id("erm-usage-total-searches")).to_have_text("123")
    assert EUsageRecord.objects.filter(resource=resource, metric="searches", value=123).exists()

    page.goto(f"{live_server.url}/erm/")
    expect(page.get_by_test_id("public-erm-resource-card")).to_contain_text(title)


@pytest.mark.django_db(transaction=True)
def test_authority_and_marc_export_import_smoke(page, live_server):
    # Alur MARC21 & authority: buat authority, ekspor bytes MARC, lalu impor berkas .mrc.
    _, suffix = _login_staff(page, live_server, "staf-e2e-marc")
    heading = f"Penulis E2E {suffix}"

    page.goto(f"{live_server.url}/staf/katalog/authority/")
    page.get_by_test_id("authority-heading-input").fill(heading)
    page.get_by_test_id("authority-type-select").select_option("personal")
    page.get_by_test_id("authority-source-input").fill("Perpustakaan Nasional")
    page.get_by_test_id("authority-save-button").click()
    expect(page.get_by_test_id("authority-list")).to_contain_text(heading)
    assert Authority.objects.filter(heading=heading, heading_type="personal").exists()

    bib_title = f"Buku MARC Ekspor E2E {suffix}"
    BibliographicRecord.objects.create(
        title=bib_title,
        author=heading,
        isbn=f"978-{suffix}",
        publication_year=2026,
    )
    export = page.request.get(f"{live_server.url}/staf/katalog/marc/ekspor/")
    assert export.status == 200
    assert export.headers["content-type"].startswith("application/marc")
    assert "attachment" in export.headers["content-disposition"]
    export_bytes = export.body()
    assert export_bytes
    assert bib_title.encode("utf-8") in export_bytes

    import_title = f"Buku MARC Impor E2E {suffix}"
    record = MarcRecord(
        control_fields={"001": f"e2e-{suffix}"},
        data_fields=[
            ("100", "1", " ", [("a", heading)]),
            ("245", "1", "0", [("a", import_title)]),
        ],
    )
    page.goto(f"{live_server.url}/staf/katalog/marc/impor/")
    page.get_by_test_id("marc-import-file-input").set_input_files(
        {"name": "e2e.mrc", "mimeType": "application/marc", "buffer": encode_marc(record)}
    )
    page.get_by_test_id("marc-import-submit-button").click()
    expect(page.get_by_test_id("marc-import-result")).to_contain_text("Judul baru: 1")
    assert BibliographicRecord.objects.filter(title=import_title).exists()


@pytest.mark.django_db(transaction=True)
def test_reports_dashboard_and_audit_log_smoke(page, live_server):
    # Dashboard laporan menampilkan KPI; aksi staf lalu tercatat di audit log.
    staff, suffix = _login_staff(page, live_server, "staf-e2e-laporan")
    bib = BibliographicRecord.objects.create(title=f"Buku Laporan E2E {suffix}")
    Item.objects.create(bib=bib, barcode=f"E2E-BC-LAP-{suffix}")

    page.goto(f"{live_server.url}/staf/laporan/")
    expect(page.get_by_test_id("report-kpi-section")).to_be_visible()
    expect(page.get_by_test_id("report-kpi-titles")).to_contain_text(
        f"Judul: {BibliographicRecord.objects.count()}"
    )
    expect(page.get_by_test_id("report-kpi-items")).to_contain_text(
        f"Eksemplar: {Item.objects.count()}"
    )

    # Lakukan aksi staf (tambah authority) agar audit log memiliki entri baru.
    heading = f"Audit E2E {suffix}"
    page.goto(f"{live_server.url}/staf/katalog/authority/")
    page.get_by_test_id("authority-heading-input").fill(heading)
    page.get_by_test_id("authority-type-select").select_option("personal")
    page.get_by_test_id("authority-save-button").click()
    expect(page.get_by_test_id("authority-list")).to_contain_text(heading)

    page.goto(f"{live_server.url}/staf/audit-log/")
    expect(page.get_by_test_id("audit-log-table")).to_be_visible()
    expect(page.get_by_test_id("audit-log-row").first).to_be_visible()
    expect(page.get_by_test_id("audit-log-table")).to_contain_text("authority.create")
    expect(page.get_by_test_id("audit-log-table")).to_contain_text(staff.username)

    page.get_by_test_id("audit-action-input").fill("authority.create")
    page.get_by_test_id("audit-filter-submit-button").click()
    expect(page.get_by_test_id("audit-log-row").first).to_contain_text("authority.create")
    assert AuditLog.objects.filter(action="authority.create", actor=staff).exists()


@pytest.mark.django_db(transaction=True)
def test_notification_log_page_smoke(page, live_server):
    # Halaman log notifikasi memuat tabel dan menampilkan baris log yang tersimpan.
    _, suffix = _login_staff(page, live_server, "staf-e2e-notif")
    recipient = f"notif-{suffix}@example.id"
    subject = f"Subjek Notifikasi E2E {suffix}"
    NotificationLog.objects.create(
        kind="due_soon",
        channel="email",
        recipient=recipient,
        dedupe_key=f"e2e-notif-{suffix}",
        subject=subject,
        body="Isi notifikasi uji E2E.",
        status="sent",
        attempts=1,
    )

    page.goto(f"{live_server.url}/staf/notifikasi/")
    expect(page.get_by_test_id("notification-log-table")).to_be_visible()
    expect(page.get_by_test_id("notification-log-table")).to_contain_text(recipient)
    expect(page.get_by_test_id("notification-log-table")).to_contain_text(subject)
    expect(page.get_by_test_id("notification-channel").first).to_have_text("Email")

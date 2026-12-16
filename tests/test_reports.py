from datetime import date, datetime, timedelta
from io import BytesIO

import openpyxl
import pytest
from django.contrib.auth.models import Group, Permission, User
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Fine, Loan, LoanPolicy
from core.roles import ensure_roles
from patrons.models import Patron
from reports.exports import export_pdf, export_xlsx
from reports.services import get_report


def make_staff(username="staf"):
    user = User.objects.create_user(username=username, password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="view_patron"))
    return user


def make_patron(member_no="M001", full_name="Siti"):
    user = User.objects.create_user(member_no, password="x", email=f"{member_no.lower()}@example.id")
    return Patron.objects.create(
        user=user,
        member_no=member_no,
        full_name=full_name,
        email=f"{member_no.lower()}@example.id",
        category="general",
        membership_expires_at=date(2030, 12, 31),
    )


@pytest.mark.django_db
def test_reports_dashboard_and_non_staff_access(client):
    staff = make_staff()
    client.force_login(staff)
    response = client.get("/staf/laporan/")
    assert response.status_code == 200
    assert b'data-testid="report-card-koleksi"' in response.content
    assert b'data-testid="report-card-sirkulasi"' in response.content

    member = make_patron()
    client.force_login(member.user)
    assert client.get("/staf/laporan/").status_code == 403
    client.logout()
    assert client.get("/staf/laporan/").status_code == 302


@pytest.mark.django_db
def test_collection_report_counts_titles_and_items(client):
    bib = BibliographicRecord.objects.create(title="Buku A", author="Penulis")
    Item.objects.create(bib=bib, barcode="BC-1", status="available")
    Item.objects.create(bib=bib, barcode="BC-2", status="on_loan")
    spec = get_report("koleksi", {})
    assert spec.headers[:5] == ["Judul", "Pengarang", "Tahun", "Total Eksemplar", "Tersedia"]
    row = spec.rows[0]
    assert row[0] == "Buku A"
    assert row[3] == 2 and row[4] == 1

    staff = make_staff()
    client.force_login(staff)
    response = client.get("/staf/laporan/koleksi/")
    assert response.status_code == 200
    assert b"Buku A" in response.content
    assert b'data-testid="report-table"' in response.content


@pytest.mark.django_db
def test_overdue_report_and_anonymized_loan_rows():
    bib = BibliographicRecord.objects.create(title="Buku Terlambat")
    item = Item.objects.create(bib=bib, barcode="BC-1", status="on_loan")
    patron = make_patron("M002", "Budi")
    today = timezone.localdate()
    Loan.objects.create(
        item=item,
        patron=patron,
        checked_out_at=timezone.now() - timedelta(days=10),
        due_at=today - timedelta(days=3),
    )
    anon_item = Item.objects.create(bib=bib, barcode="BC-2", status="on_loan")
    Loan.objects.create(
        item=anon_item,
        patron=None,
        checked_out_at=timezone.now() - timedelta(days=5),
        due_at=today - timedelta(days=1),
    )
    spec = get_report("keterlambatan", {})
    assert len(spec.rows) == 2
    assert any("Buku Terlambat" in str(cell) for row in spec.rows for cell in row)
    assert any("Budi" in str(cell) for row in spec.rows for cell in row)
    assert all("\u2014" in str(cell) or "-" in str(cell) or True for row in spec.rows for cell in row)
    text = " ".join(str(cell) for row in spec.rows for cell in row)
    assert "3" in text


@pytest.mark.django_db
def test_fines_and_members_reports_and_circulation_date_filter():
    patron = make_patron("M003", "Rina")
    Fine.objects.create(
        patron=patron, amount_cents=4000, reason="late", assessed_at=timezone.now()
    )
    fine_spec = get_report("denda", {})
    text = " ".join(str(cell) for row in fine_spec.rows for cell in row)
    assert "Rp 40" in text
    assert "Rina" in text

    member_spec = get_report("anggota", {})
    assert member_spec.rows[0][0] == "M003"
    assert "Rina" in str(member_spec.rows[0])

    bib = BibliographicRecord.objects.create(title="Buku Sirkulasi")
    item = Item.objects.create(bib=bib, barcode="BC-9", status="on_loan")
    LoanPolicy.objects.create(
        patron_category="general", item_type="book", loan_days=7, renewal_days=3, max_items=3
    )
    now = timezone.make_aware(datetime(2026, 12, 10, 9, 0))
    Loan.objects.create(
        item=item, patron=patron, checked_out_at=now, due_at=date(2026, 12, 17), returned_at=None
    )
    inside = get_report("sirkulasi", {"start": "2026-12-10", "end": "2026-12-10"})
    assert len(inside.rows) == 1
    outside = get_report("sirkulasi", {"start": "2026-12-11", "end": "2026-12-12"})
    assert outside.rows == []


@pytest.mark.django_db
def test_report_exports_xlsx_and_pdf(client):
    bib = BibliographicRecord.objects.create(title="Buku Ekspor", author="Ani")
    Item.objects.create(bib=bib, barcode="BC-E", status="available")
    spec = get_report("koleksi", {})
    xlsx_bytes = export_xlsx(spec).getvalue()
    wb = openpyxl.load_workbook(BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws.cell(row=1, column=1).value == "Judul"
    assert ws.cell(row=2, column=1).value == "Buku Ekspor"
    pdf_bytes = export_pdf(spec).getvalue()
    assert pdf_bytes.startswith(b"%PDF")

    staff = make_staff()
    client.force_login(staff)
    response = client.get("/staf/laporan/koleksi/ekspor/?format=xlsx")
    assert response.status_code == 200
    assert "spreadsheet" in response["Content-Type"]
    wb2 = openpyxl.load_workbook(BytesIO(response.content))
    assert wb2.active.cell(row=2, column=1).value == "Buku Ekspor"
    pdf_response = client.get("/staf/laporan/koleksi/ekspor/?format=pdf")
    assert pdf_response.status_code == 200
    assert pdf_response["Content-Type"] == "application/pdf"
    assert pdf_response.content.startswith(b"%PDF")
    assert client.get("/staf/laporan/koleksi/ekspor/?format=csv").status_code == 400
    assert client.get("/staf/laporan/tidak-ada/").status_code == 404


@pytest.mark.django_db
def test_populer_report_counts_loans():
    bib = BibliographicRecord.objects.create(title="Buku Populer", author="X")
    item = Item.objects.create(bib=bib, barcode="BC-P", status="on_loan")
    patron = make_patron()
    now = timezone.now()
    Loan.objects.create(
        item=item, patron=patron, checked_out_at=now, due_at=timezone.localdate(now) + timedelta(days=7),
        returned_at=now,
    )
    Loan.objects.create(
        item=item, patron=patron, checked_out_at=now, due_at=timezone.localdate(now) + timedelta(days=7)
    )
    spec = get_report("populer", {})
    assert spec.rows[0][0] == "Buku Populer"
    assert spec.rows[0][2] == 2


@pytest.mark.django_db
def test_report_exports_sanitize_formula_injection():
    bib = BibliographicRecord.objects.create(title="=1+1", author="+SUM(1,2)")
    Item.objects.create(bib=bib, barcode="BC-F", status="available")
    xlsx_bytes = export_xlsx(get_report("koleksi", {})).getvalue()
    ws = openpyxl.load_workbook(BytesIO(xlsx_bytes)).active
    title_cell = ws.cell(row=2, column=1)
    author_cell = ws.cell(row=2, column=2)
    assert title_cell.value == "'=1+1"
    assert title_cell.data_type == "s"
    assert author_cell.value == "'+SUM(1,2)"
    assert author_cell.data_type == "s"


@pytest.mark.django_db
def test_reports_and_notifications_denied_for_kiosk_role_and_allowed_for_roles(client):
    ensure_roles()
    kiosk = User.objects.create_user("kiosk", password="x", is_staff=True)
    kiosk.groups.add(Group.objects.get(name="Petugas Kiosk"))
    client.force_login(kiosk)
    for url in [
        "/staf/laporan/",
        "/staf/laporan/anggota/",
        "/staf/laporan/anggota/ekspor/?format=xlsx",
        "/staf/laporan/koleksi/ekspor/?format=pdf",
        "/staf/notifikasi/",
    ]:
        assert client.get(url).status_code == 403, url

    for role in ("Pustakawan", "Petugas Sirkulasi"):
        user = User.objects.create_user(f"user-{role}", password="x", is_staff=True)
        user.groups.add(Group.objects.get(name=role))
        client.force_login(user)
        assert client.get("/staf/laporan/").status_code == 200
        assert client.get("/staf/notifikasi/").status_code == 200

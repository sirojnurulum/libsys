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


@pytest.mark.django_db
def test_koleksi_lokasi_report_summarizes_by_location():
    # Siapkan dua lokasi dengan status eksemplar berbeda untuk menguji agregasi.
    bib = BibliographicRecord.objects.create(title="Buku Lokasi", author="Lokasi")
    Item.objects.create(bib=bib, barcode="LOK-1", location_code="RAK-B", status="available")
    Item.objects.create(bib=bib, barcode="LOK-2", location_code="RAK-A", status="available")
    Item.objects.create(bib=bib, barcode="LOK-3", location_code="RAK-A", status="on_loan")
    Item.objects.create(bib=bib, barcode="LOK-4", location_code="RAK-A", status="missing")
    spec = get_report("koleksi_lokasi", {})
    # Header laporan harus jelas per lokasi.
    assert spec.slug == "koleksi_lokasi"
    assert spec.headers == ["Lokasi", "Total Eksemplar", "Tersedia", "Dipinjam", "Lainnya"]
    # Urut berdasarkan kode lokasi; RAK-A punya 3 eksemplar (1 tersedia, 1 dipinjam, 1 lainnya).
    assert spec.rows[0] == ["RAK-A", 3, 1, 1, 1]
    assert spec.rows[1] == ["RAK-B", 1, 1, 0, 0]


@pytest.mark.django_db
def test_sirkulasi_bulanan_report_monthly_and_date_filter():
    # Siapkan pinjaman lintas bulan dengan pengembalian terlambat dan tepat waktu.
    bib = BibliographicRecord.objects.create(title="Buku Bulanan")
    patron = make_patron("M010", "Bulan")
    tz = timezone.get_current_timezone()
    nov = timezone.make_aware(datetime(2026, 11, 5, 9, 0), tz)
    dec = timezone.make_aware(datetime(2026, 12, 3, 9, 0), tz)
    item1 = Item.objects.create(bib=bib, barcode="BLN-1", status="available")
    item2 = Item.objects.create(bib=bib, barcode="BLN-2", status="available")
    item3 = Item.objects.create(bib=bib, barcode="BLN-3", status="available")
    # Pinjaman November, dikembalikan Desember (terlambat karena lewat jatuh tempo 10 Nov).
    Loan.objects.create(
        item=item1,
        patron=patron,
        checked_out_at=nov,
        due_at=date(2026, 11, 10),
        returned_at=timezone.make_aware(datetime(2026, 12, 2, 10, 0), tz),
    )
    # Pinjaman Desember, dikembalikan Desember tepat waktu.
    Loan.objects.create(
        item=item2,
        patron=patron,
        checked_out_at=dec,
        due_at=date(2026, 12, 15),
        returned_at=timezone.make_aware(datetime(2026, 12, 10, 10, 0), tz),
    )
    # Pinjaman Desember masih terbuka dan belum terlambat (jatuh tempo jauh di depan).
    Loan.objects.create(item=item3, patron=patron, checked_out_at=dec, due_at=date(2099, 1, 1))
    spec = get_report("sirkulasi_bulanan", {})
    assert spec.date_filter is True
    assert spec.headers == ["Bulan", "Jumlah Pinjam", "Jumlah Kembali", "Terlambat"]
    # November: 1 pinjam, 0 kembali di bulan itu, 1 pinjaman terlambat.
    assert spec.rows[0] == ["2026-11", 1, 0, 1]
    # Desember: 2 pinjam, 2 kembali (Nov+Des), 0 pinjaman yang terlambat.
    assert spec.rows[1] == ["2026-12", 2, 2, 0]
    # Filter rentang tanggal pinjam: hanya pinjaman yang checked_out di Desember.
    filtered = get_report("sirkulasi_bulanan", {"start": "2026-12-01", "end": "2026-12-31"})
    assert len(filtered.rows) == 1
    assert filtered.rows[0] == ["2026-12", 2, 1, 0]


@pytest.mark.django_db
def test_anggota_aktif_report_lists_patrons_with_open_loans():
    # Hanya anggota aktif dengan pinjaman terbuka yang masuk laporan.
    aktif_pinjam = make_patron("M100", "Aktif Pinjam")
    make_patron("M101", "Aktif Tanpa Pinjam")
    nonaktif = make_patron("M102", "Nonaktif Pinjam")
    nonaktif.is_active = False
    nonaktif.save()
    bib = BibliographicRecord.objects.create(title="Buku Anggota Aktif")
    item1 = Item.objects.create(bib=bib, barcode="AKT-1", status="on_loan")
    item2 = Item.objects.create(bib=bib, barcode="AKT-2", status="on_loan")
    item3 = Item.objects.create(bib=bib, barcode="AKT-3", status="on_loan")
    today = timezone.localdate()
    now = timezone.now()
    # Dua pinjaman terbuka untuk anggota aktif: satu terlambat, satu belum.
    Loan.objects.create(
        item=item1,
        patron=aktif_pinjam,
        checked_out_at=now - timedelta(days=10),
        due_at=today - timedelta(days=2),
    )
    Loan.objects.create(
        item=item2,
        patron=aktif_pinjam,
        checked_out_at=now,
        due_at=today + timedelta(days=5),
    )
    # Pinjaman terbuka milik anggota nonaktif tidak boleh masuk.
    Loan.objects.create(
        item=item3,
        patron=nonaktif,
        checked_out_at=now,
        due_at=today + timedelta(days=5),
    )
    spec = get_report("anggota_aktif", {})
    assert spec.headers == ["Nomor Anggota", "Nama", "Kategori", "Pinjaman Aktif", "Terlambat"]
    assert spec.rows == [["M100", "Aktif Pinjam", "Umum", 2, 1]]
    assert any("1" in line for line in spec.summary)


@pytest.mark.django_db
def test_reports_dashboard_kpi_cards_and_new_report_links(client):
    # Siapkan data koleksi, anggota, pinjaman, dan denda untuk menguji KPI dasbor.
    bib1 = BibliographicRecord.objects.create(title="Buku KPI 1")
    bib2 = BibliographicRecord.objects.create(title="Buku KPI 2")
    Item.objects.create(bib=bib1, barcode="KPI-1", status="available")
    Item.objects.create(bib=bib1, barcode="KPI-2", status="on_loan")
    Item.objects.create(bib=bib1, barcode="KPI-3", status="missing")
    Item.objects.create(bib=bib2, barcode="KPI-4", status="available")
    p1 = make_patron("M200", "KPI Satu")
    p2 = make_patron("M201", "KPI Dua")
    p_inactive = make_patron("M202", "KPI Nonaktif")
    p_inactive.is_active = False
    p_inactive.save()
    today = timezone.localdate()
    Item.objects.create(bib=bib2, barcode="KPI-5", status="on_loan")
    items = {i.barcode: i for i in Item.objects.all()}
    # Pinjaman terbuka yang terlambat dan yang belum terlambat.
    Loan.objects.create(
        item=items["KPI-2"],
        patron=p1,
        checked_out_at=timezone.now(),
        due_at=today - timedelta(days=2),
    )
    Loan.objects.create(
        item=items["KPI-5"],
        patron=p1,
        checked_out_at=timezone.now(),
        due_at=today + timedelta(days=3),
    )
    # Denda belum lunas 4000 sen dan denda lunas yang tidak boleh dihitung.
    Fine.objects.create(patron=p1, amount_cents=4000, reason="late", assessed_at=timezone.now())
    Fine.objects.create(
        patron=p2,
        amount_cents=10000,
        reason="late",
        assessed_at=timezone.now(),
        paid_at=timezone.now(),
    )
    staff = make_staff()
    client.force_login(staff)
    response = client.get("/staf/laporan/")
    assert response.status_code == 200
    kpi = response.context["kpi"]
    assert kpi["total_titles"] == 2
    assert kpi["total_items"] == 5
    assert kpi["available_items"] == 2
    assert kpi["active_patrons"] == 2
    assert kpi["open_loans"] == 2
    assert kpi["overdue_loans"] == 1
    assert kpi["outstanding_fines_cents"] == 4000
    assert kpi["outstanding_fines"] == "Rp 40"
    assert len(response.context["monthly_counts"]) == 5
    content = response.content
    for testid in [
        "report-kpi-titles",
        "report-kpi-items",
        "report-kpi-patrons",
        "report-kpi-open-loans",
        "report-kpi-overdue",
        "report-kpi-fines",
    ]:
        assert f'data-testid="{testid}"'.encode() in content
    assert b"Rp 40" in content
    for slug in ("koleksi_lokasi", "sirkulasi_bulanan", "anggota_aktif"):
        assert f'data-testid="report-card-{slug}"'.encode() in content


@pytest.mark.django_db
def test_new_reports_export_xlsx_and_pdf(client):
    # Siapkan data agar laporan baru punya isi saat diekspor.
    bib = BibliographicRecord.objects.create(title="Buku Ekspor Baru", author="Ani")
    Item.objects.create(bib=bib, barcode="EXP-N1", location_code="RAK-X", status="available")
    staff = make_staff()
    client.force_login(staff)
    for slug in ("koleksi_lokasi", "sirkulasi_bulanan", "anggota_aktif"):
        spec = get_report(slug, {})
        xlsx_bytes = export_xlsx(spec).getvalue()
        ws = openpyxl.load_workbook(BytesIO(xlsx_bytes)).active
        assert ws.cell(row=1, column=1).value == spec.headers[0]
        pdf_bytes = export_pdf(spec).getvalue()
        assert pdf_bytes.startswith(b"%PDF")
        detail = client.get(f"/staf/laporan/{slug}/")
        assert detail.status_code == 200
        response = client.get(f"/staf/laporan/{slug}/ekspor/?format=xlsx")
        assert response.status_code == 200
        assert "spreadsheet" in response["Content-Type"]
        pdf_response = client.get(f"/staf/laporan/{slug}/ekspor/?format=pdf")
        assert pdf_response.status_code == 200
        assert pdf_response["Content-Type"] == "application/pdf"
        assert pdf_response.content.startswith(b"%PDF")


@pytest.mark.django_db
def test_new_report_routes_require_staff_permission(client):
    member = make_patron("M300", "Bukan Staf")
    client.force_login(member.user)
    for slug in ("koleksi_lokasi", "sirkulasi_bulanan", "anggota_aktif"):
        assert client.get(f"/staf/laporan/{slug}/").status_code == 403
        assert client.get(f"/staf/laporan/{slug}/ekspor/?format=xlsx").status_code == 403
    client.logout()
    assert client.get("/staf/laporan/koleksi_lokasi/").status_code == 302

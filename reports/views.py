# Import datetime/time untuk menghitung awal bulan lokal.
from datetime import datetime, time, timedelta

# Import Sum untuk agregasi total denda belum lunas.
from django.db.models import Sum

# Import respons HTTP yang dibutuhkan view laporan.
from django.http import Http404, HttpResponse, HttpResponseBadRequest

# Import render untuk menampilkan template.
from django.shortcuts import render

# Import timezone untuk batas lokal hari/bulan.
from django.utils import timezone
from django.utils.translation import gettext as _

# Import model katalog untuk KPI koleksi.
from catalog.models import BibliographicRecord, Item

# Import model sirkulasi untuk KPI pinjaman dan denda.
from circulation.models import Fine, Loan

# Import decorator permission staff.
from core.decorators import staff_permission_required

# Import model anggota untuk KPI anggota aktif.
from patrons.models import Patron

# Import fungsi ekspor XLSX/PDF.
from .exports import export_pdf, export_xlsx

# Import model jadwal laporan untuk daftar read-only di dasbor.
from .models import ReportSchedule

# Import daftar judul laporan, router laporan, dan formatter rupiah.
from .services import REPORT_TITLES, _rupiah, get_report


# Kembalikan awal bulan berikutnya dari sebuah tanggal (selalu tanggal 1).
def _next_month_start(value):
    return (value.replace(day=28) + timedelta(days=4)).replace(day=1)


# Hitung KPI ringkasan dasbor laporan: koleksi, anggota, pinjaman, denda, dan 5 bulan terakhir.
def _dashboard_metrics():
    # Tanggal lokal hari ini.
    today = timezone.localdate()
    # Total denda belum lunas (sen) dari agregasi Fine.
    outstanding_cents = (
        Fine.objects.filter(paid_at__isnull=True).aggregate(total=Sum("amount_cents"))["total"]
        or 0
    )
    # Susun KPI utama untuk kartu dasbor.
    kpi = {
        "total_titles": BibliographicRecord.objects.count(),
        "total_items": Item.objects.count(),
        "available_items": Item.objects.filter(status=Item.Status.AVAILABLE).count(),
        "active_patrons": Patron.objects.filter(is_active=True).count(),
        "open_loans": Loan.objects.filter(returned_at__isnull=True).count(),
        "overdue_loans": Loan.objects.filter(
            returned_at__isnull=True, due_at__lt=today
        ).count(),
        "outstanding_fines_cents": outstanding_cents,
        "outstanding_fines": _rupiah(outstanding_cents),
    }
    # Hitung jumlah pinjaman per bulan untuk 5 bulan terakhir (termasuk bulan berjalan).
    tz = timezone.get_current_timezone()
    month_starts = []
    cursor = today.replace(day=1)
    for _i in range(5):
        month_starts.append(cursor)
        cursor = (cursor - timedelta(days=1)).replace(day=1)
    month_starts.reverse()
    monthly_counts = []
    for start in month_starts:
        # Batas awal bulan (aware) dan awal bulan berikutnya.
        start_dt = timezone.make_aware(datetime.combine(start, time.min), tz)
        end_dt = timezone.make_aware(datetime.combine(_next_month_start(start), time.min), tz)
        # Hitung pinjaman yang checked_out pada bulan tersebut.
        count = Loan.objects.filter(
            checked_out_at__gte=start_dt, checked_out_at__lt=end_dt
        ).count()
        monthly_counts.append({"month": start.strftime("%Y-%m"), "count": count})
    return kpi, monthly_counts


# Dashboard daftar laporan yang tersedia untuk staff.
@staff_permission_required("patrons.view_patron")
def report_dashboard(request):
    # Susun list pasangan slug/title untuk template.
    reports = [{"slug": slug, "title": title} for slug, title in REPORT_TITLES.items()]
    # Hitung KPI dan tren bulanan untuk kartu analitik.
    kpi, monthly_counts = _dashboard_metrics()
    # Daftar jadwal laporan (read-only) untuk ditampilkan di dasbor.
    schedules = list(ReportSchedule.objects.all())
    # Render template dashboard laporan.
    return render(
        request,
        "staff/reports_dashboard.html",
        {
            "reports": reports,
            "kpi": kpi,
            "monthly_counts": monthly_counts,
            "schedules": schedules,
        },
    )


# Halaman detail laporan (HTML) berdasarkan slug + parameter query tanggal.
@staff_permission_required("patrons.view_patron")
def report_detail(request, slug: str):
    try:
        # Bangun ReportSpec dari slug & query string.
        spec = get_report(slug, request.GET)
    # Slug tidak dikenal -> 404.
    except KeyError as exc:
        raise Http404 from exc
    # Tanggal tidak valid -> 400 dengan pesan error.
    except ValueError as exc:
        return HttpResponseBadRequest(str(exc))
    # Render detail laporan.
    return render(request, "staff/report_detail.html", {"report": spec})


# Endpoint unduh laporan dalam format xlsx atau pdf (?format=).
@staff_permission_required("patrons.view_patron")
def report_export(request, slug: str):
    # Format default xlsx; baca dari query "format".
    fmt = request.GET.get("format", "xlsx")
    # Hanya xlsx/pdf yang diterima.
    if fmt not in ("xlsx", "pdf"):
        return HttpResponseBadRequest(_("Format ekspor harus xlsx atau pdf."))
    try:
        # Bangun ReportSpec dari slug & query string.
        spec = get_report(slug, request.GET)
    # Slug tidak dikenal -> 404.
    except KeyError as exc:
        raise Http404 from exc
    # Tanggal tidak valid -> 400.
    except ValueError as exc:
        return HttpResponseBadRequest(str(exc))
    # Bangun konten sesuai format yang diminta.
    if fmt == "xlsx":
        # Ekspor XLSX: ambil bytes dari buffer.
        content = export_xlsx(spec).getvalue()
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        # Ekspor PDF: ambil bytes dari buffer.
        content = export_pdf(spec).getvalue()
        content_type = "application/pdf"
    # Buat HttpResponse dengan bytes dan content-type.
    response = HttpResponse(content, content_type=content_type)
    # Set header unduhan attachment dengan nama file laporan-<slug>.<fmt>.
    response["Content-Disposition"] = f'attachment; filename="laporan-{slug}.{fmt}"'
    return response

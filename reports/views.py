# Import respons HTTP yang dibutuhkan view laporan.
from django.http import Http404, HttpResponse, HttpResponseBadRequest

# Import render untuk menampilkan template.
from django.shortcuts import render

# Import decorator permission staff.
from core.decorators import staff_permission_required

# Import fungsi ekspor XLSX/PDF.
from .exports import export_pdf, export_xlsx

# Import daftar judul laporan dan router laporan.
from .services import REPORT_TITLES, get_report


# Dashboard daftar laporan yang tersedia untuk staff.
@staff_permission_required("patrons.view_patron")
def report_dashboard(request):
    # Susun list pasangan slug/title untuk template.
    reports = [{"slug": slug, "title": title} for slug, title in REPORT_TITLES.items()]
    # Render template dashboard laporan.
    return render(request, "staff/reports_dashboard.html", {"reports": reports})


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
        return HttpResponseBadRequest("Format ekspor harus xlsx atau pdf.")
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

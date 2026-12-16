from django.http import Http404, HttpResponse, HttpResponseBadRequest
from django.shortcuts import render

from core.decorators import staff_permission_required

from .exports import export_pdf, export_xlsx
from .services import REPORT_TITLES, get_report


@staff_permission_required("patrons.view_patron")
def report_dashboard(request):
    reports = [{"slug": slug, "title": title} for slug, title in REPORT_TITLES.items()]
    return render(request, "staff/reports_dashboard.html", {"reports": reports})


@staff_permission_required("patrons.view_patron")
def report_detail(request, slug: str):
    try:
        spec = get_report(slug, request.GET)
    except KeyError as exc:
        raise Http404 from exc
    except ValueError as exc:
        return HttpResponseBadRequest(str(exc))
    return render(request, "staff/report_detail.html", {"report": spec})


@staff_permission_required("patrons.view_patron")
def report_export(request, slug: str):
    fmt = request.GET.get("format", "xlsx")
    if fmt not in ("xlsx", "pdf"):
        return HttpResponseBadRequest("Format ekspor harus xlsx atau pdf.")
    try:
        spec = get_report(slug, request.GET)
    except KeyError as exc:
        raise Http404 from exc
    except ValueError as exc:
        return HttpResponseBadRequest(str(exc))
    if fmt == "xlsx":
        content = export_xlsx(spec).getvalue()
        content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content = export_pdf(spec).getvalue()
        content_type = "application/pdf"
    response = HttpResponse(content, content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="laporan-{slug}.{fmt}"'
    return response

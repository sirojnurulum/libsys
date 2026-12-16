from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, render

from .models import BibliographicRecord, Item
from .search import search_records


def opac_search(request):
    query = request.GET.get("q", "").strip()
    language = request.GET.get("language", "").strip()
    available = request.GET.get("available", "").strip()

    records = BibliographicRecord.objects.annotate(
        available_count=Count("items", filter=Q(items__status=Item.Status.AVAILABLE))
    )
    if query:
        records = records.filter(pk__in=search_records(query).values("pk"))
    if language:
        records = records.filter(language=language)
    if available == "1":
        records = records.filter(available_count__gt=0)
    records = records.order_by("title", "id")

    paginator = Paginator(records, 20)
    page = paginator.get_page(request.GET.get("page", 1))
    languages = (
        BibliographicRecord.objects.exclude(language="")
        .values_list("language", flat=True)
        .distinct()
        .order_by("language")
    )
    context = {
        "page_obj": page,
        "records": page.object_list,
        "languages": languages,
        "query": query,
        "selected_language": language,
        "available": available,
    }
    return render(request, "opac/search.html", context)


def opac_detail(request, pk: int):
    record = get_object_or_404(BibliographicRecord, pk=pk)
    items = record.items.all().order_by("location_code", "barcode")
    can_reserve = bool(request.user.is_authenticated and getattr(request.user, "patron", None))
    return render(
        request,
        "opac/detail.html",
        {"record": record, "items": items, "can_reserve": can_reserve},
    )


from zipfile import BadZipFile

from django.contrib import messages
from django.http import HttpResponse
from django.views.decorators.http import require_http_methods
from openpyxl.utils.exceptions import InvalidFileException

from core.decorators import staff_permission_required

from .excel import export_catalog_workbook, import_catalog_workbook


@staff_permission_required("catalog.view_bibliographicrecord")
def staff_catalog_index(request):
    records = BibliographicRecord.objects.prefetch_related("items").order_by("title", "id")
    return render(request, "staff/catalog_index.html", {"records": records})


@staff_permission_required("catalog.view_bibliographicrecord")
def catalog_export(request):
    data = export_catalog_workbook().getvalue()
    response = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="katalog-libsys.xlsx"'
    return response


@staff_permission_required("catalog.add_bibliographicrecord")
@require_http_methods(["GET", "POST"])
def catalog_import(request):
    context = {
        "heading": "Impor Katalog Excel",
        "form_action": request.path,
        "result": None,
        "error": None,
        "back_url": "/staf/katalog/",
        "show_items": True,
        "created_label": "Judul baru",
    }
    if request.method == "POST":
        upload = request.FILES.get("file")
        if upload is None:
            context["error"] = "Pilih berkas Excel terlebih dahulu."
        else:
            try:
                result = import_catalog_workbook(upload)
            except (InvalidFileException, BadZipFile, KeyError, ValueError) as exc:
                context["error"] = f"Gagal membaca berkas Excel: {exc}"
            else:
                context["result"] = {
                    "created": result.created_bib,
                    "items": result.created_items,
                    "skipped": result.skipped,
                    "errors": result.errors,
                }
                messages.success(request, "Impor katalog selesai.")
    return render(request, "staff/import_excel.html", context)


from core.qr import svg_for


@staff_permission_required("catalog.view_item")
def staff_item_label(request, pk: int):
    item = get_object_or_404(Item.objects.select_related("bib"), pk=pk)
    return render(request, "staff/item_label.html", {"item": item})


@staff_permission_required("catalog.view_item")
def staff_item_qr(request, pk: int):
    item = get_object_or_404(Item, pk=pk)
    return HttpResponse(svg_for(item.barcode), content_type="image/svg+xml")

from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, render

from .models import BibliographicRecord, Item
from .search import search_records


# Halaman pencarian OPAC (katalog publik).
def opac_search(request):
    # Ambil parameter filter dari query string dan rapikan.
    query = request.GET.get("q", "").strip()
    language = request.GET.get("language", "").strip()
    available = request.GET.get("available", "").strip()

    # Anotasi jumlah item berstatus AVAILABLE per bibliografi.
    records = BibliographicRecord.objects.annotate(
        available_count=Count("items", filter=Q(items__status=Item.Status.AVAILABLE))
    )
    # Filter kata kunci memakai full-text search (subquery pk dari search_records).
    if query:
        records = records.filter(pk__in=search_records(query).values("pk"))
    # Filter bahasa bila dipilih.
    if language:
        records = records.filter(language=language)
    # Filter hanya yang punya minimal satu item tersedia bila available=1.
    if available == "1":
        records = records.filter(available_count__gt=0)
    # Urutkan hasil berdasarkan judul lalu id.
    records = records.order_by("title", "id")

    # Paginasi 20 record per halaman; get_page aman untuk nomor halaman invalid.
    paginator = Paginator(records, 20)
    page = paginator.get_page(request.GET.get("page", 1))
    # Daftar bahasa unik yang tersedia untuk dropdown filter.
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


# Halaman detail bibliografi di OPAC.
def opac_detail(request, pk: int):
    # Ambil record atau 404.
    record = get_object_or_404(BibliographicRecord, pk=pk)
    # Daftar eksemplar record, diurutkan per lokasi lalu barcode.
    items = record.items.all().order_by("location_code", "barcode")
    # Boleh reservasi hanya jika user login dan punya objek patron (anggota).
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


# Halaman daftar katalog untuk staf.
@staff_permission_required("catalog.view_bibliographicrecord")
def staff_catalog_index(request):
    # Prefetch item agar template tidak memicu query per record.
    records = BibliographicRecord.objects.prefetch_related("items").order_by("title", "id")
    return render(request, "staff/catalog_index.html", {"records": records})


# Endpoint unduh katalog sebagai file Excel (.xlsx).
@staff_permission_required("catalog.view_bibliographicrecord")
def catalog_export(request):
    # Generate workbook di memori lalu ambil bytes-nya.
    data = export_catalog_workbook().getvalue()
    # Kembalikan response dengan MIME type xlsx dan header unduhan.
    response = HttpResponse(
        data,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = 'attachment; filename="katalog-libsys.xlsx"'
    return response


# Halaman & proses impor katalog dari file Excel.
@staff_permission_required("catalog.add_bibliographicrecord")
@require_http_methods(["GET", "POST"])
def catalog_import(request):
    # Konteks awal untuk template import_excel.html.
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
        # Ambil file upload dari field "file".
        upload = request.FILES.get("file")
        if upload is None:
            context["error"] = "Pilih berkas Excel terlebih dahulu."
        else:
            try:
                # Jalankan impor; exception terkait file/format ditangkap sebagai error form.
                result = import_catalog_workbook(upload)
            except (InvalidFileException, BadZipFile, KeyError, ValueError) as exc:
                context["error"] = f"Gagal membaca berkas Excel: {exc}"
            else:
                # Sukses: kirim ringkasan hasil impor ke template + pesan flash.
                context["result"] = {
                    "created": result.created_bib,
                    "items": result.created_items,
                    "skipped": result.skipped,
                    "errors": result.errors,
                }
                messages.success(request, "Impor katalog selesai.")
    return render(request, "staff/import_excel.html", context)


from core.qr import svg_for


# Halaman label item (untuk dicetak, biasanya berisi barcode/QR).
@staff_permission_required("catalog.view_item")
def staff_item_label(request, pk: int):
    # Ambil item beserta bibliografi terkait.
    item = get_object_or_404(Item.objects.select_related("bib"), pk=pk)
    return render(request, "staff/item_label.html", {"item": item})


# Endpoint gambar QR (SVG) dari barcode item.
@staff_permission_required("catalog.view_item")
def staff_item_qr(request, pk: int):
    # Ambil item atau 404, lalu hasilkan SVG QR dari barcode-nya.
    item = get_object_or_404(Item, pk=pk)
    return HttpResponse(svg_for(item.barcode), content_type="image/svg+xml")

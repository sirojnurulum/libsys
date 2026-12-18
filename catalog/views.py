import re
from typing import Any

from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _

from .isbn import IsbnLookupError, lookup_isbn, normalize_isbn
from .models import BibliographicRecord, Item
from .search import search_records

# Batas jumlah opsi facet agar dropdown tetap ringkas untuk katalog besar.
FACET_OPTION_LIMIT = 100


# Kumpulkan opsi subjek unik: pecah nilai majemuk koma/titik koma lalu dedup dan urutkan.
def _subject_options() -> list[str]:
    values = set()
    for raw in BibliographicRecord.objects.exclude(subjects="").values_list("subjects", flat=True):
        for part in re.split(r"[,;]", raw):
            cleaned = part.strip()
            if cleaned:
                values.add(cleaned)
    return sorted(values)[:FACET_OPTION_LIMIT]


# Halaman pencarian OPAC (katalog publik).
def opac_search(request):
    # Ambil parameter filter dari query string dan rapikan.
    query = request.GET.get("q", "").strip()
    language = request.GET.get("language", "").strip()
    available = request.GET.get("available", "").strip()
    # Parameter facet tambahan: pengarang (exact), subjek (icontains), tahun (exact), jenis item.
    author = request.GET.get("author", "").strip()
    subject = request.GET.get("subject", "").strip()
    year = request.GET.get("year", "").strip()
    item_type = request.GET.get("item_type", "").strip()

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
    # Filter pengarang memakai exact match sesuai opsi dropdown.
    if author:
        records = records.filter(author=author)
    # Filter subjek memakai icontains agar pencarian sebagian kata tetap cocok.
    if subject:
        records = records.filter(subjects__icontains=subject)
    # Filter tahun terbit exact; nilai non-numerik menghasilkan hasil kosong tanpa error.
    if year:
        try:
            year_value = int(year)
        except ValueError:
            records = records.none()
        else:
            records = records.filter(publication_year=year_value)
    # Filter jenis item lewat subquery bib agar record tidak duplikat & hitungan tetap akurat.
    if item_type:
        records = records.filter(
            pk__in=Item.objects.filter(item_type=item_type).values("bib_id")
        ).distinct()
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
    # Daftar opsi facet: pengarang unik, subjek unik, tahun terbit menurun, pilihan jenis item.
    authors = list(
        BibliographicRecord.objects.exclude(author="")
        .values_list("author", flat=True)
        .distinct()
        .order_by("author")[:FACET_OPTION_LIMIT]
    )
    subjects = _subject_options()
    years = list(
        BibliographicRecord.objects.exclude(publication_year__isnull=True)
        .values_list("publication_year", flat=True)
        .distinct()
        .order_by("-publication_year")[:FACET_OPTION_LIMIT]
    )
    # Query string filter aktif tanpa nomor halaman, dipakai ulang oleh tautan paginasi.
    filter_params = request.GET.copy()
    filter_params.pop("page", None)
    context = {
        "page_obj": page,
        "records": page.object_list,
        "languages": languages,
        "query": query,
        "selected_language": language,
        "available": available,
        "authors": authors,
        "subjects": subjects,
        "years": years,
        "item_types": Item.Type.choices,
        "selected_author": author,
        "selected_subject": subject,
        "selected_year": year,
        "selected_item_type": item_type,
        "filter_querystring": filter_params.urlencode(),
    }
    response = render(request, "opac/search.html", context)
    # Halaman OPAC untuk user login memuat data sesi: jangan di-cache publik/SW.
    if request.user.is_authenticated:
        response["Cache-Control"] = "private, no-store"
    return response


# Halaman detail bibliografi di OPAC.
def opac_detail(request, pk: int):
    # Ambil record atau 404.
    record = get_object_or_404(BibliographicRecord, pk=pk)
    # Daftar eksemplar record, diurutkan per lokasi lalu barcode.
    items = record.items.all().order_by("location_code", "barcode")
    # Boleh reservasi hanya jika user login dan punya objek patron (anggota).
    can_reserve = bool(request.user.is_authenticated and getattr(request.user, "patron", None))
    response = render(
        request,
        "opac/detail.html",
        {"record": record, "items": items, "can_reserve": can_reserve},
    )
    # Detail OPAC untuk user login tidak boleh disimpan cache bersama.
    if request.user.is_authenticated:
        response["Cache-Control"] = "private, no-store"
    return response


from zipfile import BadZipFile

from django.contrib import messages
from django.http import HttpResponse
from django.views.decorators.http import require_http_methods, require_POST
from openpyxl.utils.exceptions import InvalidFileException

from core.audit import log_action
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
        "heading": _("Impor Katalog Excel"),
        "form_action": request.path,
        "result": None,
        "error": None,
        "back_url": "/staf/katalog/",
        "show_items": True,
        "created_label": _("Judul baru"),
    }
    if request.method == "POST":
        # Ambil file upload dari field "file".
        upload = request.FILES.get("file")
        if upload is None:
            context["error"] = _("Pilih berkas Excel terlebih dahulu.")
        else:
            try:
                # Jalankan impor; exception terkait file/format ditangkap sebagai error form.
                result = import_catalog_workbook(upload)
            except (InvalidFileException, BadZipFile, KeyError, ValueError) as exc:
                context["error"] = gettext("Gagal membaca berkas Excel: %(error)s") % {"error": exc}
            else:
                # Sukses: kirim ringkasan hasil impor ke template + pesan flash.
                context["result"] = {
                    "created": result.created_bib,
                    "items": result.created_items,
                    "skipped": result.skipped,
                    "errors": result.errors,
                }
                messages.success(request, _("Impor katalog selesai."))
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


import mimetypes
import os

from django.db import transaction
from django.db.models import ProtectedError
from django.http import FileResponse, Http404
from django.shortcuts import redirect

from .forms import BibliographicRecordForm, IsbnImportForm, ItemForm


# View publik sampul bibliografi: sajikan berkas gambar dari storage sesuai MIME ekstensinya.
def opac_cover(request, pk: int):
    # Ambil record atau 404; record tanpa berkas sampul juga dianggap tidak ada.
    record = get_object_or_404(BibliographicRecord, pk=pk)
    if not record.cover_file:
        raise Http404(_("Sampul tidak tersedia."))
    # Buka berkas dari storage; jika berkas fisik hilang kembalikan 404, bukan 500.
    try:
        handle = record.cover_file.open("rb")
    except OSError as exc:
        raise Http404(_("Sampul tidak tersedia.")) from exc
    # Hanya gunakan nama dasar berkas agar header Content-Disposition aman (tanpa path).
    filename = os.path.basename(record.cover_file.name or "")
    content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return FileResponse(handle, content_type=content_type, filename=filename)


# Form tambah catatan bibliografi baru oleh staf.
@staff_permission_required("catalog.add_bibliographicrecord")
def staff_bib_create(request):
    # Inisialisasi form dengan data POST/file jika ada.
    form = BibliographicRecordForm(request.POST or None, request.FILES or None)
    # Proses hanya bila method POST dan validasi form lolos.
    if request.method == "POST" and form.is_valid():
        record = form.save()
        # Catat audit pembuatan judul katalog.
        log_action(actor=request.user, action="bib_create", entity=record)
        messages.success(request, _("Judul katalog berhasil ditambahkan."))
        return redirect("staff_catalog_index")
    return render(request, "staff/catalog_form.html", {"form": form, "is_create": True})


# Form edit catatan bibliografi yang sudah ada.
@staff_permission_required("catalog.change_bibliographicrecord")
def staff_bib_edit(request, pk: int):
    # Ambil record atau 404.
    record = get_object_or_404(BibliographicRecord, pk=pk)
    # Simpan info berkas sampul lama untuk dihapus bila sampul diganti/dihapus.
    old_name = record.cover_file.name if record.cover_file else ""
    old_storage = record.cover_file.storage if record.cover_file else None
    form = BibliographicRecordForm(request.POST or None, request.FILES or None, instance=record)
    if request.method == "POST" and form.is_valid():
        record = form.save()
        # Jika nama berkas sampul berubah, hapus berkas lama dari storage (hindari yatim).
        if old_name and old_storage and record.cover_file.name != old_name:
            try:
                old_storage.delete(old_name)
            except OSError:
                # Abaikan error penghapusan berkas lama (mis. sudah tidak ada); simpan tetap sukses.
                pass
        # Catat audit update beserta daftar field yang berubah.
        log_action(
            actor=request.user,
            action="bib_update",
            entity=record,
            metadata={"changed": form.changed_data},
        )
        messages.success(request, _("Judul katalog berhasil diperbarui."))
        return redirect("staff_catalog_index")
    return render(
        request,
        "staff/catalog_form.html",
        {"form": form, "is_create": False, "record": record},
    )


# Hapus catatan bibliografi (hanya via POST).
@staff_permission_required("catalog.delete_bibliographicrecord")
@require_POST
def staff_bib_delete(request, pk: int):
    record = get_object_or_404(BibliographicRecord, pk=pk)
    # Simpan info berkas sampul sebelum record dihapus.
    cover_name = record.cover_file.name if record.cover_file else ""
    cover_storage = record.cover_file.storage if record.cover_file else None
    try:
        with transaction.atomic():
            # Audit di dalam transaksi: ikut rollback bila delete gagal (ProtectedError).
            log_action(
                actor=request.user,
                action="bib_delete",
                entity=record,
                metadata={"title": record.title},
            )
            record.delete()
    except ProtectedError:
        # Item dengan riwayat pinjaman dilindungi FK PROTECT: tampilkan pesan, bukan 500.
        messages.error(
            request,
            _("Judul katalog tidak dapat dihapus karena memiliki riwayat peminjaman."),
        )
        return redirect("staff_catalog_index")
    # Berkas sampul fisik dihapus setelah transaksi DB commit; kegagalan storage diabaikan.
    if cover_name and cover_storage:
        try:
            cover_storage.delete(cover_name)
        except OSError:
            pass
    messages.success(request, _("Judul katalog berhasil dihapus."))
    return redirect("staff_catalog_index")


# Form tambah eksemplar fisik (Item) untuk judul tertentu.
@staff_permission_required("catalog.add_item")
def staff_item_create(request, pk: int):
    # Ambil bibliografi induk atau 404.
    bib = get_object_or_404(BibliographicRecord, pk=pk)
    form = ItemForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        # Simpan belum ke DB untuk mengisi relasi bib dari URL.
        item = form.save(commit=False)
        item.bib = bib
        item.save()
        # Catat audit pembuatan eksemplar.
        log_action(
            actor=request.user,
            action="item_create",
            entity=item,
            metadata={"barcode": item.barcode},
        )
        messages.success(request, _("Eksemplar berhasil ditambahkan."))
        return redirect("staff_catalog_index")
    return render(
        request,
        "staff/item_form.html",
        {"form": form, "bib": bib, "is_create": True},
    )


# Form edit eksemplar fisik yang sudah ada.
@staff_permission_required("catalog.change_item")
def staff_item_edit(request, pk: int):
    # Ambil item beserta bibliografi induknya atau 404.
    item = get_object_or_404(Item.objects.select_related("bib"), pk=pk)
    form = ItemForm(request.POST or None, instance=item)
    if request.method == "POST" and form.is_valid():
        item = form.save()
        # Catat audit update beserta daftar field yang berubah.
        log_action(
            actor=request.user,
            action="item_update",
            entity=item,
            metadata={"changed": form.changed_data},
        )
        messages.success(request, _("Eksemplar berhasil diperbarui."))
        return redirect("staff_catalog_index")
    return render(
        request,
        "staff/item_form.html",
        {"form": form, "bib": item.bib, "item": item, "is_create": False},
    )


# Hapus eksemplar fisik (hanya via POST).
@staff_permission_required("catalog.delete_item")
@require_POST
def staff_item_delete(request, pk: int):
    item = get_object_or_404(Item, pk=pk)
    try:
        with transaction.atomic():
            # Audit di dalam transaksi: ikut rollback bila delete gagal (ProtectedError).
            log_action(
                actor=request.user,
                action="item_delete",
                entity=item,
                metadata={"barcode": item.barcode},
            )
            item.delete()
    except ProtectedError:
        # Eksemplar dengan riwayat pinjaman dilindungi FK PROTECT: pesan Indonesia, bukan 500.
        messages.error(
            request,
            _("Eksemplar tidak dapat dihapus karena memiliki riwayat peminjaman."),
        )
        return redirect("staff_catalog_index")
    messages.success(request, _("Eksemplar berhasil dihapus."))
    return redirect("staff_catalog_index")


# Peta pesan error Bahasa Indonesia untuk kode IsbnLookupError.
ISBN_ERROR_MESSAGES = {
    "invalid_isbn": _("ISBN tidak valid. Gunakan format ISBN-10 atau ISBN-13 yang benar."),
    "not_found": _("Data buku dengan ISBN tersebut tidak ditemukan."),
    "lookup_failed": _("Gagal menghubungi layanan pencarian ISBN. Coba lagi nanti."),
}


# Ambil pesan error ISBN sesuai kode; kode tak dikenal memakai pesan umum.
def _isbn_error_message(code: str) -> str:
    return str(ISBN_ERROR_MESSAGES.get(code, _("Gagal mengambil data ISBN.")))


# Halaman & proses impor judul katalog otomatis berdasarkan ISBN.
@staff_permission_required("catalog.add_bibliographicrecord")
@require_http_methods(["GET", "POST"])
def staff_isbn_import(request):
    # Form ISBN awal; terisi ulang dengan data POST bila ada.
    form = IsbnImportForm(request.POST or None)
    context = {
        "form": form,
        "error": None,
        "result": None,
    }
    if request.method == "POST":
        if not form.is_valid():
            # Bedakan field kosong vs format di luar batas form.
            if form.has_error("isbn", "required"):
                context["error"] = _("ISBN wajib diisi.")
            else:
                context["error"] = ISBN_ERROR_MESSAGES["invalid_isbn"]
            return render(request, "staff/isbn_import.html", context)
        try:
            # Normalisasi & validasi ISBN sebelum akses layanan luar.
            normalized = normalize_isbn(form.cleaned_data["isbn"])
        except IsbnLookupError as exc:
            context["error"] = _isbn_error_message(exc.code)
            return render(request, "staff/isbn_import.html", context)
        # Cek duplikat lebih dulu agar tidak memanggil layanan luar untuk ISBN yang sudah ada.
        if BibliographicRecord.objects.filter(isbn=normalized).exists():
            context["error"] = _("ISBN sudah ada di katalog.")
            return render(request, "staff/isbn_import.html", context)
        try:
            # Ambil metadata dari layanan ISBN (Open Library / fallback Google Books).
            data = lookup_isbn(normalized)
        except IsbnLookupError as exc:
            context["error"] = _isbn_error_message(exc.code)
            return render(request, "staff/isbn_import.html", context)
        # Parse tahun terbit hanya bila berupa angka valid; selain itu simpan null.
        publication_year = None
        raw_year = data.get("publication_year")
        if raw_year not in (None, ""):
            try:
                candidate = int(raw_year)
            except (TypeError, ValueError):
                candidate = None
            if candidate is not None and 1 <= candidate <= 9999:
                publication_year = candidate
        with transaction.atomic():
            record = BibliographicRecord.objects.create(
                title=(data.get("title") or "")[:255],
                author=(data.get("author") or "")[:255],
                publisher=(data.get("publisher") or "")[:255],
                publication_year=publication_year,
                language=(data.get("language") or "")[:32],
                isbn=normalized[:32],
                subjects=data.get("subjects") or "",
                summary=data.get("summary") or "",
            )
            # Catat audit impor ISBN; metadata menyimpan ISBN ternormalisasi.
            log_action(
                actor=request.user,
                action="catalog.isbn_import",
                entity=record,
                metadata={"isbn": normalized},
            )
        messages.success(request, _("Judul katalog berhasil diimpor dari ISBN."))
        return redirect("staff_catalog_index")
    return render(request, "staff/isbn_import.html", context)


from django.core.exceptions import PermissionDenied

from .forms import AuthorityForm
from .marc import MarcError, encode_marc, from_bib, parse_marc, to_bib_fields
from .models import Authority


# Halaman & proses impor katalog dari berkas MARC21 (.mrc).
@staff_permission_required("catalog.add_bibliographicrecord")
@require_http_methods(["GET", "POST"])
def staff_marc_import(request):
    # Konteks awal template: menampilkan form impor MARC.
    context: dict[str, Any] = {"error": None, "result": None}
    if request.method == "POST":
        # Ambil berkas unggahan field "file".
        upload = request.FILES.get("file")
        if upload is None:
            context["error"] = _("Pilih berkas MARC (.mrc) terlebih dahulu.")
        else:
            try:
                # Parse seluruh record; format rusak/terpotong menjadi MarcError.
                records = parse_marc(upload.read())
            except MarcError:
                context["error"] = _("Berkas MARC tidak valid atau rusak.")
            else:
                created = 0
                skipped = 0
                errors: list[str] = []
                with transaction.atomic():
                    for index, record in enumerate(records, start=1):
                        fields = to_bib_fields(record)
                        title = fields["title"].strip()
                        # Record tanpa judul dilewati dan dicatat sebagai error.
                        if not title:
                            skipped += 1
                            errors.append(
                                gettext("Record #%(index)s: judul kosong, dilewati.")
                                % {"index": index}
                            )
                            continue
                        isbn = fields["isbn"].strip()
                        # Duplikat ISBN yang sudah ada di katalog dilewati.
                        if isbn and BibliographicRecord.objects.filter(isbn=isbn).exists():
                            skipped += 1
                            continue
                        year = fields["publication_year"]
                        if year is not None and not (1 <= year <= 9999):
                            year = None
                        bib = BibliographicRecord.objects.create(
                            title=title[:255],
                            author=fields["author"][:255],
                            publisher=fields["publisher"][:255],
                            publication_year=year,
                            language=fields["language"][:32],
                            isbn=isbn[:32],
                            subjects=fields["subjects"],
                            ddc=fields["ddc"][:32],
                            summary=fields["summary"],
                        )
                        # Catat audit impor MARC untuk setiap judul yang dibuat.
                        log_action(
                            actor=request.user,
                            action="catalog.marc_import",
                            entity=bib,
                            metadata={"isbn": isbn},
                        )
                        created += 1
                context["result"] = {"created": created, "skipped": skipped, "errors": errors}
                messages.success(
                    request,
                    gettext(
                        "Impor MARC selesai: %(created)s judul baru, %(skipped)s dilewati."
                    )
                    % {"created": created, "skipped": skipped},
                )
    return render(request, "staff/marc_import.html", context)


# Endpoint unduh seluruh katalog dalam format MARC21 (.mrc).
@staff_permission_required("catalog.view_bibliographicrecord")
@require_http_methods(["GET"])
def staff_marc_export(request):
    # Encode setiap bibliografi menjadi record MARC lalu gabung menjadi satu berkas.
    chunks = [
        encode_marc(from_bib(bib)) for bib in BibliographicRecord.objects.order_by("pk")
    ]
    response = HttpResponse(b"".join(chunks), content_type="application/marc")
    # Header unduhan dengan nama berkas .mrc.
    response["Content-Disposition"] = 'attachment; filename="katalog-libsys.mrc"'
    return response


# Simpan authority baru lalu catat audit; dipakai form daftar & halaman tambah.
def _create_authority(request, form) -> Authority:
    authority = form.save()
    log_action(
        actor=request.user,
        action="authority.create",
        entity=authority,
        metadata={"heading": authority.heading},
    )
    messages.success(request, _("Authority berhasil ditambahkan."))
    return authority


# Halaman daftar authority + form tambah inline (POST membuat authority baru).
@staff_permission_required("catalog.view_authority")
@require_http_methods(["GET", "POST"])
def staff_authority_list(request):
    if request.method == "POST":
        # Pembuatan authority butuh permission add_authority.
        if not request.user.has_perm("catalog.add_authority"):
            raise PermissionDenied
        form = AuthorityForm(request.POST)
        if form.is_valid():
            _create_authority(request, form)
            return redirect("staff_authority_list")
    else:
        form = AuthorityForm()
    authorities = Authority.objects.all()
    return render(
        request,
        "staff/authority_list.html",
        {"authorities": authorities, "form": form},
    )


# Halaman form tambah authority terpisah.
@staff_permission_required("catalog.add_authority")
@require_http_methods(["GET", "POST"])
def staff_authority_create(request):
    form = AuthorityForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        _create_authority(request, form)
        return redirect("staff_authority_list")
    return render(
        request,
        "staff/authority_form.html",
        {"form": form, "authority": None, "is_create": True},
    )


# Form edit authority yang sudah ada.
@staff_permission_required("catalog.change_authority")
@require_http_methods(["GET", "POST"])
def staff_authority_edit(request, pk: int):
    authority = get_object_or_404(Authority, pk=pk)
    form = AuthorityForm(request.POST or None, instance=authority)
    if request.method == "POST" and form.is_valid():
        authority = form.save()
        log_action(
            actor=request.user,
            action="authority.update",
            entity=authority,
            metadata={"changed": form.changed_data},
        )
        messages.success(request, _("Authority berhasil diperbarui."))
        return redirect("staff_authority_list")
    return render(
        request,
        "staff/authority_form.html",
        {"form": form, "authority": authority, "is_create": False},
    )


# Hapus authority (hanya via POST).
@staff_permission_required("catalog.delete_authority")
@require_POST
def staff_authority_delete(request, pk: int):
    authority = get_object_or_404(Authority, pk=pk)
    log_action(
        actor=request.user,
        action="authority.delete",
        entity=authority,
        metadata={"heading": authority.heading},
    )
    authority.delete()
    messages.success(request, _("Authority berhasil dihapus."))
    return redirect("staff_authority_list")

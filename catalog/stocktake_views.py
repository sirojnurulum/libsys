from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from core.decorators import staff_permission_required

from .models import Item, StocktakeSession
from .stocktake import (
    StocktakeError,
    complete_stocktake,
    create_stocktake_session,
    scan_item,
    stocktake_summary,
)

# Pemetaan kode error StocktakeError -> pesan Bahasa Indonesia untuk ditampilkan.
ERROR_MESSAGES = {
    "invalid_name": _("Nama stock opname wajib diisi."),
    "barcode_required": _("Barcode wajib dipindai."),
    "session_not_found": _("Sesi stock opname tidak ditemukan."),
    "session_closed": _("Sesi stock opname sudah selesai."),
    "already_scanned": _("Barcode ini sudah dipindai pada sesi ini."),
    "name_too_long": _("Nama stock opname terlalu panjang (maksimal 150 karakter)."),
    "location_too_long": _("Kode lokasi terlalu panjang (maksimal 64 karakter)."),
    "location_not_found": _("Kode lokasi tidak ditemukan pada koleksi."),
    "barcode_too_long": _("Barcode terlalu panjang (maksimal 64 karakter)."),
}


def _error_message(code: str) -> str:
    # Ambil pesan berdasarkan kode; fallback pesan generik bila kode tak terdaftar.
    return str(ERROR_MESSAGES.get(code, gettext("Terjadi kesalahan: %(code)s") % {"code": code}))


# Daftar sesi stock opname (khusus staf dengan permission stocktake).
@staff_permission_required("catalog.can_stocktake")
def staff_stocktake_list(request):
    # Ambil semua sesi beserta user pembuat/penyelesai (select_related hindari N+1).
    sessions = StocktakeSession.objects.select_related("created_by", "completed_by").order_by(
        "-created_at", "-id"
    )
    return render(request, "staff/stocktake_list.html", {"sessions": sessions})


# Form & proses pembuatan sesi stock opname baru.
@staff_permission_required("catalog.can_stocktake")
def staff_stocktake_create(request):
    # Tangani submit form POST.
    if request.method == "POST":
        name = request.POST.get("name", "")
        location_code = request.POST.get("location_code", "")
        try:
            # Buat sesi dan isi expected entries lewat service stocktake.
            session = create_stocktake_session(
                name=name, location_code=location_code, actor=request.user
            )
        except StocktakeError as exc:
            # Kode error dari service diterjemahkan ke pesan user.
            messages.error(request, _error_message(exc.code))
        else:
            # Sukses: beri notifikasi dan arahkan ke detail sesi.
            messages.success(request, _("Sesi stock opname berhasil dibuat."))
            return redirect("staff_stocktake_detail", pk=session.pk)
    else:
        # GET: reset nilai awal form.
        name = ""
        location_code = ""
    # Daftar kode lokasi unik yang tersedia di koleksi (untuk pilihan form).
    available_locations = (
        Item.objects.exclude(location_code="")
        .values_list("location_code", flat=True)
        .distinct()
        .order_by("location_code")
    )
    return render(
        request,
        "staff/stocktake_form.html",
        {
            "name": name,
            "location_code": location_code,
            "available_locations": available_locations,
        },
    )


# Halaman detail sesi stock opname: ringkasan + daftar entry + item di luar scope.
@staff_permission_required("catalog.can_stocktake")
def staff_stocktake_detail(request, pk: int):
    # Ambil sesi atau 404; sertakan data pembuat/penyelesai.
    session = get_object_or_404(
        StocktakeSession.objects.select_related("created_by", "completed_by"), pk=pk
    )
    entries = session.entries.all()
    # Daftar entry expected (maksimal 50 untuk tampilan).
    expected_entries = list(
        entries.filter(is_expected=True)
        .select_related("item__bib", "scanned_by")
        .order_by("id")[:50]
    )
    # Daftar entry expected yang belum terpindai / hilang (maksimal 100).
    missing_entries = list(
        entries.filter(is_expected=True, scanned_at__isnull=True)
        .select_related("item__bib")
        .order_by("id")[:100]
    )
    # Daftar temuan barcode tak terduga (maksimal 100).
    unexpected_entries = list(
        entries.filter(is_expected=False)
        .select_related("item__bib", "scanned_by")
        .order_by("id")[:100]
    )
    if session.location_code:
        # Item id yang sudah tercakup entry sesi ini (dipakai untuk mengecualikan).
        in_scope_ids = entries.filter(item_id__isnull=False).values_list("item_id", flat=True)
        # Item di lokasi sesi yang tidak masuk daftar entry (mis. ditambahkan setelah sesi dibuat).
        out_of_scope_items = list(
            Item.objects.filter(location_code=session.location_code)
            .exclude(pk__in=in_scope_ids)
            .select_related("bib")
            .order_by("barcode")[:100]
        )
    else:
        # Tanpa filter lokasi, tidak ada item di luar scope.
        out_of_scope_items = Item.objects.none()
    return render(
        request,
        "staff/stocktake_detail.html",
        {
            "session": session,
            "summary": stocktake_summary(session),
            "expected_entries": expected_entries,
            "missing_entries": missing_entries,
            "unexpected_entries": unexpected_entries,
            "out_of_scope_items": out_of_scope_items,
        },
    )


# Endpoint POST untuk mencatat hasil scan barcode ke sesi.
@staff_permission_required("catalog.can_stocktake")
@require_POST
def staff_stocktake_scan(request, pk: int):
    # Pastikan sesi ada (404 bila tidak).
    session = get_object_or_404(StocktakeSession, pk=pk)
    try:
        # Catat scan lewat service (validasi status sesi, duplikat, dsb).
        scan_item(
            session_id=session.pk,
            barcode=request.POST.get("barcode", ""),
            actor=request.user,
        )
    except StocktakeError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, _("Barcode dicatat."))
    # Kembali ke halaman detail sesi.
    return redirect("staff_stocktake_detail", pk=session.pk)


# Endpoint POST untuk menyelesaikan sesi stock opname.
@staff_permission_required("catalog.can_stocktake")
@require_POST
def staff_stocktake_complete(request, pk: int):
    # Pastikan sesi ada (404 bila tidak).
    session = get_object_or_404(StocktakeSession, pk=pk)
    try:
        # Tandai sesi selesai lewat service.
        complete_stocktake(session_id=session.pk, actor=request.user)
    except StocktakeError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, _("Sesi stock opname diselesaikan."))
    return redirect("staff_stocktake_detail", pk=session.pk)

# View modul course reserve: kelola mata kuliah & eksemplar cadangan (staf) dan halaman publik.
from django.contrib import messages
from django.db.models import Prefetch
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from catalog.models import Item
from core.decorators import staff_permission_required

from .forms import CourseForm, ReserveItemForm
from .models import Course, CourseReserve
from .services import (
    ReserveError,
    add_reserve_item,
    create_course,
    remove_reserve_item,
    update_course,
)

# Pemetaan kode error domain (ReserveError.code) -> pesan Bahasa Indonesia untuk pengguna.
ERROR_MESSAGES = {
    "course_not_found": _("Mata kuliah tidak ditemukan."),
    "code_required": _("Kode mata kuliah wajib diisi."),
    "name_required": _("Nama mata kuliah wajib diisi."),
    "duplicate_code": _("Kode mata kuliah sudah dipakai."),
    "reserve_item_not_found": _("Eksemplar tidak ditemukan."),
    "already_reserved": _("Eksemplar sudah terdaftar pada mata kuliah ini."),
    "invalid_loan_days": _("Lama pinjam harus antara 1 dan 30 hari."),
    "reserve_not_found": _("Entri cadangan tidak ditemukan."),
}


def _error_message(code: str) -> str:
    # Ambil pesan dari peta; kode tak dikenal -> pesan generik + kode.
    return str(ERROR_MESSAGES.get(code, gettext("Terjadi kesalahan: %(code)s") % {"code": code}))


def _course_payload(form: CourseForm) -> dict:
    # Ambil data course yang sudah bersih dari form untuk diteruskan ke service.
    data = form.cleaned_data
    return {
        "code": data.get("code", ""),
        "name": data.get("name", ""),
        "instructor": data.get("instructor", ""),
        "department": data.get("department", ""),
        "semester": data.get("semester", ""),
        "is_active": data.get("is_active", False),
    }


# Daftar seluruh mata kuliah beserta jumlah eksemplar cadangannya.
@staff_permission_required("reserves.view_course")
def staff_course_list(request):
    courses = Course.objects.prefetch_related("reserves").order_by("name", "id")
    return render(request, "staff/reserves_course_list.html", {"courses": courses})


# Form tambah mata kuliah baru.
@staff_permission_required("reserves.add_course")
def staff_course_create(request):
    form = CourseForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            course = create_course(**_course_payload(form), actor=request.user)
        except ReserveError as exc:
            if exc.code == "duplicate_code":
                form.add_error("code", _error_message(exc.code))
            else:
                messages.error(request, _error_message(exc.code))
        else:
            messages.success(request, _("Mata kuliah berhasil ditambahkan."))
            return redirect("staff_course_detail", pk=course.pk)
    return render(
        request,
        "staff/reserves_course_form.html",
        {"form": form, "heading": _("Tambah Mata Kuliah"), "course": None},
    )


# Halaman detail mata kuliah: informasi course + daftar & form eksemplar cadangan.
@staff_permission_required("reserves.view_course")
def staff_course_detail(request, pk: int):
    course = get_object_or_404(Course, pk=pk)
    reserves = (
        course.reserves.select_related("item", "item__bib", "added_by")
        .order_by("id")
    )
    return render(
        request,
        "staff/reserves_course_detail.html",
        {"course": course, "reserves": reserves, "form": ReserveItemForm()},
    )


# Form ubah data mata kuliah.
@staff_permission_required("reserves.change_course")
def staff_course_edit(request, pk: int):
    course = get_object_or_404(Course, pk=pk)
    form = CourseForm(request.POST or None, instance=course)
    if request.method == "POST" and form.is_valid():
        try:
            update_course(course.pk, **_course_payload(form), actor=request.user)
        except ReserveError as exc:
            if exc.code == "duplicate_code":
                form.add_error("code", _error_message(exc.code))
            else:
                messages.error(request, _error_message(exc.code))
        else:
            messages.success(request, _("Mata kuliah berhasil diperbarui."))
            return redirect("staff_course_detail", pk=course.pk)
    return render(
        request,
        "staff/reserves_course_form.html",
        {"form": form, "heading": _("Ubah Mata Kuliah"), "course": course},
    )


# Aksi POST menambahkan eksemplar fisik ke daftar cadangan mata kuliah.
@staff_permission_required("reserves.change_course")
@require_POST
def staff_course_reserve_add(request, course_pk: int):
    course = get_object_or_404(Course, pk=course_pk)
    form = ReserveItemForm(request.POST)
    if not form.is_valid():
        # Tampilkan seluruh pesan error form sebagai pesan flash Bahasa Indonesia.
        for field_errors in form.errors.values():
            for error in field_errors:
                messages.error(request, str(error))
        return redirect("staff_course_detail", pk=course.pk)
    item = Item.objects.filter(barcode=form.cleaned_data["item_barcode"]).first()
    try:
        add_reserve_item(
            course.pk,
            item.pk if item is not None else None,
            form.cleaned_data["loan_days"],
            actor=request.user,
        )
    except ReserveError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(
            request, _("Eksemplar berhasil ditambahkan ke daftar cadangan mata kuliah.")
        )
    return redirect("staff_course_detail", pk=course.pk)


# Aksi POST menghapus satu entri cadangan eksemplar dari mata kuliah.
@staff_permission_required("reserves.change_course")
@require_POST
def staff_course_reserve_remove(request, pk: int):
    reserve = get_object_or_404(CourseReserve, pk=pk)
    course_pk = reserve.course_id
    remove_reserve_item(reserve.pk, actor=request.user)
    messages.success(request, _("Eksemplar berhasil dihapus dari daftar cadangan."))
    return redirect("staff_course_detail", pk=course_pk)


# Halaman publik daftar course reserve: hanya mata kuliah & eksemplar cadangan aktif.
def public_course_reserves(request):
    # Ambil hanya mata kuliah aktif yang punya minimal satu eksemplar cadangan aktif.
    courses = (
        Course.objects.filter(is_active=True, reserves__is_active=True)
        .distinct()
        .prefetch_related(
            Prefetch(
                "reserves",
                queryset=CourseReserve.objects.filter(is_active=True).select_related(
                    "item", "item__bib"
                ),
                to_attr="active_reserve_list",
            )
        )
        .order_by("name", "id")
    )
    return render(request, "opac/reserve_list.html", {"entries": courses})

# View modul ERM: kelola sumber daya elektronik staf, data penggunaan, dan daftar publik.
from django.contrib import messages
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.translation import gettext
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_POST

from core.decorators import staff_permission_required

from .forms import ErmResourceForm, UsageRecordForm
from .models import ErmResource
from .services import (
    ErmError,
    create_resource,
    delete_resource,
    record_usage,
    update_resource,
    usage_summary,
)

# Pemetaan kode error domain (ErmError.code) -> pesan Bahasa Indonesia untuk pengguna.
ERROR_MESSAGES = {
    "resource_not_found": _("Sumber daya ERM tidak ditemukan."),
    "title_required": _("Judul sumber daya wajib diisi."),
    "invalid_resource_type": _("Jenis sumber daya tidak valid."),
    "invalid_coverage_year": _("Tahun cakupan harus berupa angka."),
    "invalid_coverage_range": _("Tahun akhir cakupan tidak boleh sebelum tahun mulai."),
    "invalid_license_date": _("Tanggal lisensi tidak valid."),
    "invalid_license_range": _("Tanggal akhir lisensi tidak boleh sebelum tanggal mulai."),
    "invalid_license_status": _("Status lisensi tidak valid."),
    "invalid_cost": _("Biaya tahunan tidak boleh negatif."),
    "invalid_year": _("Tahun minimal 2000."),
    "invalid_month": _("Bulan harus antara 1 dan 12."),
    "invalid_metric": _("Metrik tidak valid."),
    "invalid_value": _("Nilai tidak boleh negatif."),
}

# URL halaman daftar sumber daya ERM staf (dipakai untuk redirect & tautan kembali).
LIST_URL = "/staf/erm/"


def _error_message(code: str) -> str:
    # Ambil pesan dari peta; kode tak dikenal -> pesan generik + kode.
    return str(ERROR_MESSAGES.get(code, gettext("Terjadi kesalahan: %(code)s") % {"code": code}))


# Daftar sumber daya ERM staf dengan filter jenis, status aktif, status lisensi, dan pencarian.
@staff_permission_required("erm.view_ermresource")
def staff_erm_list(request):
    resources = ErmResource.objects.all().order_by("title", "id")
    # Filter jenis sumber daya.
    resource_type = (request.GET.get("resource_type") or "").strip()
    if resource_type:
        resources = resources.filter(resource_type=resource_type)
    # Filter status aktif: "1"/"true" = aktif, "0"/"false" = nonaktif.
    is_active = (request.GET.get("is_active") or "").strip()
    if is_active in ("1", "true", "True"):
        resources = resources.filter(is_active=True)
    elif is_active in ("0", "false", "False"):
        resources = resources.filter(is_active=False)
    # Filter status lisensi tersimpan.
    license_status = (request.GET.get("license_status") or "").strip()
    if license_status:
        resources = resources.filter(license_status=license_status)
    # Pencarian teks pada judul, penyedia, atau identifier.
    q = (request.GET.get("q") or "").strip()
    if q:
        resources = resources.filter(
            Q(title__icontains=q) | Q(provider__icontains=q) | Q(identifier__icontains=q)
        )
    return render(
        request,
        "staff/erm_resource_list.html",
        {
            "resources": resources,
            "resource_types": ErmResource.ResourceType.choices,
            "license_statuses": ErmResource.LicenseStatus.choices,
            "selected_resource_type": resource_type,
            "selected_is_active": is_active,
            "selected_license_status": license_status,
            "query": q,
        },
    )


# Form tambah sumber daya ERM baru.
@staff_permission_required("erm.add_ermresource")
def staff_erm_create(request):
    form = ErmResourceForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            create_resource(
                actor=request.user,
                title=data["title"],
                provider=data.get("provider") or "",
                resource_type=data["resource_type"],
                identifier=data.get("identifier") or "",
                access_url=data.get("access_url") or "",
                coverage_start_year=data.get("coverage_start_year"),
                coverage_end_year=data.get("coverage_end_year"),
                license_name=data.get("license_name") or "",
                license_start_date=data.get("license_start_date"),
                license_end_date=data.get("license_end_date"),
                license_status=data["license_status"],
                annual_cost_cents=data.get("annual_cost_cents") or 0,
                notes=data.get("notes") or "",
                is_active=data.get("is_active", False),
            )
        except ErmError as exc:
            form.add_error(None, _error_message(exc.code))
        else:
            messages.success(request, _("Sumber daya ERM berhasil ditambahkan."))
            return redirect("staff_erm_list")
    return render(
        request,
        "staff/erm_resource_form.html",
        {
            "form": form,
            "heading": _("Tambah Sumber Daya ERM"),
            "back_url": LIST_URL,
        },
    )


# Form ubah sumber daya ERM yang sudah ada.
@staff_permission_required("erm.change_ermresource")
def staff_erm_edit(request, pk: int):
    resource = get_object_or_404(ErmResource, pk=pk)
    form = ErmResourceForm(request.POST or None, instance=resource)
    if request.method == "POST" and form.is_valid():
        data = form.cleaned_data
        try:
            update_resource(
                resource.pk,
                actor=request.user,
                title=data["title"],
                provider=data.get("provider") or "",
                resource_type=data["resource_type"],
                identifier=data.get("identifier") or "",
                access_url=data.get("access_url") or "",
                coverage_start_year=data.get("coverage_start_year"),
                coverage_end_year=data.get("coverage_end_year"),
                license_name=data.get("license_name") or "",
                license_start_date=data.get("license_start_date"),
                license_end_date=data.get("license_end_date"),
                license_status=data["license_status"],
                annual_cost_cents=data.get("annual_cost_cents") or 0,
                notes=data.get("notes") or "",
                is_active=data.get("is_active", False),
            )
        except ErmError as exc:
            form.add_error(None, _error_message(exc.code))
        else:
            messages.success(request, _("Sumber daya ERM berhasil diperbarui."))
            return redirect("staff_erm_list")
    return render(
        request,
        "staff/erm_resource_form.html",
        {
            "form": form,
            "heading": _("Ubah Sumber Daya ERM"),
            "resource": resource,
            "back_url": f"/staf/erm/{resource.pk}/",
        },
    )


# Detail sumber daya ERM: info lisensi, tabel data penggunaan, ringkasan total, form tambah.
@staff_permission_required("erm.view_ermresource")
def staff_erm_detail(request, pk: int):
    resource = get_object_or_404(ErmResource, pk=pk)
    usage_records = resource.usage_records.order_by("-year", "-month", "metric", "id")
    return render(
        request,
        "staff/erm_resource_detail.html",
        {
            "resource": resource,
            "usage_records": usage_records,
            "usage_summary": usage_summary(resource),
            "usage_form": UsageRecordForm(),
            "can_add_usage": request.user.has_perm("erm.add_eusagerecord"),
        },
    )


# Hapus sumber daya ERM (POST saja) beserta data penggunaannya.
@staff_permission_required("erm.delete_ermresource")
@require_POST
def staff_erm_delete(request, pk: int):
    resource = get_object_or_404(ErmResource, pk=pk)
    try:
        delete_resource(resource.pk, actor=request.user)
    except ErmError as exc:
        messages.error(request, _error_message(exc.code))
    else:
        messages.success(request, _("Sumber daya ERM berhasil dihapus."))
    return redirect("staff_erm_list")


# Tambah data penggunaan bulanan untuk sebuah sumber daya (POST saja).
@staff_permission_required("erm.add_eusagerecord")
@require_POST
def staff_erm_usage_add(request, pk: int):
    resource = get_object_or_404(ErmResource, pk=pk)
    form = UsageRecordForm(request.POST)
    if form.is_valid():
        data = form.cleaned_data
        try:
            record_usage(
                resource.pk,
                data["year"],
                data["month"],
                data["metric"],
                data["value"],
                request.user,
            )
        except ErmError as exc:
            messages.error(request, _error_message(exc.code))
        else:
            messages.success(request, _("Data penggunaan berhasil disimpan."))
    else:
        # Tampilkan error validasi form pertama dalam Bahasa Indonesia.
        first_error = next(iter(form.errors.values()))[0]
        messages.error(request, str(first_error))
    return redirect("staff_erm_detail", pk=resource.pk)


# Halaman publik daftar sumber daya elektronik aktif (hanya is_active=True).
def public_erm_resources(request):
    resources = ErmResource.objects.filter(is_active=True).order_by("title", "id")
    # Filter jenis sumber daya (opsional).
    resource_type = (request.GET.get("resource_type") or "").strip()
    if resource_type:
        resources = resources.filter(resource_type=resource_type)
    # Pencarian teks pada judul, penyedia, atau identifier (opsional).
    q = (request.GET.get("q") or "").strip()
    if q:
        resources = resources.filter(
            Q(title__icontains=q) | Q(provider__icontains=q) | Q(identifier__icontains=q)
        )
    return render(
        request,
        "opac/erm_list.html",
        {
            "resources": resources,
            "resource_types": ErmResource.ResourceType.choices,
            "selected_resource_type": resource_type,
            "query": q,
        },
    )

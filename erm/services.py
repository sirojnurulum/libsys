# Layanan domain modul ERM: validasi & CRUD sumber daya, data penggunaan (upsert), dan audit.
from datetime import date, datetime

from django.db import transaction
from django.db.models import Sum
from django.utils.dateparse import parse_date

from core.audit import log_action

from .models import ErmResource, EUsageRecord


class ErmError(Exception):
    # Error domain ERM; membawa kode (code) yang dipetakan ke pesan Indonesia di view.
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


# Penanda nilai "tidak diubah" untuk update_resource parsial.
_UNSET = object()


def _clean_text(value) -> str:
    # Rapikan spasi teks opsional.
    return (value or "").strip()


def _parse_date(value, error_code: str):
    # Normalisasi nilai tanggal (date/datetime/string ISO) menjadi date atau None.
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    parsed = parse_date(str(value))
    if parsed is None:
        raise ErmError(error_code)
    return parsed


def _parse_year(value, error_code: str):
    # Normalisasi tahun cakupan menjadi int atau None.
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ErmError(error_code) from None


def _parse_int(value, error_code: str) -> int:
    # Konversi nilai menjadi integer; gagal -> error domain.
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ErmError(error_code) from None


def _validate_resource(
    *,
    title,
    provider,
    resource_type,
    identifier,
    access_url,
    coverage_start_year,
    coverage_end_year,
    license_name,
    license_start_date,
    license_end_date,
    license_status,
    annual_cost_cents,
    notes,
) -> dict:
    # Validasi seluruh field resource; kembalikan nilai yang sudah bersih.
    clean_title = _clean_text(title)
    if not clean_title:
        raise ErmError("title_required")
    if resource_type not in ErmResource.ResourceType.values:
        raise ErmError("invalid_resource_type")
    if license_status not in ErmResource.LicenseStatus.values:
        raise ErmError("invalid_license_status")

    start_year = _parse_year(coverage_start_year, "invalid_coverage_year")
    end_year = _parse_year(coverage_end_year, "invalid_coverage_year")
    if start_year is not None and end_year is not None and end_year < start_year:
        raise ErmError("invalid_coverage_range")

    start_license = _parse_date(license_start_date, "invalid_license_date")
    end_license = _parse_date(license_end_date, "invalid_license_date")
    if start_license is not None and end_license is not None and end_license < start_license:
        raise ErmError("invalid_license_range")

    cost = _parse_int(annual_cost_cents, "invalid_cost")
    if cost < 0:
        raise ErmError("invalid_cost")

    return {
        "title": clean_title,
        "provider": _clean_text(provider),
        "resource_type": resource_type,
        "identifier": _clean_text(identifier),
        "access_url": _clean_text(access_url),
        "coverage_start_year": start_year,
        "coverage_end_year": end_year,
        "license_name": _clean_text(license_name),
        "license_start_date": start_license,
        "license_end_date": end_license,
        "license_status": license_status,
        "annual_cost_cents": cost,
        "notes": notes or "",
    }


def create_resource(
    *,
    actor,
    title: str,
    resource_type: str,
    provider: str = "",
    identifier: str = "",
    access_url: str = "",
    coverage_start_year=None,
    coverage_end_year=None,
    license_name: str = "",
    license_start_date=None,
    license_end_date=None,
    license_status: str = "active",
    annual_cost_cents=0,
    notes: str = "",
    is_active: bool = True,
) -> ErmResource:
    # Buat sumber daya ERM baru setelah validasi, lalu catat audit erm.resource_create.
    values = _validate_resource(
        title=title,
        provider=provider,
        resource_type=resource_type,
        identifier=identifier,
        access_url=access_url,
        coverage_start_year=coverage_start_year,
        coverage_end_year=coverage_end_year,
        license_name=license_name,
        license_start_date=license_start_date,
        license_end_date=license_end_date,
        license_status=license_status,
        annual_cost_cents=annual_cost_cents,
        notes=notes,
    )
    with transaction.atomic():
        resource = ErmResource.objects.create(**values, is_active=bool(is_active))
        log_action(
            actor=actor,
            action="erm.resource_create",
            entity=resource,
            metadata={
                "title": resource.title,
                "resource_type": resource.resource_type,
                "license_status": resource.license_status,
            },
        )
    return resource


def update_resource(
    resource_id,
    *,
    actor,
    title=_UNSET,
    resource_type=_UNSET,
    provider=_UNSET,
    identifier=_UNSET,
    access_url=_UNSET,
    coverage_start_year=_UNSET,
    coverage_end_year=_UNSET,
    license_name=_UNSET,
    license_start_date=_UNSET,
    license_end_date=_UNSET,
    license_status=_UNSET,
    annual_cost_cents=_UNSET,
    notes=_UNSET,
    is_active=_UNSET,
) -> ErmResource:
    # Ubah sumber daya ERM; argumen yang tidak dikirim mempertahankan nilai lama.
    with transaction.atomic():
        resource = ErmResource.objects.select_for_update().filter(pk=resource_id).first()
        if resource is None:
            raise ErmError("resource_not_found")
        values = _validate_resource(
            title=resource.title if title is _UNSET else title,
            provider=resource.provider if provider is _UNSET else provider,
            resource_type=(resource.resource_type if resource_type is _UNSET else resource_type),
            identifier=resource.identifier if identifier is _UNSET else identifier,
            access_url=resource.access_url if access_url is _UNSET else access_url,
            coverage_start_year=(
                resource.coverage_start_year
                if coverage_start_year is _UNSET
                else coverage_start_year
            ),
            coverage_end_year=(
                resource.coverage_end_year if coverage_end_year is _UNSET else coverage_end_year
            ),
            license_name=(resource.license_name if license_name is _UNSET else license_name),
            license_start_date=(
                resource.license_start_date if license_start_date is _UNSET else license_start_date
            ),
            license_end_date=(
                resource.license_end_date if license_end_date is _UNSET else license_end_date
            ),
            license_status=(
                resource.license_status if license_status is _UNSET else license_status
            ),
            annual_cost_cents=(
                resource.annual_cost_cents if annual_cost_cents is _UNSET else annual_cost_cents
            ),
            notes=resource.notes if notes is _UNSET else notes,
        )
        for field, value in values.items():
            setattr(resource, field, value)
        if is_active is not _UNSET:
            resource.is_active = bool(is_active)
        resource.save()
        log_action(
            actor=actor,
            action="erm.resource_update",
            entity=resource,
            metadata={
                "title": resource.title,
                "resource_type": resource.resource_type,
                "license_status": resource.license_status,
            },
        )
    return resource


def delete_resource(resource_id, *, actor) -> None:
    # Hapus sumber daya ERM beserta data penggunaannya; catat audit erm.resource_delete.
    with transaction.atomic():
        resource = ErmResource.objects.select_for_update().filter(pk=resource_id).first()
        if resource is None:
            raise ErmError("resource_not_found")
        metadata = {
            "title": resource.title,
            "resource_type": resource.resource_type,
            "license_status": resource.license_status,
        }
        # Audit ditulis sebelum delete agar entity_id masih tersedia (masih dalam transaksi).
        log_action(
            actor=actor,
            action="erm.resource_delete",
            entity=resource,
            metadata=metadata,
        )
        resource.delete()


def record_usage(resource_id, year, month, metric, value, actor=None) -> EUsageRecord:
    # Simpan data penggunaan bulanan; kombinasi yang sama melakukan upsert nilai.
    with transaction.atomic():
        resource = ErmResource.objects.select_for_update().filter(pk=resource_id).first()
        if resource is None:
            raise ErmError("resource_not_found")
        clean_year = _parse_int(year, "invalid_year")
        if clean_year < 2000:
            raise ErmError("invalid_year")
        clean_month = _parse_int(month, "invalid_month")
        if clean_month < 1 or clean_month > 12:
            raise ErmError("invalid_month")
        if metric not in EUsageRecord.Metric.values:
            raise ErmError("invalid_metric")
        clean_value = _parse_int(value, "invalid_value")
        if clean_value < 0:
            raise ErmError("invalid_value")
        record, created = EUsageRecord.objects.update_or_create(
            resource=resource,
            year=clean_year,
            month=clean_month,
            metric=metric,
            defaults={"value": clean_value},
        )
        log_action(
            actor=actor,
            action="erm.usage_record",
            entity=record,
            metadata={
                "resource_id": resource.pk,
                "year": clean_year,
                "month": clean_month,
                "metric": metric,
                "value": clean_value,
                "created": created,
            },
        )
    return record


def usage_summary(resource) -> dict:
    # Ringkasan total nilai penggunaan per metrik + total keseluruhan.
    resource_id = resource.pk if isinstance(resource, ErmResource) else resource
    totals = {metric: 0 for metric in EUsageRecord.Metric.values}
    rows = (
        EUsageRecord.objects.filter(resource_id=resource_id)
        .values("metric")
        .annotate(total=Sum("value"))
    )
    for row in rows:
        if row["metric"] in totals:
            totals[row["metric"]] = row["total"] or 0
    totals["total"] = sum(totals.values())
    return totals

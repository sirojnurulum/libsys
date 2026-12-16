# Test modul ERM / eHoldings / eUsage: model, service, view staf, halaman publik, peran.
from datetime import date, timedelta

import pytest
from django.contrib import admin
from django.contrib.auth.models import Group, Permission, User
from django.db import IntegrityError, transaction
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.utils import timezone

from core.models import AuditLog
from core.roles import ensure_roles
from erm.models import ErmResource, EUsageRecord
from erm.services import (
    ErmError,
    create_resource,
    delete_resource,
    record_usage,
    update_resource,
    usage_summary,
)

# Daftar codename permission default model ERM (resource + usage record).
DEFAULT_ERM_CODENAMES = (
    "view_ermresource",
    "add_ermresource",
    "change_ermresource",
    "delete_ermresource",
    "view_eusagerecord",
    "add_eusagerecord",
    "change_eusagerecord",
    "delete_eusagerecord",
)

LIST_URL = "/staf/erm/"
CREATE_URL = "/staf/erm/tambah/"
PUBLIC_URL = "/erm/"


def grant_erm_perms(user, *codenames):
    # Beri permission app erm tertentu lalu kembalikan instance user segar (cache bersih).
    perms = Permission.objects.filter(content_type__app_label="erm", codename__in=codenames)
    user.user_permissions.add(*perms)
    return User.objects.get(pk=user.pk)


def erm_staff(username="staf_erm", *codenames):
    # Buat staf dengan permission erm; tanpa argumen beri semua permission alur utama.
    user = User.objects.create_user(username, password="x", is_staff=True)
    return grant_erm_perms(user, *(codenames or DEFAULT_ERM_CODENAMES))


def make_resource(title="IEEE Xplore", **kwargs):
    # Helper membuat sumber daya ERM langsung lewat ORM untuk kebutuhan test.
    defaults = {
        "provider": "IEEE",
        "resource_type": ErmResource.ResourceType.DATABASE,
        "license_status": ErmResource.LicenseStatus.ACTIVE,
    }
    defaults.update(kwargs)
    return ErmResource.objects.create(title=title, **defaults)


# ---------- Model ----------


@pytest.mark.django_db
def test_resource_model_fields_ordering_and_license_state():
    today = date(2026, 6, 1)

    # Default field: status aktif, biaya 0, resource aktif, timestamp terisi.
    resource = ErmResource.objects.create(
        title="ProQuest Central", resource_type=ErmResource.ResourceType.DATABASE
    )
    assert resource.provider == ""
    assert resource.identifier == ""
    assert resource.access_url == ""
    assert resource.license_status == "active"
    assert resource.annual_cost_cents == 0
    assert resource.notes == ""
    assert resource.is_active is True
    assert resource.coverage_start_year is None
    assert resource.coverage_end_year is None
    assert resource.license_start_date is None
    assert resource.license_end_date is None
    assert resource.created_at is not None
    assert resource.updated_at is not None
    assert str(resource) == "ProQuest Central"

    # Urutan default: judul lalu id.
    ErmResource.objects.create(title="Aplikasi Jurnal", resource_type="e_journal")
    assert [r.title for r in ErmResource.objects.all()] == [
        "Aplikasi Jurnal",
        "ProQuest Central",
    ]

    # Tanpa tanggal akhir lisensi -> status tersimpan.
    assert resource.license_state(today) == "active"

    # Status tersimpan expiring tetap dipakai bila tanggal akhir masih jauh.
    resource.license_status = "expiring"
    assert resource.license_state(today) == "expiring"

    # Tanggal akhir dalam 30 hari -> expiring.
    resource.license_status = "active"
    resource.license_end_date = today + timedelta(days=30)
    assert resource.license_state(today) == "expiring"

    # Tanggal akhir 31 hari lagi -> active (di luar jendela 30 hari).
    resource.license_end_date = today + timedelta(days=31)
    assert resource.license_state(today) == "active"

    # Hari ini masih berlaku namun masuk jendela expiring.
    resource.license_end_date = today
    assert resource.license_state(today) == "expiring"

    # Tanggal akhir sudah lewat -> expired.
    resource.license_end_date = today - timedelta(days=1)
    assert resource.license_state(today) == "expired"

    # Lisensi dibatalkan selalu berstatus cancelled meski tanggal sudah lewat.
    resource.license_status = "cancelled"
    assert resource.license_state(today) == "cancelled"

    # Tanpa argumen today memakai tanggal lokal hari ini.
    resource.license_status = "active"
    resource.license_end_date = timezone.localdate() - timedelta(days=2)
    assert resource.license_state() == "expired"


@pytest.mark.django_db
def test_constraints_rejected_by_database():
    # Tahun akhir cakupan tidak boleh sebelum tahun mulai.
    with pytest.raises(IntegrityError), transaction.atomic():
        ErmResource.objects.create(
            title="Cakupan salah",
            resource_type="database",
            coverage_start_year=2025,
            coverage_end_year=2024,
        )

    # Tanggal akhir lisensi tidak boleh sebelum tanggal mulai.
    with pytest.raises(IntegrityError), transaction.atomic():
        ErmResource.objects.create(
            title="Lisensi salah",
            resource_type="database",
            license_start_date=date(2026, 5, 1),
            license_end_date=date(2026, 4, 1),
        )

    resource = make_resource("Sumber Daya Uji")

    # Bulan penggunaan di luar 1..12 ditolak database.
    for month in (0, 13):
        with pytest.raises(IntegrityError), transaction.atomic():
            EUsageRecord.objects.create(
                resource=resource, year=2026, month=month, metric="searches", value=1
            )

    # Tahun penggunaan minimal 2000.
    with pytest.raises(IntegrityError), transaction.atomic():
        EUsageRecord.objects.create(
            resource=resource, year=1999, month=1, metric="searches", value=1
        )

    # Nilai penggunaan tidak boleh negatif.
    with pytest.raises(IntegrityError), transaction.atomic():
        EUsageRecord.objects.create(
            resource=resource, year=2026, month=1, metric="searches", value=-1
        )

    # Kombinasi resource+tahun+bulan+metrik unik.
    EUsageRecord.objects.create(resource=resource, year=2026, month=1, metric="searches", value=10)
    with pytest.raises(IntegrityError), transaction.atomic():
        EUsageRecord.objects.create(
            resource=resource, year=2026, month=1, metric="searches", value=20
        )


# ---------- Service ----------


@pytest.mark.django_db
def test_resource_service_crud_validation_and_audit():
    actor = User.objects.create_user("pustakawan_erm", password="x", is_staff=True)

    resource = create_resource(
        actor=actor,
        title="  IEEE Xplore  ",
        provider="IEEE",
        resource_type="database",
        identifier="ISSN 1234-5678",
        access_url="https://ieeexplore.ieee.org/",
        coverage_start_year=2020,
        coverage_end_year=2026,
        license_name="Langganan Kampus",
        license_start_date=date(2026, 1, 1),
        license_end_date=date(2026, 12, 31),
        license_status="active",
        annual_cost_cents=1200000,
        notes="Akses kampus",
        is_active=True,
    )
    assert resource.title == "IEEE Xplore"
    assert resource.provider == "IEEE"
    assert resource.resource_type == "database"
    assert resource.annual_cost_cents == 1200000
    assert resource.license_status == "active"

    entry = AuditLog.objects.get(action="erm.resource_create")
    assert entry.actor == actor
    assert entry.entity_type == "erm.ermresource"
    assert entry.entity_id == str(resource.pk)
    assert entry.metadata["title"] == "IEEE Xplore"
    assert entry.metadata["resource_type"] == "database"

    # Validasi service: judul kosong, tipe tidak valid.
    with pytest.raises(ErmError) as exc:
        create_resource(actor=actor, title="   ", resource_type="database")
    assert exc.value.code == "title_required"
    with pytest.raises(ErmError) as exc:
        create_resource(actor=actor, title="X", resource_type="bukan_tipe")
    assert exc.value.code == "invalid_resource_type"

    # Validasi service: urutan tahun cakupan & tanggal lisensi.
    with pytest.raises(ErmError) as exc:
        create_resource(
            actor=actor,
            title="X",
            resource_type="database",
            coverage_start_year=2025,
            coverage_end_year=2020,
        )
    assert exc.value.code == "invalid_coverage_range"
    with pytest.raises(ErmError) as exc:
        create_resource(
            actor=actor,
            title="X",
            resource_type="database",
            license_start_date=date(2026, 5, 1),
            license_end_date=date(2026, 4, 1),
        )
    assert exc.value.code == "invalid_license_range"

    # Validasi service: biaya negatif & status lisensi tidak dikenal.
    with pytest.raises(ErmError) as exc:
        create_resource(actor=actor, title="X", resource_type="database", annual_cost_cents=-1)
    assert exc.value.code == "invalid_cost"
    with pytest.raises(ErmError) as exc:
        create_resource(actor=actor, title="X", resource_type="database", license_status="bogus")
    assert exc.value.code == "invalid_license_status"

    # Update resource: mengubah sebagian field dan tercatat audit.
    updated = update_resource(
        resource.pk,
        actor=actor,
        title="IEEE Xplore Digital Library",
        provider="IEEE",
        resource_type="database",
        identifier="ISSN 1234-5678",
        access_url="https://ieeexplore.ieee.org/",
        coverage_start_year=2021,
        coverage_end_year=2027,
        license_name="Langganan Kampus 2027",
        license_start_date=date(2026, 1, 1),
        license_end_date=date(2027, 12, 31),
        license_status="expiring",
        annual_cost_cents=1500000,
        notes="Diperpanjang",
        is_active=True,
    )
    assert updated.title == "IEEE Xplore Digital Library"
    assert updated.license_status == "expiring"
    assert updated.annual_cost_cents == 1500000
    entry = AuditLog.objects.get(action="erm.resource_update")
    assert entry.actor == actor
    assert entry.entity_id == str(resource.pk)
    assert entry.metadata["title"] == "IEEE Xplore Digital Library"

    # Update dengan argumen sebagian (field lain dipertahankan).
    partial = update_resource(resource.pk, actor=actor, provider="IEEE Indonesia")
    assert partial.provider == "IEEE Indonesia"
    assert partial.title == "IEEE Xplore Digital Library"

    # Update resource yang tidak ada -> error domain.
    with pytest.raises(ErmError) as exc:
        update_resource(999999, actor=actor, title="Tidak Ada")
    assert exc.value.code == "resource_not_found"

    # Hapus resource: usage record ikut terhapus, audit tercatat.
    EUsageRecord.objects.create(resource=resource, year=2026, month=1, metric="searches", value=5)
    delete_resource(resource.pk, actor=actor)
    assert not ErmResource.objects.filter(pk=resource.pk).exists()
    assert EUsageRecord.objects.count() == 0
    entry = AuditLog.objects.get(action="erm.resource_delete")
    assert entry.actor == actor
    assert entry.entity_id == str(resource.pk)
    assert entry.metadata["title"] == "IEEE Xplore Digital Library"

    with pytest.raises(ErmError) as exc:
        delete_resource(resource.pk, actor=actor)
    assert exc.value.code == "resource_not_found"


@pytest.mark.django_db
def test_usage_service_upsert_validation_and_summary():
    actor = User.objects.create_user("pustakawan_usage", password="x", is_staff=True)
    resource = create_resource(actor=actor, title="ProQuest Central", resource_type="database")

    record = record_usage(resource.pk, 2026, 1, "searches", 100, actor)
    assert record.resource_id == resource.pk
    assert record.year == 2026
    assert record.month == 1
    assert record.metric == "searches"
    assert record.value == 100
    entry = AuditLog.objects.get(action="erm.usage_record")
    assert entry.actor == actor
    assert entry.entity_type == "erm.eusagerecord"
    assert entry.entity_id == str(record.pk)
    assert entry.metadata["resource_id"] == resource.pk
    assert entry.metadata["value"] == 100

    # Duplikat kunci yang sama -> upsert memperbarui nilai, bukan membuat baris baru.
    record2 = record_usage(resource.pk, 2026, 1, "searches", 150, actor)
    assert record2.pk == record.pk
    assert EUsageRecord.objects.filter(resource=resource).count() == 1
    record2.refresh_from_db()
    assert record2.value == 150
    assert AuditLog.objects.filter(action="erm.usage_record").count() == 2

    # Tambah metrik & bulan lain.
    record_usage(resource.pk, 2026, 1, "full_text_downloads", 20, actor)
    record_usage(resource.pk, 2026, 2, "record_views", 5, actor)

    # Ringkasan total per metrik + total keseluruhan.
    summary = usage_summary(resource)
    assert summary == {
        "searches": 150,
        "full_text_downloads": 20,
        "record_views": 5,
        "total": 175,
    }
    assert usage_summary(resource.pk) == summary

    # Validasi rentang & nilai.
    with pytest.raises(ErmError) as exc:
        record_usage(resource.pk, 1999, 1, "searches", 1, actor)
    assert exc.value.code == "invalid_year"
    with pytest.raises(ErmError) as exc:
        record_usage(resource.pk, 2026, 13, "searches", 1, actor)
    assert exc.value.code == "invalid_month"
    with pytest.raises(ErmError) as exc:
        record_usage(resource.pk, 2026, 0, "searches", 1, actor)
    assert exc.value.code == "invalid_month"
    with pytest.raises(ErmError) as exc:
        record_usage(resource.pk, 2026, 1, "bukan_metrik", 1, actor)
    assert exc.value.code == "invalid_metric"
    with pytest.raises(ErmError) as exc:
        record_usage(resource.pk, 2026, 1, "searches", -1, actor)
    assert exc.value.code == "invalid_value"
    with pytest.raises(ErmError) as exc:
        record_usage(resource.pk, 2026, 1, "searches", "abc", actor)
    assert exc.value.code == "invalid_value"
    with pytest.raises(ErmError) as exc:
        record_usage(999999, 2026, 1, "searches", 1, actor)
    assert exc.value.code == "resource_not_found"


# ---------- View Staf ----------


@pytest.mark.django_db
def test_resource_crud_views_and_audit(client):
    staff = erm_staff()
    client.force_login(staff)

    # Halaman daftar menampilkan tautan tambah dan form filter.
    resp = client.get(LIST_URL)
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="erm-resource-add-link"' in html
    assert 'data-testid="erm-filter-search-input"' in html
    assert 'data-testid="erm-filter-resource-type-select"' in html
    assert 'data-testid="erm-filter-active-select"' in html
    assert 'data-testid="erm-filter-license-status-select"' in html

    # Form tambah punya label Indonesia & data-testid sesuai kontrak.
    resp = client.get(CREATE_URL)
    assert resp.status_code == 200
    html = resp.content.decode()
    for testid in (
        "erm-title-input",
        "erm-resource-type-select",
        "erm-license-status-select",
        "erm-access-url-input",
        "erm-resource-save-button",
    ):
        assert f'data-testid="{testid}"' in html
    assert "Judul" in html
    assert "Jenis sumber daya" in html

    # Validasi judul kosong -> 200 + pesan Indonesia, tidak membuat data.
    resp = client.post(
        CREATE_URL,
        {
            "title": "   ",
            "provider": "IEEE",
            "resource_type": "database",
            "license_status": "active",
            "annual_cost_cents": "0",
            "is_active": "on",
        },
    )
    assert resp.status_code == 200
    assert "Judul sumber daya wajib diisi." in resp.content.decode()
    assert ErmResource.objects.count() == 0

    # Validasi urutan tanggal lisensi di form -> pesan Indonesia.
    resp = client.post(
        CREATE_URL,
        {
            "title": "Lisensi Terbalik",
            "resource_type": "database",
            "license_status": "active",
            "license_start_date": "2026-06-01",
            "license_end_date": "2026-01-01",
            "annual_cost_cents": "0",
            "is_active": "on",
        },
    )
    assert resp.status_code == 200
    assert "Tanggal akhir lisensi tidak boleh sebelum tanggal mulai." in resp.content.decode()
    assert ErmResource.objects.count() == 0

    # Validasi urutan tahun cakupan di form -> pesan Indonesia.
    resp = client.post(
        CREATE_URL,
        {
            "title": "Cakupan Terbalik",
            "resource_type": "database",
            "license_status": "active",
            "coverage_start_year": "2026",
            "coverage_end_year": "2020",
            "annual_cost_cents": "0",
            "is_active": "on",
        },
    )
    assert resp.status_code == 200
    assert "Tahun akhir cakupan tidak boleh sebelum tahun mulai." in resp.content.decode()
    assert ErmResource.objects.count() == 0

    # Buat resource valid -> redirect daftar + pesan sukses + audit.
    resp = client.post(
        CREATE_URL,
        {
            "title": "ProQuest Central",
            "provider": "ProQuest",
            "resource_type": "database",
            "identifier": "ISSN 1111-2222",
            "access_url": "https://www.proquest.com/",
            "coverage_start_year": "2020",
            "coverage_end_year": "2026",
            "license_name": "Langganan Kampus",
            "license_start_date": "2026-01-01",
            "license_end_date": "2026-12-31",
            "license_status": "active",
            "annual_cost_cents": "900000",
            "notes": "Akses penuh",
            "is_active": "on",
        },
        follow=True,
    )
    assert resp.status_code == 200
    assert "Sumber daya ERM berhasil ditambahkan." in resp.content.decode()
    resource = ErmResource.objects.get(title="ProQuest Central")
    assert resource.provider == "ProQuest"
    assert resource.resource_type == "database"
    assert resource.access_url == "https://www.proquest.com/"
    assert resource.coverage_start_year == 2020
    assert resource.coverage_end_year == 2026
    assert resource.license_start_date == date(2026, 1, 1)
    assert resource.license_end_date == date(2026, 12, 31)
    assert resource.annual_cost_cents == 900000
    assert resource.is_active is True
    entry = AuditLog.objects.get(action="erm.resource_create")
    assert entry.actor == staff
    assert entry.entity_id == str(resource.pk)

    # Daftar menampilkan resource + tautan detail/ubah.
    html = client.get(LIST_URL).content.decode()
    assert "ProQuest Central" in html
    assert 'data-testid="erm-resource-row"' in html
    assert 'data-testid="erm-resource-edit-link"' in html

    # Form ubah terisi data lama.
    edit_url = f"/staf/erm/{resource.pk}/ubah/"
    resp = client.get(edit_url)
    assert resp.status_code == 200
    assert "ProQuest Central" in resp.content.decode()
    assert 'data-testid="erm-title-input"' in resp.content.decode()

    # Ubah resource; checkbox is_active tidak dikirim -> False.
    resp = client.post(
        edit_url,
        {
            "title": "ProQuest Central Baru",
            "provider": "ProQuest LLC",
            "resource_type": "e_journal",
            "identifier": "",
            "access_url": "https://www.proquest.com/new/",
            "coverage_start_year": "2021",
            "coverage_end_year": "2027",
            "license_name": "Langganan Baru",
            "license_start_date": "2026-02-01",
            "license_end_date": "2027-01-31",
            "license_status": "expiring",
            "annual_cost_cents": "1000000",
            "notes": "Revisi",
        },
        follow=True,
    )
    assert resp.status_code == 200
    assert "Sumber daya ERM berhasil diperbarui." in resp.content.decode()
    resource.refresh_from_db()
    assert resource.title == "ProQuest Central Baru"
    assert resource.provider == "ProQuest LLC"
    assert resource.resource_type == "e_journal"
    assert resource.license_status == "expiring"
    assert resource.annual_cost_cents == 1000000
    assert resource.is_active is False
    entry = AuditLog.objects.get(action="erm.resource_update")
    assert entry.actor == staff
    assert entry.entity_id == str(resource.pk)

    # Detail menampilkan info lisensi.
    detail_url = f"/staf/erm/{resource.pk}/"
    resp = client.get(detail_url)
    assert resp.status_code == 200
    html = resp.content.decode()
    assert "ProQuest Central Baru" in html
    assert 'data-testid="erm-resource-delete-button"' in html
    assert "Langganan Baru" in html

    # Hapus resource lewat POST -> redirect daftar + audit.
    resp = client.post(
        f"/staf/erm/{resource.pk}/hapus/",
        follow=True,
    )
    assert resp.status_code == 200
    assert "Sumber daya ERM berhasil dihapus." in resp.content.decode()
    assert not ErmResource.objects.filter(pk=resource.pk).exists()
    entry = AuditLog.objects.get(action="erm.resource_delete")
    assert entry.actor == staff
    assert entry.entity_id == str(resource.pk)


@pytest.mark.django_db
def test_usage_workflow_detail_summary_and_messages(client):
    staff = erm_staff()
    client.force_login(staff)
    resource = make_resource("IEEE Xplore", license_name="Langganan IEEE")

    detail_url = f"/staf/erm/{resource.pk}/"
    usage_url = f"/staf/erm/{resource.pk}/penggunaan/tambah/"

    # Detail menampilkan form penggunaan & data-testid yang disepakati.
    resp = client.get(detail_url)
    assert resp.status_code == 200
    html = resp.content.decode()
    for testid in (
        "erm-usage-year-input",
        "erm-usage-month-input",
        "erm-usage-metric-select",
        "erm-usage-value-input",
        "erm-usage-add-button",
    ):
        assert f'data-testid="{testid}"' in html
    assert "Belum ada data penggunaan." in html

    # Tambah data penggunaan lewat POST -> redirect detail + pesan Indonesia.
    resp = client.post(
        usage_url,
        {"year": "2026", "month": "1", "metric": "searches", "value": "1200"},
        follow=True,
    )
    assert resp.status_code == 200
    assert "Data penggunaan berhasil disimpan." in resp.content.decode()
    record = EUsageRecord.objects.get(resource=resource, year=2026, month=1, metric="searches")
    assert record.value == 1200
    assert AuditLog.objects.filter(action="erm.usage_record", entity_id=str(record.pk)).exists()

    # Tambah metrik lain dan pastikan ringkasan total tampil di detail.
    client.post(
        usage_url,
        {"year": "2026", "month": "1", "metric": "full_text_downloads", "value": "340"},
    )
    client.post(
        usage_url,
        {"year": "2026", "month": "2", "metric": "record_views", "value": "56"},
    )
    html = client.get(detail_url).content.decode()
    assert 'data-testid="erm-usage-row"' in html
    assert "1200" in html
    assert "340" in html
    assert "56" in html
    assert "1596" in html  # total seluruh metrik = 1200 + 340 + 56

    # Duplikat kunci (tahun, bulan, metrik) -> upsert nilai, jumlah baris tetap.
    resp = client.post(
        usage_url,
        {"year": "2026", "month": "1", "metric": "searches", "value": "1500"},
        follow=True,
    )
    assert resp.status_code == 200
    assert "Data penggunaan berhasil disimpan." in resp.content.decode()
    assert (
        EUsageRecord.objects.filter(
            resource=resource, year=2026, month=1, metric="searches"
        ).count()
        == 1
    )
    record.refresh_from_db()
    assert record.value == 1500
    assert AuditLog.objects.filter(action="erm.usage_record").count() == 4

    # Rentang tidak valid: tahun < 2000 -> pesan Indonesia & tidak ada data baru.
    resp = client.post(
        usage_url,
        {"year": "1999", "month": "1", "metric": "searches", "value": "10"},
        follow=True,
    )
    assert resp.status_code == 200
    assert "Tahun minimal 2000." in resp.content.decode()
    assert EUsageRecord.objects.filter(year=1999).count() == 0

    # Bulan di luar 1..12 -> pesan Indonesia.
    resp = client.post(
        usage_url,
        {"year": "2026", "month": "13", "metric": "searches", "value": "10"},
        follow=True,
    )
    assert resp.status_code == 200
    assert "Bulan harus antara 1 dan 12." in resp.content.decode()
    assert EUsageRecord.objects.filter(month=13).count() == 0

    # Nilai negatif -> pesan Indonesia.
    resp = client.post(
        usage_url,
        {"year": "2026", "month": "3", "metric": "searches", "value": "-5"},
        follow=True,
    )
    assert resp.status_code == 200
    assert "Nilai tidak boleh negatif." in resp.content.decode()
    assert EUsageRecord.objects.filter(month=3).count() == 0

    # Metrik tidak dikenal -> pesan Indonesia.
    resp = client.post(
        usage_url,
        {"year": "2026", "month": "3", "metric": "bogus", "value": "5"},
        follow=True,
    )
    assert resp.status_code == 200
    assert "Metrik tidak valid." in resp.content.decode()
    assert EUsageRecord.objects.filter(month=3).count() == 0


@pytest.mark.django_db
def test_staff_list_filters_and_search(client):
    staff = erm_staff()
    client.force_login(staff)
    make_resource("IEEE Xplore", provider="IEEE", resource_type="database")
    make_resource(
        "Jurnal Kedokteran",
        provider="Elsevier",
        resource_type="e_journal",
        license_status="expired",
        is_active=False,
    )
    make_resource("Ebook Nusantara", provider="Gramedia", resource_type="e_book")

    # Filter resource_type.
    html = client.get(LIST_URL, {"resource_type": "e_journal"}).content.decode()
    assert "Jurnal Kedokteran" in html
    assert "IEEE Xplore" not in html
    assert "Ebook Nusantara" not in html

    # Filter is_active=1 hanya resource aktif.
    html = client.get(LIST_URL, {"is_active": "1"}).content.decode()
    assert "IEEE Xplore" in html
    assert "Ebook Nusantara" in html
    assert "Jurnal Kedokteran" not in html

    # Filter is_active=0 hanya resource nonaktif.
    html = client.get(LIST_URL, {"is_active": "0"}).content.decode()
    assert "Jurnal Kedokteran" in html
    assert "IEEE Xplore" not in html

    # Filter license_status.
    html = client.get(LIST_URL, {"license_status": "expired"}).content.decode()
    assert "Jurnal Kedokteran" in html
    assert "IEEE Xplore" not in html

    # Pencarian q pada judul/provider/identifier.
    html = client.get(LIST_URL, {"q": "elsevier"}).content.decode()
    assert "Jurnal Kedokteran" in html
    assert "IEEE Xplore" not in html
    html = client.get(LIST_URL, {"q": "Nusantara"}).content.decode()
    assert "Ebook Nusantara" in html
    assert "Jurnal Kedokteran" not in html

    # Kombinasi filter.
    html = client.get(
        LIST_URL, {"resource_type": "database", "is_active": "1", "q": "IEEE"}
    ).content.decode()
    assert "IEEE Xplore" in html
    assert "Ebook Nusantara" not in html


# ---------- Halaman Publik ----------


@pytest.mark.django_db
def test_public_erm_list_only_active_and_filters(client):
    make_resource("IEEE Xplore", provider="IEEE", access_url="https://ieeexplore.ieee.org/")
    make_resource("Ebook Nusantara", provider="Gramedia", resource_type="e_book")
    make_resource(
        "Jurnal Tersembunyi",
        provider="Rahasia",
        resource_type="e_journal",
        is_active=False,
    )

    # Halaman publik dapat diakses tanpa login & memakai layout publik.
    resp = client.get(PUBLIC_URL)
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'data-testid="public-nav-catalog"' in html
    assert "IEEE Xplore" in html
    assert "Ebook Nusantara" in html
    assert "Jurnal Tersembunyi" not in html

    # Pencarian q menyaring hasil.
    html = client.get(PUBLIC_URL, {"q": "IEEE"}).content.decode()
    assert "IEEE Xplore" in html
    assert "Ebook Nusantara" not in html
    assert "Jurnal Tersembunyi" not in html

    # Filter jenis sumber daya.
    html = client.get(PUBLIC_URL, {"resource_type": "e_book"}).content.decode()
    assert "Ebook Nusantara" in html
    assert "IEEE Xplore" not in html

    # Resource nonaktif tidak muncul meski cocok pencarian.
    html = client.get(PUBLIC_URL, {"q": "Rahasia"}).content.decode()
    assert "Jurnal Tersembunyi" not in html


# ---------- Permission, 404, 405, CSRF, Peran, Navigasi, Admin ----------


@pytest.mark.django_db
def test_permissions_403_404_405_csrf_and_roles(client):
    resource = make_resource("IEEE Xplore")
    detail_url = f"/staf/erm/{resource.pk}/"
    edit_url = f"/staf/erm/{resource.pk}/ubah/"
    delete_url = f"/staf/erm/{resource.pk}/hapus/"
    usage_url = f"/staf/erm/{resource.pk}/penggunaan/tambah/"

    # Anonymous diarahkan ke halaman login staf untuk halaman staf.
    resp = client.get(LIST_URL)
    assert resp.status_code == 302
    assert resp.url.startswith("/staf/login/")

    # Staf tanpa permission mendapat 403 di semua halaman & aksi.
    plain = User.objects.create_user("staf_kosong_erm", password="x", is_staff=True)
    client.force_login(plain)
    for url in (LIST_URL, CREATE_URL, detail_url, edit_url):
        assert client.get(url).status_code == 403
    for url in (delete_url, usage_url):
        assert client.post(url).status_code == 403

    # User non-staf ditolak 403.
    member = User.objects.create_user("anggota_erm", password="x", is_staff=False)
    client.force_login(member)
    assert client.get(LIST_URL).status_code == 403

    # Staf dengan izin lihat saja: boleh GET daftar/detail, ditolak 403 untuk aksi lain.
    viewer = erm_staff("staf_view_erm", "view_ermresource")
    client.force_login(viewer)
    assert client.get(LIST_URL).status_code == 200
    assert client.get(detail_url).status_code == 200
    assert client.get(CREATE_URL).status_code == 403
    assert client.get(edit_url).status_code == 403
    assert client.post(delete_url).status_code == 403
    assert (
        client.post(
            usage_url,
            {"year": "2026", "month": "1", "metric": "searches", "value": "1"},
        ).status_code
        == 403
    )
    assert ErmResource.objects.filter(pk=resource.pk).exists()

    # 404 untuk data yang tidak ditemukan.
    full = erm_staff("staf_lengkap_erm")
    client.force_login(full)
    assert client.get("/staf/erm/999999/").status_code == 404
    assert client.get("/staf/erm/999999/ubah/").status_code == 404
    assert client.post("/staf/erm/999999/hapus/").status_code == 404
    assert (
        client.post(
            "/staf/erm/999999/penggunaan/tambah/",
            {"year": "2026", "month": "1", "metric": "searches", "value": "1"},
        ).status_code
        == 404
    )

    # Endpoint POST-only menolak GET dengan 405.
    assert client.get(delete_url).status_code == 405
    assert client.get(usage_url).status_code == 405

    # Client yang memeriksa CSRF: POST tanpa token ditolak 403.
    csrf_client = Client(enforce_csrf_checks=True)
    csrf_client.force_login(full)
    assert csrf_client.post(delete_url).status_code == 403
    assert (
        csrf_client.post(
            usage_url,
            {"year": "2026", "month": "1", "metric": "searches", "value": "1"},
        ).status_code
        == 403
    )
    assert EUsageRecord.objects.count() == 0
    resp = csrf_client.get(detail_url)
    assert resp.status_code == 200
    csrf_token = resp.cookies["csrftoken"].value
    resp = csrf_client.post(
        usage_url,
        {
            "csrfmiddlewaretoken": csrf_token,
            "year": "2026",
            "month": "1",
            "metric": "searches",
            "value": "7",
        },
    )
    assert resp.status_code == 302
    assert EUsageRecord.objects.filter(resource=resource, value=7).exists()
    resp = csrf_client.post(
        delete_url,
        {"csrfmiddlewaretoken": csrf_token},
    )
    assert resp.status_code == 302
    assert not ErmResource.objects.filter(pk=resource.pk).exists()

    # Peran Pustakawan mendapat seluruh permission erm dan bisa mengakses halaman.
    ensure_roles()
    erm_codenames = set(
        Permission.objects.filter(content_type__app_label="erm").values_list("codename", flat=True)
    )
    assert {
        "view_ermresource",
        "add_ermresource",
        "change_ermresource",
        "delete_ermresource",
        "view_eusagerecord",
        "add_eusagerecord",
        "change_eusagerecord",
        "delete_eusagerecord",
    } <= erm_codenames
    pustakawan_group = Group.objects.get(name="Pustakawan")
    assert (
        set(
            pustakawan_group.permissions.filter(content_type__app_label="erm").values_list(
                "codename", flat=True
            )
        )
        == erm_codenames
    )
    admin_group = Group.objects.get(name="Admin")
    assert admin_group.permissions.filter(content_type__app_label="erm").count() == len(
        erm_codenames
    )
    sirkulasi_group = Group.objects.get(name="Petugas Sirkulasi")
    assert sirkulasi_group.permissions.filter(content_type__app_label="erm").count() == 0

    other = make_resource("Sumber Daya Peran")
    other_detail = f"/staf/erm/{other.pk}/"
    other_usage = f"/staf/erm/{other.pk}/penggunaan/tambah/"

    pustakawan_user = User.objects.create_user("pustakawan_role_erm", password="x", is_staff=True)
    pustakawan_user.groups.add(pustakawan_group)
    client.force_login(User.objects.get(pk=pustakawan_user.pk))
    assert client.get(LIST_URL).status_code == 200
    assert client.get(CREATE_URL).status_code == 200
    assert client.get(other_detail).status_code == 200
    resp = client.post(
        other_usage,
        {"year": "2026", "month": "4", "metric": "searches", "value": "3"},
    )
    assert resp.status_code == 302
    assert EUsageRecord.objects.filter(resource=other, value=3).exists()

    sirkulasi_user = User.objects.create_user("sirkulasi_role_erm", password="x", is_staff=True)
    sirkulasi_user.groups.add(sirkulasi_group)
    client.force_login(User.objects.get(pk=sirkulasi_user.pk))
    assert client.get(LIST_URL).status_code == 403
    assert client.get(CREATE_URL).status_code == 403
    assert client.post(other_usage).status_code == 403


@pytest.mark.django_db
def test_nav_erm_partial_gated_by_permissions():
    rf = RequestFactory()

    no_perm = User.objects.create_user("tanpa_izin_erm", password="x", is_staff=True)
    req = rf.get("/")
    req.user = no_perm
    html = render_to_string("staff/_nav_erm.html", request=req)
    assert 'data-testid="erm-nav-resources"' not in html

    viewer = erm_staff("nav_view_erm", "view_ermresource")
    req.user = viewer
    html = render_to_string("staff/_nav_erm.html", request=req)
    assert 'data-testid="erm-nav-resources"' in html
    assert "Sumber Daya ERM" in html

    full = erm_staff("nav_lengkap_erm")
    req.user = full
    html = render_to_string("staff/_nav_erm.html", request=req)
    assert 'data-testid="erm-nav-resources"' in html


@pytest.mark.django_db
def test_admin_registration_erm():
    assert admin.site.is_registered(ErmResource)
    assert admin.site.is_registered(EUsageRecord)

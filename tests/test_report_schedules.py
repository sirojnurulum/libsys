from datetime import date, datetime, timedelta
from io import BytesIO, StringIO
from pathlib import Path

import openpyxl
import pytest
from django.contrib import admin
from django.contrib.auth.models import Permission, User
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from reports.models import ReportSchedule
from reports.services import run_scheduled_exports

ROOT = Path(__file__).resolve().parent.parent


def make_staff(username="staf"):
    # Buat user staf dengan permission lihat anggota (syarat akses laporan).
    user = User.objects.create_user(username=username, password="x", is_staff=True)
    user.user_permissions.add(Permission.objects.get(codename="view_patron"))
    return user


@pytest.mark.django_db
def test_report_schedule_model_validation_and_admin():
    # Jadwal valid dengan beberapa email penerima (dipisah koma).
    schedule = ReportSchedule(
        name="Laporan Harian",
        report_slug="koleksi",
        export_format="xlsx",
        recipients="a@example.id, b@example.id",
        frequency="daily",
    )
    schedule.full_clean()
    schedule.save()
    assert schedule.email_list == ["a@example.id", "b@example.id"]
    assert schedule.last_run_at is None
    assert schedule.is_active is True
    assert ReportSchedule.objects.get(pk=schedule.pk).name == "Laporan Harian"

    # Nama harus unik.
    dup = ReportSchedule(name="Laporan Harian", report_slug="koleksi")
    with pytest.raises(ValidationError):
        dup.full_clean()

    # Slug laporan tidak dikenal harus ditolak saat validasi.
    bad_slug = ReportSchedule(name="Salah Slug", report_slug="tidak_ada")
    with pytest.raises(ValidationError):
        bad_slug.full_clean()

    # Format ekspor selain xlsx/pdf harus ditolak.
    bad_format = ReportSchedule(name="Format Salah", report_slug="koleksi", export_format="csv")
    with pytest.raises(ValidationError):
        bad_format.full_clean()

    # Email penerima tidak valid harus ditolak.
    bad_email = ReportSchedule(name="Email Salah", report_slug="koleksi", recipients="bukan-email")
    with pytest.raises(ValidationError):
        bad_email.full_clean()

    # Model harus terdaftar di Django admin.
    assert ReportSchedule in admin.site._registry


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_run_scheduled_exports_daily_xlsx_creates_file_and_sends_email(tmp_path):
    mail.outbox.clear()
    bib = BibliographicRecord.objects.create(title="Buku Terjadwal")
    Item.objects.create(bib=bib, barcode="SCH-1", status="available")
    schedule = ReportSchedule.objects.create(
        name="Harian XLSX",
        report_slug="koleksi",
        export_format="xlsx",
        recipients="pustakawan@example.id, admin@example.id",
        frequency="daily",
    )
    now = timezone.make_aware(datetime(2026, 12, 17, 8, 0), timezone.get_current_timezone())
    with override_settings(REPORT_EXPORT_DIR=tmp_path):
        stats = run_scheduled_exports(now=now)

    # Satu jadwal dibuat, satu email terkirim, tanpa kegagalan.
    assert stats["generated"] == 1
    assert stats["emailed"] == 1
    assert stats["failed"] == 0
    files = list(tmp_path.iterdir())
    assert len(files) == 1
    assert files[0].suffix == ".xlsx"
    wb = openpyxl.load_workbook(BytesIO(files[0].read_bytes()))
    assert wb.active.cell(row=2, column=1).value == "Buku Terjadwal"

    # Email terkirim ke semua penerima dengan lampiran xlsx.
    assert len(mail.outbox) == 1
    msg = mail.outbox[0]
    assert msg.to == ["pustakawan@example.id", "admin@example.id"]
    assert "Harian XLSX" in msg.subject
    assert len(msg.attachments) == 1
    assert msg.attachments[0][0].endswith(".xlsx")
    assert msg.attachments[0][1].startswith(b"PK")

    # last_run_at diperbarui ke waktu eksekusi.
    schedule.refresh_from_db()
    assert schedule.last_run_at == now


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_run_scheduled_exports_pdf_without_recipients_and_command(tmp_path):
    mail.outbox.clear()
    bib = BibliographicRecord.objects.create(title="Buku PDF Terjadwal")
    Item.objects.create(bib=bib, barcode="SCH-PDF", status="available")
    schedule = ReportSchedule.objects.create(
        name="Bulanan PDF",
        report_slug="koleksi",
        export_format="pdf",
        recipients="",
        frequency="monthly",
    )
    out = StringIO()
    with override_settings(REPORT_EXPORT_DIR=tmp_path):
        call_command(
            "run_scheduled_exports",
            "--now",
            "2026-12-17T08:00:00+07:00",
            stdout=out,
        )

    # File PDF valid dibuat dan tidak ada email karena penerima kosong.
    files = list(tmp_path.iterdir())
    assert len(files) == 1
    assert files[0].suffix == ".pdf"
    assert files[0].read_bytes().startswith(b"%PDF")
    assert mail.outbox == []

    # last_run_at terisi sesuai waktu lokal eksekusi.
    schedule.refresh_from_db()
    assert schedule.last_run_at is not None
    assert timezone.localtime(schedule.last_run_at).date() == date(2026, 12, 17)

    # Output command menampilkan hitungan ringkas.
    output = out.getvalue()
    assert "Dibuat: 1" in output
    assert "Gagal: 0" in output


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_run_scheduled_exports_skips_not_due(tmp_path):
    mail.outbox.clear()
    now = timezone.make_aware(datetime(2026, 12, 17, 8, 0), timezone.get_current_timezone())
    daily_done = ReportSchedule.objects.create(
        name="Harian Sudah",
        report_slug="koleksi",
        frequency="daily",
        recipients="a@example.id",
        last_run_at=now - timedelta(hours=1),
    )
    weekly_recent = ReportSchedule.objects.create(
        name="Mingguan Baru",
        report_slug="koleksi",
        frequency="weekly",
        recipients="a@example.id",
        last_run_at=now - timedelta(days=3),
    )
    monthly_same = ReportSchedule.objects.create(
        name="Bulanan Bulan Ini",
        report_slug="koleksi",
        frequency="monthly",
        recipients="a@example.id",
        last_run_at=timezone.make_aware(datetime(2026, 12, 1, 8, 0), timezone.get_current_timezone()),
    )
    inactive = ReportSchedule.objects.create(
        name="Nonaktif",
        report_slug="koleksi",
        frequency="daily",
        is_active=False,
        recipients="a@example.id",
    )
    previous_runs = {
        daily_done.pk: daily_done.last_run_at,
        weekly_recent.pk: weekly_recent.last_run_at,
        monthly_same.pk: monthly_same.last_run_at,
    }
    with override_settings(REPORT_EXPORT_DIR=tmp_path):
        stats = run_scheduled_exports(now=now)

    # Tiga jadwal aktif belum jatuh tempo dilewati; jadwal nonaktif tidak diproses.
    assert stats["generated"] == 0
    assert stats["skipped"] == 3
    assert stats["failed"] == 0
    assert list(tmp_path.iterdir()) == []
    assert mail.outbox == []
    for schedule in (daily_done, weekly_recent, monthly_same):
        schedule.refresh_from_db()
        assert schedule.last_run_at == previous_runs[schedule.pk]
    inactive.refresh_from_db()
    assert inactive.last_run_at is None


@pytest.mark.django_db
def test_run_scheduled_exports_weekly_and_monthly_due_rules(tmp_path):
    now = timezone.make_aware(datetime(2026, 12, 17, 8, 0), timezone.get_current_timezone())
    weekly = ReportSchedule.objects.create(
        name="Mingguan Due",
        report_slug="koleksi",
        frequency="weekly",
        recipients="",
        last_run_at=now - timedelta(days=7),
    )
    monthly = ReportSchedule.objects.create(
        name="Bulanan Bulan Lalu",
        report_slug="koleksi",
        frequency="monthly",
        recipients="",
        last_run_at=timezone.make_aware(datetime(2026, 11, 30, 8, 0), timezone.get_current_timezone()),
    )
    with override_settings(REPORT_EXPORT_DIR=tmp_path):
        stats = run_scheduled_exports(now=now)

    # Keduanya jatuh tempo: mingguan >= 7 hari, bulanan ganti bulan.
    assert stats["generated"] == 2
    assert stats["failed"] == 0
    weekly.refresh_from_db()
    monthly.refresh_from_db()
    assert weekly.last_run_at == now
    assert monthly.last_run_at == now
    names = sorted(p.name for p in tmp_path.iterdir())
    assert len(names) == 2
    assert all(name.endswith(".xlsx") for name in names)


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
def test_run_scheduled_exports_continues_after_failure(tmp_path):
    mail.outbox.clear()
    bib = BibliographicRecord.objects.create(title="Buku Batch")
    Item.objects.create(bib=bib, barcode="SCH-BATCH", status="available")
    # Slug tidak valid sengaja dibuat lewat objects.create (melewati validasi model).
    bad = ReportSchedule.objects.create(
        name="Rusak",
        report_slug="tidak_ada",
        export_format="xlsx",
        frequency="daily",
        recipients="a@example.id",
    )
    good = ReportSchedule.objects.create(
        name="Baik",
        report_slug="koleksi",
        export_format="xlsx",
        frequency="daily",
        recipients="b@example.id",
    )
    now = timezone.make_aware(datetime(2026, 12, 17, 8, 0), timezone.get_current_timezone())
    with override_settings(REPORT_EXPORT_DIR=tmp_path):
        stats = run_scheduled_exports(now=now)

    # Jadwal rusak gagal tapi tidak menghentikan jadwal berikutnya.
    assert stats["failed"] == 1
    assert stats["generated"] == 1
    assert len(list(tmp_path.iterdir())) == 1
    bad.refresh_from_db()
    good.refresh_from_db()
    assert bad.last_run_at is None
    assert good.last_run_at == now
    assert len(mail.outbox) == 1
    assert mail.outbox[0].to == ["b@example.id"]


@pytest.mark.django_db
def test_reports_dashboard_lists_schedules(client):
    staff = make_staff()
    client.force_login(staff)
    ReportSchedule.objects.create(
        name="Jadwal Mingguan",
        report_slug="koleksi",
        frequency="weekly",
        recipients="a@example.id",
    )
    response = client.get("/staf/laporan/")
    assert response.status_code == 200
    assert b'data-testid="report-schedule-list"' in response.content
    assert b'data-testid="report-schedule-item"' in response.content
    assert b"Jadwal Mingguan" in response.content


def test_systemd_report_units_exist_and_reference_command():
    service = (ROOT / "deploy" / "libsys-reports.service").read_text()
    assert "run_scheduled_exports" in service
    assert "docker compose" in service
    assert "WorkingDirectory=/opt/libsys" in service
    assert "Type=oneshot" in service
    timer = (ROOT / "deploy" / "libsys-reports.timer").read_text()
    assert "OnCalendar=" in timer
    assert "Unit=libsys-reports.service" in timer
    assert "Persistent=true" in timer
    assert "WantedBy=timers.target" in timer

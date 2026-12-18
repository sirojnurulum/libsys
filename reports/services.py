# Import logging untuk mencatat kegagalan per jadwal laporan.
import logging

# Import dataclass/field untuk struktur hasil laporan (ReportSpec).
from dataclasses import dataclass, field

# Import date/datetime/time/timedelta untuk parsing dan batas tanggal laporan.
from datetime import date, datetime, time, timedelta

# Import Path untuk operasi direktori/file ekspor terjadwal.
from pathlib import Path

# Import settings untuk membaca direktori ekspor dan email pengirim.
from django.conf import settings

# Import EmailMessage untuk mengirim email laporan terjadwal beserta lampiran biner.
from django.core.mail import EmailMessage

# Import agregasi Django Count/Q untuk query laporan.
from django.db.models import Count, Q

# Import timezone untuk batas lokal hari/bulan.
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy as _lazy

# Import model katalog untuk laporan koleksi.
from catalog.models import BibliographicRecord, Item

# Import model sirkulasi untuk laporan sirkulasi/keterlambatan/denda/populer.
from circulation.models import Fine, Loan

# Import model anggota untuk laporan anggota.
from patrons.models import Patron

# Import fungsi ekspor XLSX/PDF untuk jadwal laporan otomatis.
from .exports import export_pdf, export_xlsx

# Import model jadwal laporan (tidak import REPORT_TITLES agar tidak circular).
from .models import ReportSchedule

# Logger modul untuk kegagalan jadwal laporan.
logger = logging.getLogger(__name__)


# Spesifikasi satu laporan: slug, judul, header kolom, baris, ringkasan, flag filter tanggal.
@dataclass
class ReportSpec:
    # Identitas laporan di URL.
    slug: str
    # Judul laporan yang ditampilkan.
    title: str
    # Nama kolom header tabel.
    headers: list[str]
    # Baris data laporan (default list kosong).
    rows: list[list] = field(default_factory=list)
    # Baris ringkasan (teks) di bawah judul.
    summary: list[str] = field(default_factory=list)
    # Apakah laporan mendukung filter tanggal start/end.
    date_filter: bool = False


# Daftar laporan yang tersedia: slug -> judul.
REPORT_TITLES = {
    "koleksi": _lazy("Laporan Koleksi"),
    "koleksi_lokasi": _lazy("Ringkasan Koleksi per Lokasi"),
    "sirkulasi": _lazy("Laporan Sirkulasi"),
    "sirkulasi_bulanan": _lazy("Rekap Sirkulasi Bulanan"),
    "keterlambatan": _lazy("Laporan Keterlambatan"),
    "denda": _lazy("Laporan Denda"),
    "anggota": _lazy("Laporan Anggota"),
    "anggota_aktif": _lazy("Anggota Aktif"),
    "populer": _lazy("Buku Populer"),
}


# Format nominal sen (cents) ke string Rupiah dengan pemisah ribuan titik.
def _rupiah(cents: int) -> str:
    # Bulatkan bagi 100 dulu, format ribuan koma lalu ganti ke titik -> "Rp 12.000".
    return f"Rp {int(cents or 0) // 100:,}".replace(",", ".")


# Parse string tanggal ISO (YYYY-MM-DD); None bila kosong; ValueError bila format salah.
def _parse_date(value: str | None) -> date | None:
    # Nilai kosong -> tidak ada filter.
    if not value:
        return None
    try:
        # Parse format ISO.
        return date.fromisoformat(value)
    # Format salah -> ValueError dengan pesan ramah pengguna.
    except ValueError as exc:
        raise ValueError(_("Tanggal tidak valid (gunakan format YYYY-MM-DD).")) from exc


# Ubah rentang tanggal lokal [start, end] menjadi batas datetime lokal [start_dt, end_dt).
def _local_bounds(start: date | None, end: date | None):
    # Zona waktu aktif (settings.TIME_ZONE).
    tz = timezone.get_current_timezone()
    # Awal hari start (00:00) sebagai batas bawah inklusif.
    start_dt = timezone.make_aware(datetime.combine(start, time.min), tz) if start else None
    # Awal hari setelah end (00:00 hari berikutnya) sebagai batas atas eksklusif.
    end_dt = (
        timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), tz)
        if end
        else None
    )
    return start_dt, end_dt


# Laporan koleksi: semua judul bibliografi dengan total & jumlah eksemplar tersedia.
def _koleksi() -> ReportSpec:
    # Annotate tiap judul dengan total item dan item berstatus AVAILABLE.
    records = BibliographicRecord.objects.annotate(
        total_items=Count("items"),
        available_items=Count("items", filter=Q(items__status=Item.Status.AVAILABLE)),
    ).order_by("title", "id")
    # Susun baris [judul, pengarang, tahun, total, tersedia] (fallback "-").
    rows = [
        [
            r.title,
            r.author or "-",
            r.publication_year or "-",
            r.total_items,  # pyright: ignore[reportAttributeAccessIssue]
            r.available_items,  # pyright: ignore[reportAttributeAccessIssue]
        ]
        for r in records
    ]
    # Kembalikan spesifikasi laporan koleksi.
    return ReportSpec(
        "koleksi",
        _("Laporan Koleksi"),
        [_("Judul"), _("Pengarang"), _("Tahun"), _("Total Eksemplar"), _("Tersedia")],
        rows,
        summary=[_("Total judul: %(count)s") % {"count": records.count()}],
    )


# Laporan sirkulasi: daftar peminjaman (opsional difilter rentang tanggal pinjam).
def _sirkulasi(params) -> ReportSpec:
    # Parse parameter start/end dari query.
    start = _parse_date(params.get("start"))
    end = _parse_date(params.get("end"))
    # Konversi ke batas datetime lokal.
    start_dt, end_dt = _local_bounds(start, end)
    # Query peminjaman beserta relasi item/bib/patron, terbaru dulu.
    loans = Loan.objects.select_related("item__bib", "patron").order_by("-checked_out_at", "-id")
    # Terapkan filter tanggal pinjam bila ada.
    if start_dt:
        loans = loans.filter(checked_out_at__gte=start_dt)
    if end_dt:
        loans = loans.filter(checked_out_at__lt=end_dt)
    # Kumpulkan baris laporan.
    rows = []
    for loan in loans:
        # Tanggal pinjam lokal format ISO.
        checked = timezone.localtime(loan.checked_out_at).date().isoformat()
        # Tanggal kembali lokal format ISO atau "-" bila belum kembali.
        returned = (
            timezone.localtime(loan.returned_at).date().isoformat()
            if loan.returned_at
            else "-"
        )
        # Nama anggota atau "-" bila tidak ada patron.
        patron_name = loan.patron.full_name if loan.patron else "-"
        rows.append(
            [checked, loan.item.bib.title, loan.item.barcode, patron_name, loan.due_at, returned]
        )
    # Kembalikan spesifikasi laporan sirkulasi (mendukung filter tanggal).
    return ReportSpec(
        "sirkulasi",
        _("Laporan Sirkulasi"),
        [_("Tanggal Pinjam"), _("Judul"), _("Barcode"), _("Anggota"), _("Jatuh Tempo"), _("Tanggal Kembali")],
        rows,
        summary=[_("Total transaksi: %(count)s") % {"count": len(rows)}],
        date_filter=True,
    )


# Laporan keterlambatan: pinjaman belum kembali yang due_at-nya sudah lewat.
def _keterlambatan() -> ReportSpec:
    # Tanggal lokal hari ini.
    today = timezone.localdate()
    # Filter pinjaman belum kembali dan jatuh tempo sebelum hari ini.
    loans = (
        Loan.objects.filter(returned_at__isnull=True, due_at__lt=today)
        .select_related("item__bib", "patron")
        .order_by("due_at", "id")
    )
    # Kumpulkan baris laporan.
    rows = []
    for loan in loans:
        # Nama dan nomor anggota (fallback "-").
        patron_name = loan.patron.full_name if loan.patron else "-"
        member_no = loan.patron.member_no if loan.patron else "-"
        rows.append(
            [
                loan.item.bib.title,
                loan.item.barcode,
                patron_name,
                member_no,
                loan.due_at,
                # Jumlah hari terlambat = selisih hari ini dengan due_at.
                (today - loan.due_at).days,
            ]
        )
    # Kembalikan spesifikasi laporan keterlambatan.
    return ReportSpec(
        "keterlambatan",
        _("Laporan Keterlambatan"),
        [_("Judul"), _("Barcode"), _("Anggota"), _("Nomor Anggota"), _("Jatuh Tempo"), _("Hari Terlambat")],
        rows,
        summary=[_("Jumlah pinjaman terlambat: %(count)s") % {"count": len(rows)}],
    )


# Laporan denda: semua denda dengan nominal dan status lunas/belum.
def _denda() -> ReportSpec:
    # Query denda beserta patron, terbaru dulu.
    fines = Fine.objects.select_related("patron").order_by("-assessed_at", "-id")
    # Kumpulkan baris dan akumulasi total denda belum lunas (sen).
    rows = []
    outstanding = 0
    for fine in fines:
        # Tambahkan ke outstanding hanya bila belum dibayar (paid_at None).
        if fine.paid_at is None:
            outstanding += fine.amount_cents
        rows.append(
            [
                # Tanggal penilaian denda (lokal, ISO).
                timezone.localtime(fine.assessed_at).date().isoformat(),
                fine.patron.full_name if fine.patron else "-",
                fine.patron.member_no if fine.patron else "-",
                # Label alasan (display value dari choices).
                fine.get_reason_display(),
                # Nominal terformat Rupiah.
                _rupiah(fine.amount_cents),
                _("Lunas") if fine.paid_at else _("Belum lunas"),
            ]
        )
    # Kembalikan spesifikasi laporan denda.
    return ReportSpec(
        "denda",
        _("Laporan Denda"),
        [
            _("Tanggal"),
            _("Anggota"),
            _("Nomor Anggota"),
            _("Alasan"),
            _("Nominal"),
            _("Status"),
        ],
        rows,
        summary=[
            _("Total denda belum lunas: %(amount)s") % {"amount": _rupiah(outstanding)}
        ],
    )


# Laporan anggota: daftar patron dengan kategori, masa berlaku, status, opsi simpan riwayat.
def _anggota() -> ReportSpec:
    # Query semua patron urut nomor anggota.
    patrons = Patron.objects.order_by("member_no")
    # Susun baris laporan.
    rows = [
        [
            p.member_no,
            p.full_name,
            p.get_category_display(),
            p.membership_expires_at,
            _("Aktif") if p.is_active else _("Nonaktif"),
            _("Ya") if p.history_retention_opt_in else _("Tidak"),
        ]
        for p in patrons
    ]
    # Kembalikan spesifikasi laporan anggota.
    return ReportSpec(
        "anggota",
        _("Laporan Anggota"),
        [
            _("Nomor Anggota"),
            _("Nama"),
            _("Kategori"),
            _("Masa Berlaku"),
            _("Status"),
            _("Simpan Riwayat"),
        ],
        rows,
        summary=[_("Total anggota: %(count)s") % {"count": len(rows)}],
    )


# Laporan buku populer: judul dengan jumlah peminjaman terbanyak (opsional filter tanggal).
def _populer(params) -> ReportSpec:
    # Parse parameter start/end.
    start = _parse_date(params.get("start"))
    end = _parse_date(params.get("end"))
    # Batas datetime lokal.
    start_dt, end_dt = _local_bounds(start, end)
    # Mulai dari semua loan.
    loans = Loan.objects.all()
    # Terapkan filter tanggal pinjam bila ada.
    if start_dt:
        loans = loans.filter(checked_out_at__gte=start_dt)
    if end_dt:
        loans = loans.filter(checked_out_at__lt=end_dt)
    # Kelompokkan per judul (bib) dan hitung jumlah pinjaman, urut terbanyak.
    rows_qs = (
        loans.values("item__bib_id", "item__bib__title", "item__bib__author")
        .annotate(borrowed=Count("id"))
        .order_by("-borrowed", "item__bib__title")
    )
    # Susun baris [judul, pengarang, jumlah pinjam].
    rows = [[r["item__bib__title"], r["item__bib__author"] or "-", r["borrowed"]] for r in rows_qs]
    # Kembalikan spesifikasi buku populer (mendukung filter tanggal).
    return ReportSpec(
        "populer",
        _("Buku Populer"),
        [_("Judul"), _("Pengarang"), _("Jumlah Pinjam")],
        rows,
        summary=[_("Jumlah judul dipinjam: %(count)s") % {"count": len(rows)}],
        date_filter=True,
    )


# Laporan ringkasan koleksi per lokasi: total eksemplar, tersedia, dipinjam, dan lainnya.
def _koleksi_lokasi() -> ReportSpec:
    # Kelompokkan item per location_code dan hitung jumlah per status utama.
    groups = (
        Item.objects.values("location_code")
        .annotate(
            total=Count("id"),
            available=Count("id", filter=Q(status=Item.Status.AVAILABLE)),
            on_loan=Count("id", filter=Q(status=Item.Status.ON_LOAN)),
        )
        .order_by("location_code")
    )
    # Susun baris laporan dan akumulasi total eksemplar keseluruhan.
    rows = []
    total_all = 0
    for group in groups:
        total = group["total"]
        available = group["available"]
        on_loan = group["on_loan"]
        # Status lain = total dikurangi tersedia dan dipinjam (mis. rusak/hilang/transit).
        other = total - available - on_loan
        total_all += total
        # Lokasi kosong diberi label yang mudah dipahami.
        location = group["location_code"] or _("(Tanpa lokasi)")
        rows.append([location, total, available, on_loan, other])
    # Kembalikan spesifikasi laporan koleksi per lokasi.
    return ReportSpec(
        "koleksi_lokasi",
        _("Ringkasan Koleksi per Lokasi"),
        [
            _("Lokasi"),
            _("Total Eksemplar"),
            _("Tersedia"),
            _("Dipinjam"),
            _("Lainnya"),
        ],
        rows,
        summary=[
            _("Total lokasi: %(count)s") % {"count": len(rows)},
            _("Total eksemplar: %(count)s") % {"count": total_all},
        ],
    )


# Laporan rekap sirkulasi bulanan: jumlah pinjam, kembali, dan terlambat per bulan (YYYY-MM).
def _sirkulasi_bulanan(params) -> ReportSpec:
    # Parse parameter start/end dan batas datetime lokal (konsisten dengan laporan sirkulasi).
    start = _parse_date(params.get("start"))
    end = _parse_date(params.get("end"))
    start_dt, end_dt = _local_bounds(start, end)
    # Query seluruh pinjaman lalu filter tanggal pinjam bila ada.
    loans = Loan.objects.all()
    if start_dt:
        loans = loans.filter(checked_out_at__gte=start_dt)
    if end_dt:
        loans = loans.filter(checked_out_at__lt=end_dt)
    # Tanggal lokal hari ini untuk menentukan pinjaman terbuka yang sudah terlambat.
    today = timezone.localdate()
    # Akumulasi per bulan: dict bulan -> {borrowed, returned, late}.
    months: dict[str, dict[str, int]] = {}

    # Ambil (atau buat) bucket bulan tertentu.
    def bucket(month: str) -> dict[str, int]:
        return months.setdefault(month, {"borrowed": 0, "returned": 0, "late": 0})

    # Iterasi pinjaman untuk mengisi bucket pinjam, kembali, dan terlambat.
    for loan in loans:
        # Bulan pinjam berdasarkan checked_out_at waktu lokal.
        borrow_month = timezone.localtime(loan.checked_out_at).strftime("%Y-%m")
        bucket(borrow_month)["borrowed"] += 1
        # Kembali dihitung pada bulan returned_at; keterlambatan melekat ke bulan pinjam.
        if loan.returned_at:
            returned_local = timezone.localtime(loan.returned_at)
            bucket(returned_local.strftime("%Y-%m"))["returned"] += 1
            late = returned_local.date() > loan.due_at
        else:
            # Pinjaman terbuka terlambat bila due_at sudah lewat hari ini.
            late = loan.due_at < today
        if late:
            bucket(borrow_month)["late"] += 1
    # Susun baris terurut bulan menaik.
    rows = [
        [month, months[month]["borrowed"], months[month]["returned"], months[month]["late"]]
        for month in sorted(months)
    ]
    # Kembalikan spesifikasi laporan (mendukung filter tanggal).
    return ReportSpec(
        "sirkulasi_bulanan",
        _("Rekap Sirkulasi Bulanan"),
        [_("Bulan"), _("Jumlah Pinjam"), _("Jumlah Kembali"), _("Terlambat")],
        rows,
        summary=[_("Total bulan: %(count)s") % {"count": len(rows)}],
        date_filter=True,
    )


# Laporan anggota aktif: anggota berstatus aktif yang masih punya pinjaman terbuka.
def _anggota_aktif() -> ReportSpec:
    # Tanggal lokal hari ini untuk menghitung pinjaman terlambat.
    today = timezone.localdate()
    # Filter anggota aktif, annotate jumlah pinjaman terbuka & terlambat, hanya yang > 0.
    patrons = (
        Patron.objects.filter(is_active=True)
        .annotate(
            open_loans=Count("loans", filter=Q(loans__returned_at__isnull=True)),
            overdue_loans=Count(
                "loans",
                filter=Q(loans__returned_at__isnull=True, loans__due_at__lt=today),
            ),
        )
        .filter(open_loans__gt=0)
        .order_by("member_no")
    )
    # Susun baris laporan per anggota.
    rows = [
        [
            patron.member_no,
            patron.full_name,
            patron.get_category_display(),
            patron.open_loans,  # pyright: ignore[reportAttributeAccessIssue]
            patron.overdue_loans,  # pyright: ignore[reportAttributeAccessIssue]
        ]
        for patron in patrons
    ]
    # Kembalikan spesifikasi laporan anggota aktif.
    return ReportSpec(
        "anggota_aktif",
        _("Anggota Aktif"),
        [
            _("Nomor Anggota"),
            _("Nama"),
            _("Kategori"),
            _("Pinjaman Aktif"),
            _("Terlambat"),
        ],
        rows,
        summary=[
            _("Anggota aktif dengan pinjaman: %(count)s") % {"count": len(rows)}
        ],
    )


# Router laporan: validasi slug lalu delegasi ke fungsi pembuat laporan yang sesuai.
def get_report(slug: str, params) -> ReportSpec:
    # Slug tidak dikenal -> KeyError (dipetakan ke 404 di view).
    if slug not in REPORT_TITLES:
        raise KeyError(slug)
    # Pilih generator laporan berdasarkan slug.
    if slug == "koleksi":
        return _koleksi()
    if slug == "koleksi_lokasi":
        return _koleksi_lokasi()
    if slug == "sirkulasi":
        return _sirkulasi(params)
    if slug == "sirkulasi_bulanan":
        return _sirkulasi_bulanan(params)
    if slug == "keterlambatan":
        return _keterlambatan()
    if slug == "denda":
        return _denda()
    if slug == "anggota":
        return _anggota()
    if slug == "anggota_aktif":
        return _anggota_aktif()
    # Sisa slug yang valid adalah "populer".
    return _populer(params)


# Cek apakah jadwal laporan sudah jatuh tempo pada waktu acuan `now`.
def _is_schedule_due(schedule: ReportSchedule, now: datetime) -> bool:
    # Belum pernah berjalan -> selalu jatuh tempo.
    if schedule.last_run_at is None:
        return True
    # Konversi waktu acuan dan waktu terakhir ke zona waktu lokal.
    local_now = timezone.localtime(now)
    last_local = timezone.localtime(schedule.last_run_at)
    # Harian: jalan lagi bila tanggal lokal sudah berganti.
    if schedule.frequency == ReportSchedule.Frequency.DAILY:
        return last_local.date() < local_now.date()
    # Mingguan: jalan lagi setelah >= 7 hari sejak eksekusi terakhir.
    if schedule.frequency == ReportSchedule.Frequency.WEEKLY:
        return (now - schedule.last_run_at) >= timedelta(days=7)
    # Bulanan: jalan lagi bila bulan/tahun lokal sudah berbeda.
    if schedule.frequency == ReportSchedule.Frequency.MONTHLY:
        return (last_local.year, last_local.month) != (local_now.year, local_now.month)
    # Frekuensi tak dikenal -> tidak dianggap jatuh tempo.
    return False


# Tentukan folder penyimpanan file ekspor (override setting atau BASE_DIR/exports).
def _export_dir() -> Path:
    configured = getattr(settings, "REPORT_EXPORT_DIR", None)
    if configured:
        return Path(configured)
    return Path(settings.BASE_DIR) / "exports"


# Jalankan semua jadwal laporan aktif yang jatuh tempo; error per jadwal tidak menghentikan batch.
def run_scheduled_exports(now: datetime | None = None) -> dict:
    # Gunakan waktu sekarang bila waktu acuan tidak diberikan.
    now = now or timezone.now()
    # Statistik hasil eksekusi batch.
    stats = {"generated": 0, "emailed": 0, "skipped": 0, "failed": 0}
    # Pastikan folder tujuan ada (dibuat otomatis bila belum ada).
    export_dir = _export_dir()
    export_dir.mkdir(parents=True, exist_ok=True)
    # Iterasi jadwal aktif yang terurut.
    for schedule in ReportSchedule.objects.filter(is_active=True).order_by("name", "id"):
        # Lewati jadwal yang belum jatuh tempo.
        if not _is_schedule_due(schedule, now):
            stats["skipped"] += 1
            continue
        try:
            # Bangun laporan tanpa filter tanggal.
            spec = get_report(schedule.report_slug, {})
            # Pilih format ekspor sesuai jadwal.
            if schedule.export_format == ReportSchedule.ExportFormat.PDF:
                content = export_pdf(spec).getvalue()
                extension = "pdf"
                content_type = "application/pdf"
            else:
                content = export_xlsx(spec).getvalue()
                extension = "xlsx"
                content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            # Nama file unik memuat slug, id jadwal, dan timestamp lokal.
            filename = (
                f"laporan-{schedule.report_slug}-{schedule.pk}-"
                f"{timezone.localtime(now):%Y%m%d-%H%M%S}.{extension}"
            )
            # Tulis file ekspor ke folder tujuan.
            (export_dir / filename).write_bytes(content)
            stats["generated"] += 1
            # Kirim email hanya bila ada penerima.
            recipients = schedule.email_list
            if recipients:
                # EmailMessage dipakai karena send_mail tidak mendukung lampiran biner.
                email_message = EmailMessage(
                    subject=_("[LibSys] Laporan terjadwal: %(name)s") % {"name": schedule.name},
                    body=_(
                        "Terlampir laporan %(title)s yang dijadwalkan secara %(frequency)s."
                    )
                    % {
                        "title": spec.title,
                        "frequency": schedule.get_frequency_display().lower(),
                    },
                    from_email=settings.DEFAULT_FROM_EMAIL,
                    to=recipients,
                )
                # Lampirkan file hasil ekspor sesuai format & content-type.
                email_message.attach(filename, content, content_type)
                # Kirim email ke semua penerima.
                email_message.send()
                stats["emailed"] += 1
            # Tandai waktu eksekusi terakhir setelah sukses.
            schedule.last_run_at = now
            schedule.save(update_fields=["last_run_at", "updated_at"])
        except Exception:
            # Catat kegagalan jadwal ini dan lanjut ke jadwal berikutnya.
            logger.exception("Gagal menjalankan jadwal laporan %s", schedule.pk)
            stats["failed"] += 1
    return stats

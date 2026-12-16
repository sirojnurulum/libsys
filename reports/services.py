from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from django.db.models import Count, Q
from django.utils import timezone

from catalog.models import BibliographicRecord, Item
from circulation.models import Fine, Loan
from patrons.models import Patron


@dataclass
class ReportSpec:
    slug: str
    title: str
    headers: list[str]
    rows: list[list] = field(default_factory=list)
    summary: list[str] = field(default_factory=list)
    date_filter: bool = False


REPORT_TITLES = {
    "koleksi": "Laporan Koleksi",
    "sirkulasi": "Laporan Sirkulasi",
    "keterlambatan": "Laporan Keterlambatan",
    "denda": "Laporan Denda",
    "anggota": "Laporan Anggota",
    "populer": "Buku Populer",
}


def _rupiah(cents: int) -> str:
    return f"Rp {int(cents or 0) // 100:,}".replace(",", ".")


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("Tanggal tidak valid (gunakan format YYYY-MM-DD).") from exc


def _local_bounds(start: date | None, end: date | None):
    tz = timezone.get_current_timezone()
    start_dt = timezone.make_aware(datetime.combine(start, time.min), tz) if start else None
    end_dt = (
        timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min), tz)
        if end
        else None
    )
    return start_dt, end_dt


def _koleksi() -> ReportSpec:
    records = BibliographicRecord.objects.annotate(
        total_items=Count("items"),
        available_items=Count("items", filter=Q(items__status=Item.Status.AVAILABLE)),
    ).order_by("title", "id")
    rows = [
        [r.title, r.author or "-", r.publication_year or "-", r.total_items, r.available_items]
        for r in records
    ]
    return ReportSpec(
        "koleksi",
        "Laporan Koleksi",
        ["Judul", "Pengarang", "Tahun", "Total Eksemplar", "Tersedia"],
        rows,
        summary=[f"Total judul: {records.count()}"],
    )


def _sirkulasi(params) -> ReportSpec:
    start = _parse_date(params.get("start"))
    end = _parse_date(params.get("end"))
    start_dt, end_dt = _local_bounds(start, end)
    loans = Loan.objects.select_related("item__bib", "patron").order_by("-checked_out_at", "-id")
    if start_dt:
        loans = loans.filter(checked_out_at__gte=start_dt)
    if end_dt:
        loans = loans.filter(checked_out_at__lt=end_dt)
    rows = []
    for loan in loans:
        checked = timezone.localtime(loan.checked_out_at).date().isoformat()
        returned = (
            timezone.localtime(loan.returned_at).date().isoformat()
            if loan.returned_at
            else "-"
        )
        patron_name = loan.patron.full_name if loan.patron else "-"
        rows.append(
            [checked, loan.item.bib.title, loan.item.barcode, patron_name, loan.due_at, returned]
        )
    return ReportSpec(
        "sirkulasi",
        "Laporan Sirkulasi",
        ["Tanggal Pinjam", "Judul", "Barcode", "Anggota", "Jatuh Tempo", "Tanggal Kembali"],
        rows,
        summary=[f"Total transaksi: {len(rows)}"],
        date_filter=True,
    )


def _keterlambatan() -> ReportSpec:
    today = timezone.localdate()
    loans = (
        Loan.objects.filter(returned_at__isnull=True, due_at__lt=today)
        .select_related("item__bib", "patron")
        .order_by("due_at", "id")
    )
    rows = []
    for loan in loans:
        patron_name = loan.patron.full_name if loan.patron else "-"
        member_no = loan.patron.member_no if loan.patron else "-"
        rows.append(
            [
                loan.item.bib.title,
                loan.item.barcode,
                patron_name,
                member_no,
                loan.due_at,
                (today - loan.due_at).days,
            ]
        )
    return ReportSpec(
        "keterlambatan",
        "Laporan Keterlambatan",
        ["Judul", "Barcode", "Anggota", "Nomor Anggota", "Jatuh Tempo", "Hari Terlambat"],
        rows,
        summary=[f"Jumlah pinjaman terlambat: {len(rows)}"],
    )


def _denda() -> ReportSpec:
    fines = Fine.objects.select_related("patron").order_by("-assessed_at", "-id")
    rows = []
    outstanding = 0
    for fine in fines:
        if fine.paid_at is None:
            outstanding += fine.amount_cents
        rows.append(
            [
                timezone.localtime(fine.assessed_at).date().isoformat(),
                fine.patron.full_name if fine.patron else "-",
                fine.patron.member_no if fine.patron else "-",
                fine.get_reason_display(),
                _rupiah(fine.amount_cents),
                "Lunas" if fine.paid_at else "Belum lunas",
            ]
        )
    return ReportSpec(
        "denda",
        "Laporan Denda",
        ["Tanggal", "Anggota", "Nomor Anggota", "Alasan", "Nominal", "Status"],
        rows,
        summary=[f"Total denda belum lunas: {_rupiah(outstanding)}"],
    )


def _anggota() -> ReportSpec:
    patrons = Patron.objects.order_by("member_no")
    rows = [
        [
            p.member_no,
            p.full_name,
            p.get_category_display(),
            p.membership_expires_at,
            "Aktif" if p.is_active else "Nonaktif",
            "Ya" if p.history_retention_opt_in else "Tidak",
        ]
        for p in patrons
    ]
    return ReportSpec(
        "anggota",
        "Laporan Anggota",
        ["Nomor Anggota", "Nama", "Kategori", "Masa Berlaku", "Status", "Simpan Riwayat"],
        rows,
        summary=[f"Total anggota: {len(rows)}"],
    )


def _populer(params) -> ReportSpec:
    start = _parse_date(params.get("start"))
    end = _parse_date(params.get("end"))
    start_dt, end_dt = _local_bounds(start, end)
    loans = Loan.objects.all()
    if start_dt:
        loans = loans.filter(checked_out_at__gte=start_dt)
    if end_dt:
        loans = loans.filter(checked_out_at__lt=end_dt)
    rows_qs = (
        loans.values("item__bib_id", "item__bib__title", "item__bib__author")
        .annotate(borrowed=Count("id"))
        .order_by("-borrowed", "item__bib__title")
    )
    rows = [[r["item__bib__title"], r["item__bib__author"] or "-", r["borrowed"]] for r in rows_qs]
    return ReportSpec(
        "populer",
        "Buku Populer",
        ["Judul", "Pengarang", "Jumlah Pinjam"],
        rows,
        summary=[f"Jumlah judul dipinjam: {len(rows)}"],
        date_filter=True,
    )


def get_report(slug: str, params) -> ReportSpec:
    if slug not in REPORT_TITLES:
        raise KeyError(slug)
    if slug == "koleksi":
        return _koleksi()
    if slug == "sirkulasi":
        return _sirkulasi(params)
    if slug == "keterlambatan":
        return _keterlambatan()
    if slug == "denda":
        return _denda()
    if slug == "anggota":
        return _anggota()
    return _populer(params)

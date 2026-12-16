# Import dataclass/field untuk struktur hasil laporan (ReportSpec).
from dataclasses import dataclass, field

# Import date/datetime/time/timedelta untuk parsing dan batas tanggal laporan.
from datetime import date, datetime, time, timedelta

# Import agregasi Django Count/Q untuk query laporan.
from django.db.models import Count, Q

# Import timezone untuk batas lokal hari/bulan.
from django.utils import timezone

# Import model katalog untuk laporan koleksi.
from catalog.models import BibliographicRecord, Item

# Import model sirkulasi untuk laporan sirkulasi/keterlambatan/denda/populer.
from circulation.models import Fine, Loan

# Import model anggota untuk laporan anggota.
from patrons.models import Patron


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
    "koleksi": "Laporan Koleksi",
    "sirkulasi": "Laporan Sirkulasi",
    "keterlambatan": "Laporan Keterlambatan",
    "denda": "Laporan Denda",
    "anggota": "Laporan Anggota",
    "populer": "Buku Populer",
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
        raise ValueError("Tanggal tidak valid (gunakan format YYYY-MM-DD).") from exc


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
        [r.title, r.author or "-", r.publication_year or "-", r.total_items, r.available_items]
        for r in records
    ]
    # Kembalikan spesifikasi laporan koleksi.
    return ReportSpec(
        "koleksi",
        "Laporan Koleksi",
        ["Judul", "Pengarang", "Tahun", "Total Eksemplar", "Tersedia"],
        rows,
        summary=[f"Total judul: {records.count()}"],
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
        "Laporan Sirkulasi",
        ["Tanggal Pinjam", "Judul", "Barcode", "Anggota", "Jatuh Tempo", "Tanggal Kembali"],
        rows,
        summary=[f"Total transaksi: {len(rows)}"],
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
        "Laporan Keterlambatan",
        ["Judul", "Barcode", "Anggota", "Nomor Anggota", "Jatuh Tempo", "Hari Terlambat"],
        rows,
        summary=[f"Jumlah pinjaman terlambat: {len(rows)}"],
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
                "Lunas" if fine.paid_at else "Belum lunas",
            ]
        )
    # Kembalikan spesifikasi laporan denda.
    return ReportSpec(
        "denda",
        "Laporan Denda",
        ["Tanggal", "Anggota", "Nomor Anggota", "Alasan", "Nominal", "Status"],
        rows,
        summary=[f"Total denda belum lunas: {_rupiah(outstanding)}"],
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
            "Aktif" if p.is_active else "Nonaktif",
            "Ya" if p.history_retention_opt_in else "Tidak",
        ]
        for p in patrons
    ]
    # Kembalikan spesifikasi laporan anggota.
    return ReportSpec(
        "anggota",
        "Laporan Anggota",
        ["Nomor Anggota", "Nama", "Kategori", "Masa Berlaku", "Status", "Simpan Riwayat"],
        rows,
        summary=[f"Total anggota: {len(rows)}"],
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
        "Buku Populer",
        ["Judul", "Pengarang", "Jumlah Pinjam"],
        rows,
        summary=[f"Jumlah judul dipinjam: {len(rows)}"],
        date_filter=True,
    )


# Router laporan: validasi slug lalu delegasi ke fungsi pembuat laporan yang sesuai.
def get_report(slug: str, params) -> ReportSpec:
    # Slug tidak dikenal -> KeyError (dipetakan ke 404 di view).
    if slug not in REPORT_TITLES:
        raise KeyError(slug)
    # Pilih generator laporan berdasarkan slug.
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
    # Sisa slug yang valid adalah "populer".
    return _populer(params)

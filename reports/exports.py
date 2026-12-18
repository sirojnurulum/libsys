# Import BytesIO sebagai buffer file hasil ekspor di memori.
from io import BytesIO

# Import escape untuk meng-escape karakter XML/HTML di PDF reportlab.
from xml.sax.saxutils import escape

from django.utils.translation import gettext as _

# Import komponen pembuat workbook Excel (openpyxl).
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

# Import komponen pembuat PDF (reportlab).
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

# Import sanitizer sel Excel dari core agar aman dari formula injection.
from core.excel import safe_excel_cell


# Ekspor ReportSpec ke workbook XLSX di buffer BytesIO (posisi di awal).
def export_xlsx(spec) -> BytesIO:
    # Buat workbook baru dan pakai sheet aktif.
    wb = Workbook()
    ws = wb.active
    # Workbook baru selalu punya sheet aktif; pastikan ke pemeriksa tipe.
    assert ws is not None
    # Nama sheet laporan.
    ws.title = "Laporan"
    # Baris pertama: header kolom.
    ws.append(spec.headers)
    # Tebalkan semua sel header.
    for cell in ws[1]:
        cell.font = Font(bold=True)
    # Tambahkan tiap baris data dengan sel yang sudah disanitasi.
    for row in spec.rows:
        ws.append([safe_excel_cell(value) for value in row])
    # Hitung lebar kolom optimal (maks panjang teks + 2, dibatasi 60).
    for column_cells in ws.columns:
        max_len = max((len(str(c.value)) if c.value is not None else 0) for c in column_cells)
        # Kolom sel pertama harus punya indeks numerik sebelum dihitung lebarnya.
        col_idx = column_cells[0].column
        assert col_idx is not None
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len + 2, 60)
    # Simpan workbook ke buffer memori.
    buffer = BytesIO()
    wb.save(buffer)
    # Kembalikan posisi baca ke awal.
    buffer.seek(0)
    return buffer


# Ekspor ReportSpec ke dokumen PDF landscape A4 di buffer BytesIO (posisi di awal).
def export_pdf(spec) -> BytesIO:
    # Siapkan buffer output PDF.
    buffer = BytesIO()
    # Ambil style bawaan reportlab dan tambah style "Small" untuk isi tabel.
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Small", parent=styles["Normal"], fontSize=8, leading=10))
    # Dokumen PDF halaman A4 landscape dengan judul metadata.
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), title=spec.title)
    # Elemen pertama: judul laporan (di-escape agar aman) + spacer.
    elements = [Paragraph(escape(spec.title), styles["Title"]), Spacer(1, 8)]
    # Tambahkan tiap baris ringkasan sebagai paragraf.
    for line in spec.summary:
        elements.append(Paragraph(escape(str(line)), styles["Normal"]))
    # Spacer sebelum tabel.
    elements.append(Spacer(1, 12))
    # Baris header tabel (tebal, style Small).
    table_data: list[list[Paragraph | str]] = [
        [Paragraph(f"<b>{escape(str(h))}</b>", styles["Small"]) for h in spec.headers]
    ]
    # Isi baris tabel dari spec.rows.
    if spec.rows:
        for row in spec.rows:
            table_data.append([Paragraph(escape(str(cell)), styles["Small"]) for cell in row])
    # Jika tidak ada data -> satu baris placeholder "Tidak ada data".
    else:
        table_data.append(
            [Paragraph(_("Tidak ada data"), styles["Small"])] + [""] * (len(spec.headers) - 1)
        )
    # Buat table; baris header diulang di setiap halaman (repeatRows=1).
    table = Table(table_data, repeatRows=1)
    # Atur gaya tabel: warna header, grid, padding, alignment atas.
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e5e7eb")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    # Masukkan tabel ke daftar elemen.
    elements.append(table)
    # Build dokumen PDF ke buffer.
    doc.build(elements)
    # Kembalikan posisi baca ke awal.
    buffer.seek(0)
    return buffer

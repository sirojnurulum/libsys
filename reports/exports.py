from io import BytesIO
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from core.excel import safe_excel_cell


def export_xlsx(spec) -> BytesIO:
    wb = Workbook()
    ws = wb.active
    ws.title = "Laporan"
    ws.append(spec.headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in spec.rows:
        ws.append([safe_excel_cell(value) for value in row])
    for column_cells in ws.columns:
        max_len = max((len(str(c.value)) if c.value is not None else 0) for c in column_cells)
        ws.column_dimensions[get_column_letter(column_cells[0].column)].width = min(max_len + 2, 60)
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)
    return buffer


def export_pdf(spec) -> BytesIO:
    buffer = BytesIO()
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="Small", parent=styles["Normal"], fontSize=8, leading=10))
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), title=spec.title)
    elements = [Paragraph(escape(spec.title), styles["Title"]), Spacer(1, 8)]
    for line in spec.summary:
        elements.append(Paragraph(escape(str(line)), styles["Normal"]))
    elements.append(Spacer(1, 12))
    table_data = [[Paragraph(f"<b>{escape(str(h))}</b>", styles["Small"]) for h in spec.headers]]
    if spec.rows:
        for row in spec.rows:
            table_data.append([Paragraph(escape(str(cell)), styles["Small"]) for cell in row])
    else:
        table_data.append(
            [Paragraph("Tidak ada data", styles["Small"])] + [""] * (len(spec.headers) - 1)
        )
    table = Table(table_data, repeatRows=1)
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
    elements.append(table)
    doc.build(elements)
    buffer.seek(0)
    return buffer

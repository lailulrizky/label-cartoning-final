"""Pembuat file laporan (CSV & Excel A4). Tanpa ketergantungan Qt, jadi bisa diuji terpisah."""
import csv
from datetime import datetime
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

CSV_DELIMITER = ";"  # Excel dengan pengaturan regional Indonesia memakai titik koma

SUMMARY_HEADERS = [
    "Tanggal", "Shift", "Line", "Produk", "Total Palet", "Total Karton",
    "Palet OK", "Karton OK", "Palet HOLD", "Karton HOLD", "Palet Lanjutan",
]

DETAIL_EXPORT_HEADERS = [
    "Tanggal Produksi", "Shift", "Line", "Group", "Batch", "Nomor Palet", "Karton Awal",
    "Karton Akhir", "Jumlah Karton", "Rincian Shift", "Produk", "Kode Produksi", "Exp Date", "Operator",
    "Status", "Catatan Status", "Jumlah Cetak", "Dibuat", "Diubah Oleh", "Diubah Pada",
]


def _format_date_str(value):
    """Normalisasi format tanggal ke DD-MM-YYYY."""
    if not value:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%d-%m-%Y")
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d/%m/%Y", "%d-%m-%Y"):
        try:
            return datetime.strptime(text[:10], fmt).strftime("%d-%m-%Y")
        except ValueError:
            continue
    return text


def summary_values(s):
    """Satu baris ringkasan per shift."""
    day = _format_date_str(s["production_date"])
    return [
        day,
        s["shift"],
        s["line_name"],
        s["product_name"],
        s["pallets"],
        s["cartons"],
        s["pallets"] - s["hold_pallets"],
        s["cartons"] - s["hold_cartons"],
        s["hold_pallets"],
        s["hold_cartons"],
        s.get("continued_pallets") or 0,
    ]


def detail_values(r):
    """Satu baris riwayat per palet."""
    return [
        _format_date_str(r.get("production_date_display")),
        r.get("shift_text") or r["shift"],
        r["line_name"],
        r.get("group_text") or r["group_name"],
        r.get("batch_no") or 1,
        r["pallet_number"],
        r["carton_start"],
        r["carton_end"],
        r["carton_quantity"],
        r.get("breakdown_text") or "",
        r["product_name"],
        r["production_code"],
        _format_date_str(r.get("exp_date")),
        r.get("operator_text") or r["operator"],
        r["status"],
        r.get("note_text") or r["status_note"] or "",
        r["printed_count"],
        r["created_at"] or "",
        r["updated_by"] or "",
        r["updated_at"] or "",
    ]


def csv_safe(value):
    """Cegah formula injection di Excel tanpa merusak nilai numerik."""
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def write_csv(path, headers, rows, include_excel_sep=True):
    """Tulis file CSV UTF-8 + BOM dengan pemisah ';'."""
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        if include_excel_sep:
            fh.write(f"sep={CSV_DELIMITER}\r\n")
        writer = csv.writer(
            fh,
            delimiter=CSV_DELIMITER,
            lineterminator="\r\n",
            quoting=csv.QUOTE_MINIMAL,
        )
        writer.writerow(headers)
        for row in rows:
            writer.writerow([csv_safe(v) for v in row])


def write_xlsx_a4(
    path,
    headers,
    rows,
    title="LAPORAN PRODUKSI",
    subtitle="",
    sheet_name="Laporan",
    landscape=True,
):
    """Membuat file Excel (.xlsx) yang sudah dikonfigurasi penuh untuk kertas A4."""
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name[:31]

    font_title = Font(name="Calibri", size=14, bold=True, color="1F4E78")
    font_subtitle = Font(name="Calibri", size=9, italic=True, color="595959")
    font_header = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
    font_data = Font(name="Calibri", size=9.5, color="000000")

    fill_header = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
    fill_zebra = PatternFill(start_color="F4F7FA", end_color="F4F7FA", fill_type="solid")
    fill_ok = PatternFill(start_color="E2EFDA", end_color="E2EFDA", fill_type="solid")
    fill_hold = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")

    thin_side = Side(style="thin", color="BFBFBF")
    med_bottom = Side(style="medium", color="1F4E78")
    border_data = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)
    border_header = Border(left=thin_side, right=thin_side, top=thin_side, bottom=med_bottom)

    total_cols = len(headers)
    last_col_letter = get_column_letter(total_cols)

    ws.merge_cells(f"A1:{last_col_letter}1")
    ws["A1"] = title
    ws["A1"].font = font_title
    ws["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[1].height = 24

    ws.merge_cells(f"A2:{last_col_letter}2")
    info_cetak = f"Dicetak pada: {datetime.now().strftime('%d-%m-%Y %H:%M')}"
    ws["A2"] = f"{subtitle}  |  {info_cetak}" if subtitle else info_cetak
    ws["A2"].font = font_subtitle
    ws["A2"].alignment = Alignment(horizontal="left", vertical="center")
    ws.row_dimensions[2].height = 16

    header_row_idx = 4
    ws.row_dimensions[header_row_idx].height = 26
    for col_idx, text in enumerate(headers, start=1):
        cell = ws.cell(row=header_row_idx, column=col_idx, value=text)
        cell.font = font_header
        cell.fill = fill_header
        cell.border = border_header
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    center_cols = {"Tanggal", "Tanggal Produksi", "Shift", "Line", "Group", "Exp Date", "Status"}
    status_col_idx = headers.index("Status") + 1 if "Status" in headers else None

    for offset, row in enumerate(rows):
        row_idx = header_row_idx + 1 + offset
        cleaned = ["" if v is None else v for v in row]
        ws.row_dimensions[row_idx].height = 20

        for col_idx, val in enumerate(cleaned, start=1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            if isinstance(val, str) and val[:1] in ("=", "+", "-", "@"):
                cell.data_type = "s"  # tampilkan apa adanya; jangan dijalankan Excel sebagai rumus
            cell.font = font_data
            cell.border = border_data

            if offset % 2 == 1:
                cell.fill = fill_zebra

            if col_idx == status_col_idx:
                status_str = str(val).strip().upper()
                if status_str == "OK":
                    cell.fill = fill_ok
                    cell.font = Font(name="Calibri", size=9.5, bold=True, color="375623")
                elif status_str == "HOLD":
                    cell.fill = fill_hold
                    cell.font = Font(name="Calibri", size=9.5, bold=True, color="C00000")

            col_name = headers[col_idx - 1]
            if isinstance(val, int):
                cell.number_format = "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif isinstance(val, float):
                cell.number_format = "#,##0.00"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col_name in center_cols:
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)

    for col_idx, header in enumerate(headers, start=1):
        col_letter = get_column_letter(col_idx)
        max_len = len(str(header))
        for r_idx in range(header_row_idx + 1, header_row_idx + 1 + len(rows)):
            val = ws.cell(row=r_idx, column=col_idx).value
            if val is not None:
                max_len = max(max_len, len(str(val)))
        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 10), 34)

    ws.views.sheetView[0].showGridLines = True
    ws.freeze_panes = f"A{header_row_idx + 1}"
    ws.auto_filter.ref = f"A{header_row_idx}:{last_col_letter}{header_row_idx + len(rows)}"

    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE if landscape else ws.ORIENTATION_PORTRAIT

    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    ws.page_margins.left = 0.35
    ws.page_margins.right = 0.35
    ws.page_margins.top = 0.45
    ws.page_margins.bottom = 0.45
    ws.page_margins.header = 0.2
    ws.page_margins.footer = 0.2

    ws.print_title_rows = f"1:{header_row_idx}"

    ws.oddFooter.right.text = "Halaman &P dari &N"
    ws.oddFooter.right.size = 8
    ws.oddFooter.right.color = "595959"

    wb.save(path)
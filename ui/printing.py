from PySide6.QtCore import QMarginsF, QPointF, QRect, Qt, QRectF
from PySide6.QtGui import QPageLayout, QPageSize, QPen, QImage, QPainter
from PySide6.QtPrintSupport import QPrintDialog, QPrinter

from core.label_renderer import draw_label
from database import label_record


from core.print_queue import (
    begin_print_job,
    complete_print_job,
    fail_print_job,
)


# Layout lembar A4: 2 kolom x 4 baris.
PAPER_MARGIN_MM = 5.0       # Margin halaman yang diminta ke driver printer.
SAFETY_INSET_MM = 2.0       # Tambahan jarak aman dari area cetak yang dilaporkan driver.
CUT_GAP_MM = 1.0            # Celah antarlabel untuk garis potong.
TARGET_LABEL_W_MM = 95.0
TARGET_LABEL_H_MM = 70.0
COLUMNS = 2
ROWS = 4
LABELS_PER_PAGE = COLUMNS * ROWS

def _configure_a4_printer(printer: QPrinter) -> None:
    printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    printer.setPageOrientation(QPageLayout.Orientation.Portrait)
    printer.setFullPage(False)


def preview_and_print_job_items(parent, items: list[dict], header: dict, paint_page_fn) -> bool:
    """Menampilkan preview A4 terlebih dahulu sebelum mencetak.

    Mengembalikan True jika user menekan Print pada dialog preview dan proses
    menggambar ke QPrinter selesai tanpa error; False jika dibatalkan.
    """
    if not items:
        return False

    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    _configure_a4_printer(printer)

    accepted = {"printed": False}

    def _on_paint_requested(target_printer: QPrinter) -> None:
        _configure_a4_printer(target_printer)
        paint_page_fn(target_printer, items, header)
        accepted["printed"] = True

    accepted["printed"] = False
    preview = QPrintPreviewDialog(printer, parent)
    preview.setWindowTitle("Preview Cetak Antrean — Kertas A4 (2×4)")
    preview.resize(900, 700)
    preview.paintRequested.connect(_on_paint_requested)
    preview.exec()

    return accepted["printed"]

def paint_job_items(printer, items, header):
    """
    Cetak seluruh item beserta jumlah `copies`-nya ke lembar A4
    dalam satu sesi QPainter agar slot 2x4 berlanjut antar-item.
    """
    if not items:
        raise ValueError("Tidak ada item pada print job.")

    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError(
            "Printer tidak dapat dimulai. Periksa koneksi/driver printer."
        )

    layout = _calculate_sheet_layout(printer)
    label_w = layout["label_w"]
    label_h = layout["label_h"]
    start_x = layout["start_x"]
    start_y = layout["start_y"]
    gap_x = layout["gap_x"]
    gap_y = layout["gap_y"]

    total_labels = sum(max(0, int(item["copies"])) for item in items)
    if total_labels < 1:
        painter.end()
        raise ValueError("Total salinan label pada job minimal 1.")

    drawn_count = 0
    try:
        for item in items:
            copies = int(item["copies"])
            if copies < 1:
                raise ValueError("Jumlah label pada item minimal 1.")

            record = label_record(item["data"])
            for _ in range(copies):
                if drawn_count > 0 and drawn_count % LABELS_PER_PAGE == 0:
                    if not printer.newPage():
                        raise RuntimeError(
                            "Printer gagal membuat halaman A4 berikutnya."
                        )

                slot = drawn_count % LABELS_PER_PAGE
                row = slot // COLUMNS
                col = slot % COLUMNS

                x = start_x + col * (label_w + gap_x)
                y = start_y + row * (label_h + gap_y)
                area = QRect(
                    round(x),
                    round(y),
                    round(label_w),
                    round(label_h),
                )
                painter.save()
                draw_label(painter, record, area, header)
                painter.restore()

                drawn_count += 1
                if slot == LABELS_PER_PAGE - 1 or drawn_count == total_labels:
                    _draw_cut_lines(painter, layout)
    finally:
        painter.end()


def run_queued_print_job(parent, header, printer=None):
    """
    Mengambil antrean aktif menjadi job SPOOLING, mencetaknya,
    lalu menandai SUBMITTED atau mengembalikan ke antrean (FAILED) jika gagal.
    """
    job = begin_print_job()
    if not job:
        return {"status": "EMPTY", "job_id": None}

    job_id = job["job_id"]
    selected_printer = printer or ask_printer(parent)
    if selected_printer is None:
        # Jika user membatalkan dialog printer, kembalikan item ke antrean.
        fail_print_job(job_id, "Pencetakan dibatalkan pada dialog printer.")
        return {"status": "CANCELLED", "job_id": job_id}

    try:
        paint_job_items(selected_printer, job["items"], header)
    except Exception as exc:
        fail_print_job(job_id, str(exc))
        raise
    
    complete_print_job(job_id)
    return {
        "status": "SUBMITTED",
        "job_id": job_id,
        "items": len(job["items"]),
        "items_detail": job["items"],
    }


def _mm_to_px(mm, dpi):
    """Konversi mm ke device pixel berdasarkan resolusi printer."""
    return mm * dpi / 25.4


def ask_printer(parent):
    """Dialog printer dengan kertas A4 portrait dan margin kerja 5 mm."""
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    printer.setPageOrientation(QPageLayout.Orientation.Portrait)
    printer.setPageMargins(
        QMarginsF(
            PAPER_MARGIN_MM,
            PAPER_MARGIN_MM,
            PAPER_MARGIN_MM,
            PAPER_MARGIN_MM,
        ),
        QPageLayout.Unit.Millimeter,
    )
    # False: koordinat halaman mengikuti area halaman yang dapat dicetak,
    # bukan seluruh lembar fisik yang mungkin tidak terjangkau print head.
    printer.setFullPage(False)

    dialog = QPrintDialog(printer, parent)
    if dialog.exec() != QPrintDialog.DialogCode.Accepted:
        return None

    # Kunci kembali format lembar agar dialog/driver tidak mengubah grid 2 x 4.
    printer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    printer.setPageOrientation(QPageLayout.Orientation.Portrait)
    printer.setPageMargins(
        QMarginsF(
            PAPER_MARGIN_MM,
            PAPER_MARGIN_MM,
            PAPER_MARGIN_MM,
            PAPER_MARGIN_MM,
        ),
        QPageLayout.Unit.Millimeter,
    )
    printer.setFullPage(False)

    # Salinan dikelola aplikasi, bukan digandakan lagi oleh driver.
    printer.setCopyCount(1)
    return printer

def draw_a4_grid_2x4(
    printer: QPrinter,
    label_images: list[QImage],
    outer_margin_mm: float = 8.0,
    gap_mm: float = 4.0,
) -> None:
    cols, rows = 2, 4
    per_page = cols * rows

    with QPainter(printer) as painter:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        # Area aktif di dalam QPrinter (mengikuti mode setFullPage saat ini)
        page_rect = QRectF(painter.viewport())

        # Konversi margin & gap (mm) ke satuan koordinat QPainter aktif
        dpi_x = printer.logicalDpiX() or 96
        dpi_y = printer.logicalDpiY() or 96
        mm_to_px_x = dpi_x / 25.4
        mm_to_px_y = dpi_y / 25.4

        mx = outer_margin_mm * mm_to_px_x
        my = outer_margin_mm * mm_to_px_y
        gx = gap_mm * mm_to_px_x
        gy = gap_mm * mm_to_px_y

        usable_w = page_rect.width() - 2 * mx - (cols - 1) * gx
        usable_h = page_rect.height() - 2 * my - (rows - 1) * gy

        cell_w = usable_w / cols
        cell_h = usable_h / rows

        total_pages = max(1, (len(label_images) + per_page - 1) // per_page)

        for page_idx in range(total_pages):
            if page_idx > 0:
                printer.newPage()

            for slot in range(per_page):
                img_idx = page_idx * per_page + slot
                if img_idx >= len(label_images):
                    break

                img = label_images[img_idx]
                if img.isNull():
                    continue

                r = slot // cols
                c = slot % cols

                cell_rect = QRectF(
                    page_rect.left() + mx + c * (cell_w + gx),
                    page_rect.top() + my + r * (cell_h + gy),
                    cell_w,
                    cell_h,
                )

                # Pusatkan gambar label di dalam tiap sel dengan menjaga rasio aspek
                scaled = img.scaled(
                    int(cell_rect.width()),
                    int(cell_rect.height()),
                    aspectRatioMode=Qt.AspectRatioMode.KeepAspectRatio,
                    transformationMode=Qt.TransformationMode.SmoothTransformation,
                )
                draw_x = cell_rect.left() + (cell_rect.width() - scaled.width()) / 2.0
                draw_y = cell_rect.top() + (cell_rect.height() - scaled.height()) / 2.0
                painter.drawImage(QRectF(draw_x, draw_y, scaled.width(), scaled.height()), scaled)

def _calculate_sheet_layout(printer):
    """
    Hitung ukuran label terbesar yang muat pada area cetak printer.
    Rasio 95:70 selalu dipertahankan. Jika area cetak sempit, label
    otomatis diperkecil tanpa memotong area cetak.
    """
    page = printer.pageRect(QPrinter.Unit.DevicePixel).toRect()
    dpi_x = printer.logicalDpiX()
    dpi_y = printer.logicalDpiY()

    inset_x = round(_mm_to_px(SAFETY_INSET_MM, dpi_x))
    inset_y = round(_mm_to_px(SAFETY_INSET_MM, dpi_y))
    safe = page.adjusted(inset_x, inset_y, -inset_x, -inset_y)

    gap_x = _mm_to_px(CUT_GAP_MM, dpi_x)
    gap_y = _mm_to_px(CUT_GAP_MM, dpi_y)

    if safe.width() <= 0 or safe.height() <= 0:
        raise RuntimeError(
            "Area cetak printer terlalu kecil setelah margin keamanan diterapkan."
        )

    max_label_w = (safe.width() - gap_x * (COLUMNS - 1)) / COLUMNS
    max_label_h = (safe.height() - gap_y * (ROWS - 1)) / ROWS

    target_ratio = TARGET_LABEL_W_MM / TARGET_LABEL_H_MM
    label_h = min(max_label_h, max_label_w / target_ratio)
    label_w = label_h * target_ratio

    if label_w <= 0 or label_h <= 0:
        raise RuntimeError("Ukuran label hasil perhitungan tidak valid.")

    grid_w = COLUMNS * label_w + (COLUMNS - 1) * gap_x
    grid_h = ROWS * label_h + (ROWS - 1) * gap_y
    start_x = safe.x() + (safe.width() - grid_w) / 2
    start_y = safe.y() + (safe.height() - grid_h) / 2

    return {
        "safe": safe,
        "label_w": label_w,
        "label_h": label_h,
        "gap_x": gap_x,
        "gap_y": gap_y,
        "start_x": start_x,
        "start_y": start_y,
        "grid_w": grid_w,
        "grid_h": grid_h,
        "dpi_x": dpi_x,
        "dpi_y": dpi_y,
    }


def _draw_cut_lines(painter, layout):
    """Garis potong tipis pada celah tengah, tidak melintasi area label."""
    x0 = layout["start_x"]
    y0 = layout["start_y"]
    label_w = layout["label_w"]
    label_h = layout["label_h"]
    gap_x = layout["gap_x"]
    gap_y = layout["gap_y"]
    grid_w = layout["grid_w"]
    grid_h = layout["grid_h"]

    # Garis 0,15 mm; putus-putus agar mudah dibedakan dari isi label.
    pen_width = max(
        1.0,
        _mm_to_px(0.15, min(layout["dpi_x"], layout["dpi_y"])),
    )
    painter.save()
    painter.setPen(
        QPen(
            Qt.GlobalColor.black,
            pen_width,
            Qt.PenStyle.DashLine,
        )
    )

    # Garis vertikal di antara dua kolom.
    cut_x = x0 + label_w + gap_x / 2
    painter.drawLine(
        QPointF(cut_x, y0),
        QPointF(cut_x, y0 + grid_h),
    )

    # Tiga garis horizontal di antara empat baris.
    for row in range(1, ROWS):
        cut_y = y0 + row * label_h + (row - 0.5) * gap_y
        painter.drawLine(
            QPointF(x0, cut_y),
            QPointF(x0 + grid_w, cut_y),
        )

    painter.restore()


def paint_labels(printer, data, header, copies):
    """
    Cetak sejumlah `copies` label pada lembar A4.
    Maksimal 8 label per halaman; halaman berikutnya dibuat otomatis.
    """
    copies = int(copies)
    if copies < 1:
        raise ValueError("Jumlah label harus minimal 1.")

    data = label_record(data)
    painter = QPainter()
    if not painter.begin(printer):
        raise RuntimeError(
            "Printer tidak dapat dimulai. Periksa koneksi/driver printer."
        )

    try:
        layout = _calculate_sheet_layout(printer)
        label_w = layout["label_w"]
        label_h = layout["label_h"]
        start_x = layout["start_x"]
        start_y = layout["start_y"]
        gap_x = layout["gap_x"]
        gap_y = layout["gap_y"]

        for index in range(copies):
            # Mulai halaman baru setiap 8 label, bukan setiap satu label.
            if index > 0 and index % LABELS_PER_PAGE == 0:
                if not printer.newPage():
                    raise RuntimeError(
                        "Printer gagal membuat halaman A4 berikutnya."
                    )

            slot = index % LABELS_PER_PAGE
            row = slot // COLUMNS
            col = slot % COLUMNS

            x = start_x + col * (label_w + gap_x)
            y = start_y + row * (label_h + gap_y)
            area = QRect(
                round(x),
                round(y),
                round(label_w),
                round(label_h),
            )
            painter.save()
            draw_label(painter, data, area, header)
            painter.restore()

            # Garis potong hanya digambar sekali pada akhir setiap lembar,
            # agar tidak ikut digambar berulang untuk setiap label.
            if slot == LABELS_PER_PAGE - 1 or index == copies - 1:
                _draw_cut_lines(painter, layout)


    finally:
        painter.end()

"""
Renderer label 95 x 70 mm.

Kanvas logis 950 x 700 unit (1 unit = 0,1 mm). Semua ukuran memakai unit ini lalu
di-scale seragam ke area cetak, jadi preview dan hasil cetak identik bentuknya.

Prioritas ukuran (besar -> kecil): PALET, KARTON awal-akhir, JUMLAH, lalu data lain.
QR ditargetkan sekitar 25 x 25 mm dan digambar dengan modul berukuran PIKSEL BULAT
di printer (tanpa interpolasi), sehingga tepinya tajam di thermal.
"""
from pathlib import Path

from PySide6.QtCore import Qt, QPointF, QRect, QRectF
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPen

from core.code_images import qr_matrix

CANVAS_W, CANVAS_H = 950, 700
MARGIN, GAP, LINE = 12, 6, 4
HEADER_H = 72
LEFT_W = 620

# Kolom kanan: QR 28 mm (kotak luar), area QR aktif sekitar 25 mm.
QR_BOX_SIZE = 280
STATUS_BOX_H = 80
DEFAULT_LOGO = Path(__file__).resolve().parents[1] / "assets" / "company_logo.png"

BLACK = QColor(0, 0, 0)
WHITE = QColor(255, 255, 255)
A_LEFT = Qt.AlignmentFlag.AlignLeft
A_CENTER = Qt.AlignmentFlag.AlignHCenter
A_VCENTER = Qt.AlignmentFlag.AlignVCenter


def n3(value):
    return f"{int(value):03d}"


def _font(px, bold=True):
    font = QFont("Arial")
    font.setPixelSize(max(1, int(px)))
    font.setBold(bold)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return font


def _text_width(text, px, bold):
    # Ukur pada 10x ukuran agar tidak terganggu pembulatan metrik font.
    return QFontMetricsF(_font(px * 10, bold)).horizontalAdvance(text) / 10


def _draw_text(painter, text, rect, max_px, align=A_LEFT, bold=True,
               color=BLACK, min_px=14, pad=8):
    """Teks satu baris: mengecil sampai muat, lalu dipotong dengan '…' bila perlu."""
    text = str(text)
    avail = rect.width() - 2 * pad
    px = int(max_px)
    while px > min_px and _text_width(text, px, bold) > avail:
        px -= 1
    if _text_width(text, px, bold) > avail:
        text = QFontMetricsF(_font(px * 10, bold)).elidedText(
            text, Qt.TextElideMode.ElideRight, avail * 10)
    painter.setFont(_font(px, bold))
    painter.setPen(color)
    painter.drawText(rect.adjusted(pad, 0, -pad, 0), align | A_VCENTER, text)


def _box(painter, rect):
    painter.setPen(QPen(BLACK, LINE, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.SquareCap, Qt.PenJoinStyle.MiterJoin))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(rect.adjusted(LINE / 2, LINE / 2, -LINE / 2, -LINE / 2))


def _boxed_text(painter, rect, text, max_px, align=A_LEFT):
    _box(painter, rect)
    _draw_text(painter, text, rect, max_px, align)


def _split(rect, ratio):
    left_w = (rect.width() - GAP) * ratio
    return (QRectF(rect.x(), rect.y(), left_w, rect.height()),
            QRectF(rect.x() + left_w + GAP, rect.y(), rect.width() - left_w - GAP, rect.height()))


def _load_logo(path):
    candidate = Path(path) if path else DEFAULT_LOGO
    if not candidate.exists():
        return None
    image = QImage(str(candidate))
    return None if image.isNull() else image


def _draw_logo(painter, image, area):
    ratio = min(area.width() / image.width(), area.height() / image.height())
    w, h = image.width() * ratio, image.height() * ratio
    target = QRectF(area.center().x() - w / 2, area.center().y() - h / 2, w, h)
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.drawImage(target, image)
    painter.restore()


def draw_qr(painter, value, area):
    """
    Gambar QR dengan modul = bilangan bulat piksel perangkat (tanpa blur):
    1) hitung piksel perangkat yang tersedia, 2) modul = floor(piksel / jumlah modul),
    3) posisi di-snap ke piksel penuh, 4) gambar tanpa smoothing.
    """
    matrix = qr_matrix(value, border=2)
    n = len(matrix)
    t = painter.worldTransform()
    scale = (t.m11() ** 2 + t.m12() ** 2) ** 0.5 or 1.0
    module_px = max(1, int(min(area.width(), area.height()) * scale // n))
    side = module_px * n / scale  # dalam unit logis

    target = QRectF(area.center().x() - side / 2, area.center().y() - side / 2, side, side)
    inverted, ok = t.inverted()
    if ok:
        p = t.map(target.topLeft())
        target.moveTopLeft(inverted.map(QPointF(round(p.x()), round(p.y()))))

    image = QImage(n, n, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    for r, row in enumerate(matrix):
        for c, filled in enumerate(row):
            if filled:
                image.setPixel(c, r, 0xFF000000)

    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.drawImage(target, image)
    painter.restore()


def draw_label(painter, data, rect, header):
    """
    data   : dict record palet (kunci = nama kolom DB + production_date_display)
    rect   : QRect area cetak (piksel perangkat)
    header : dict {'company', 'division', 'logo_path'}
    """
    painter.save()
    try:
        s = min(rect.width() / CANVAS_W, rect.height() / CANVAS_H)
        painter.translate(rect.x() + (rect.width() - CANVAS_W * s) / 2,
                          rect.y() + (rect.height() - CANVAS_H * s) / 2)
        painter.scale(s, s)

        # ---------- Header ----------
        head = QRectF(MARGIN, MARGIN, CANVAS_W - 2 * MARGIN, HEADER_H)
        _box(painter, head)
        logo = _load_logo(header.get("logo_path"))
        text_w = head.width() - (200 if logo else 0)
        _draw_text(painter, header.get("company", ""),
                   QRectF(head.x(), head.y() + 4, text_w, 40), 36)
        _draw_text(painter, header.get("division", ""),
                   QRectF(head.x(), head.y() + 42, text_w, 26), 22)

        # ---------- Kolom kiri: baris informasi ----------
        body_top = MARGIN + HEADER_H + GAP
        body_h = CANVAS_H - MARGIN - body_top
        # Tiga baris utama mendapat ruang lebih besar; data pendukung lebih ringkas.
        weights = [1.55, 1.35, 1.25, 0.9, 0.9, 0.9, 0.9]
        unit = (body_h - GAP * (len(weights) - 1)) / sum(weights)
        rows, y = [], body_top
        for w in weights:
            rows.append(QRectF(MARGIN, y, LEFT_W, unit * w))
            y += unit * w + GAP
        r_pallet, r_carton, r_qty, r_product, r_code, r_date, r_operator = rows

        _boxed_text(painter, r_pallet, f"PALET {n3(data['pallet_number'])}",
                    r_pallet.height() * 0.78, A_CENTER)
        _boxed_text(painter, r_carton,
                    f"KARTON {n3(data['carton_start'])} - {n3(data['carton_end'])}",
                    r_carton.height() * 0.72, A_CENTER)
        breakdown = str(data.get("breakdown_label") or "").strip()
        if breakdown:  # palet dilanjutkan shift berikutnya: total + rincian per shift (mis. S1: 100 + S2: 50)
            qty_box, split_box = _split(r_qty, 0.50)
            _boxed_text(painter, qty_box, f"JUMLAH : {data['carton_quantity']} KARTON",
                        r_qty.height() * 0.56, A_CENTER)
            _boxed_text(painter, split_box, breakdown, r_qty.height() * 0.50, A_CENTER)
        else:
            _boxed_text(painter, r_qty, f"JUMLAH : {data['carton_quantity']} KARTON",
                        r_qty.height() * 0.66, A_CENTER)

        product_box, line_box = _split(r_product, 0.66)
        line = str(data.get("line_name") or "").strip()
        _boxed_text(painter, product_box, f"PRODUK : {data['product_name']}",
                    r_product.height() * 0.56)
        _boxed_text(painter, line_box, f"LINE : {line}" if line else "LINE : -",
                    r_product.height() * 0.56, A_CENTER)

        code_box, exp_box = _split(r_code, 0.58)
        _boxed_text(painter, code_box, f"KODE : {data['production_code']}", r_code.height() * 0.56)
        _boxed_text(painter, exp_box, f"EXP : {data['exp_date']}", r_code.height() * 0.56)

        date_box, shift_box = _split(r_date, 0.42)
        _boxed_text(painter, date_box, f"TGL : {data['production_date_display']}", r_date.height() * 0.56)
        _boxed_text(painter, shift_box, f"SHIFT/GRUP : {data['shift']} / {data['group_name']}",
                    r_date.height() * 0.56)

        _boxed_text(painter, r_operator, f"OPERATOR : {data['operator']}", r_operator.height() * 0.56)

        # ---------- Kolom kanan: QR + status ----------

        right_x = MARGIN + LEFT_W + GAP
        right_w = CANVAS_W - MARGIN - right_x
        # QR dibuat lebih kecil dan dipusatkan secara vertikal bersama kotak status.
        # Ukuran area QR aktif dibatasi sekitar 250 unit = 25 mm.
        stack_h = QR_BOX_SIZE + GAP + STATUS_BOX_H
        stack_y = body_top + (body_h - stack_h) / 2 + 110
        qr_x = right_x + (right_w - QR_BOX_SIZE) / 2
        # ----------------------logo assets--------------------
        top_gap_h = stack_y - body_top - GAP
        if logo and top_gap_h > 10:
            _draw_logo(painter, logo, QRectF(qr_x, body_top, QR_BOX_SIZE, top_gap_h))

        qr_box = QRectF(qr_x, stack_y, QR_BOX_SIZE, QR_BOX_SIZE)
        _box(painter, qr_box)
        draw_qr(painter, data["qr_data"], qr_box.adjusted(15, 15, -15, -15))

        status_box = QRectF(
            qr_x, stack_y + QR_BOX_SIZE + GAP, QR_BOX_SIZE, STATUS_BOX_H
        )
        if data.get("status") == "HOLD":
            painter.fillRect(status_box, BLACK)
            _draw_text(painter, "HOLD", status_box, status_box.height() * 0.72, A_CENTER, color=WHITE)
        else:
            _boxed_text(painter, status_box, "STATUS : OK", status_box.height() * 0.58, A_CENTER)
    finally:
        painter.restore()


def render_label_image(data, header, width_px=800):
    """Preview dengan rasio 95:70; skala tetap mengikuti kanvas label."""
    height_px = round(width_px * CANVAS_H / CANVAS_W)
    image = QImage(width_px, height_px, QImage.Format.Format_RGB32)
    image.fill(Qt.GlobalColor.white)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    draw_label(painter, data, QRect(0, 0, width_px, height_px), header)
    painter.end()
    return image

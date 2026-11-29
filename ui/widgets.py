"""Komponen UI bersama: grid responsif, kartu, form ringkas, tombol bervarian, label preview."""
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QFormLayout, QFrame, QGridLayout, QLabel, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)


def make_form():
    """QFormLayout yang menyesuaikan lebar: label pindah ke atas isian bila jendela sempit."""
    form = QFormLayout()
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(8)
    return form


def button(text, variant=None, tooltip=None):
    """variant: None | 'primary' | 'success' | 'danger' (warna diatur di theme.py)."""
    b = QPushButton(text)
    if variant:
        b.setProperty("variant", variant)
    if tooltip:
        b.setToolTip(tooltip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    return b


def field(caption, widget):
    """Isian dengan keterangan kecil di atasnya (hemat lebar dibanding label di samping)."""
    box = QWidget()
    layout = QVBoxLayout(box)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(3)
    label = QLabel(caption)
    label.setObjectName("caption")
    layout.addWidget(label)
    layout.addWidget(widget)
    return box


class Card(QFrame):
    """Panel putih berbingkai dengan judul; isi ditambahkan lewat `card.body`."""

    def __init__(self, title="", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 12, 14, 14)
        self.body.setSpacing(10)
        if title:
            label = QLabel(title.upper())
            label.setObjectName("cardTitle")
            self.body.addWidget(label)


class ResponsiveGrid(QWidget):
    """
    Grid yang jumlah kolomnya mengikuti lebar widget ini sendiri.
    breakpoints: [(lebar_minimum_px, jumlah_kolom), ...]; contoh [(900, 5), (600, 3), (0, 2)].
    """

    def __init__(self, widgets, breakpoints, spacing=8, parent=None):
        super().__init__(parent)
        self._widgets = list(widgets)
        self._breakpoints = sorted(breakpoints, reverse=True)
        self._cols = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(spacing)
        self._relayout(self._breakpoints[0][1])

    def _columns_for(self, width):
        for min_width, cols in self._breakpoints:
            if width >= min_width:
                return cols
        return self._breakpoints[-1][1]

    def _relayout(self, cols):
        cols = max(1, min(cols, len(self._widgets) or 1))
        if cols == self._cols:
            return
        self._cols = cols
        while self._grid.count():
            self._grid.takeAt(0)  # hanya melepas dari layout; widget tetap hidup
        for c in range(12):
            self._grid.setColumnStretch(c, 0)
        for i, widget in enumerate(self._widgets):
            self._grid.addWidget(widget, i // cols, i % cols)
        for c in range(cols):
            self._grid.setColumnStretch(c, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._relayout(self._columns_for(event.size().width()))


def scroll_wrap(widget):
    """Bungkus widget dengan area gulir agar tetap terjangkau di layar kecil."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.viewport().setAutoFillBackground(False)
    widget.setAutoFillBackground(False)
    area.setWidget(widget)
    return area


class PreviewLabel(QLabel):
    """Label preview yang selalu menskalakan gambarnya ke ukuran label (aspek tetap)."""

    def __init__(self, message="", parent=None):
        super().__init__(message, parent)
        self.setObjectName("previewArea")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(200, 110)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setWordWrap(True)
        self._image = None

    def set_image(self, image):
        self._image = image
        self._rescale()

    def show_message(self, text):
        self._image = None
        self.clear()
        self.setText(text)

    def _rescale(self):
        if self._image is None:
            return
        target = QSize(max(10, self.width() - 6), max(10, self.height() - 6))
        pixmap = QPixmap.fromImage(self._image).scaled(
            target, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        self.setPixmap(pixmap)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()

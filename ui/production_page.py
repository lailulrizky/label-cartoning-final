from datetime import datetime

from PySide6.QtCore import QDate, Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDateEdit, QDialog, QHBoxLayout, QLabel, QLineEdit,
                               QMessageBox, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from core.code_images import build_qr_data
from core.label_renderer import render_label_image
from core.security import is_staff
from database import (MANUAL_FUTURE_DAYS, MANUAL_PAST_DAYS_STAFF, OPERATOR_SCOPE_DAYS, SHIFTS, batch_change_info,
                      continue_pallet, create_pallet_record, get_label_header, label_record, list_lines,
                      list_products, mark_printed, pallet_block_info, preview_numbering, production_context)
from ui.printing import ask_printer, paint_labels
from ui.widgets import Card, PreviewLabel, ResponsiveGrid, button, field, make_form, scroll_wrap

from core.print_queue import add_to_queue

EXP_UNSET = QDate(2026, 1, 1)  # penanda "exp belum diisi"


class ContinuePalletDialog(QDialog):
    """Shift berjalan menyelesaikan sisa karton pada palet shift sebelumnya (palet yang sama)."""

    def __init__(self, pallet, default_group="", parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Lanjutkan PALET {pallet['pallet_number']:03d}")
        self.setMinimumWidth(340)
        remaining = pallet["remaining"]
        parts = " · ".join(f"{s['shift']}: {s['quantity']}" for s in pallet["segments"])
        summary = QLabel(f"{pallet['product_name']} · Kode {pallet['production_code']}\n"
                         f"Terisi {pallet['carton_quantity']} dari {pallet['capacity']} karton ({parts}).\n"
                         f"Sisa untuk penuh: {remaining} karton.")
        summary.setWordWrap(True)
        self.qty = QSpinBox()
        self.qty.setRange(1, remaining)
        self.qty.setValue(remaining)
        self.group = QLineEdit(default_group)
        self.group.setMaxLength(20)
        self.group.setPlaceholderText("Group shift ini")
        hint = QLabel("Isi sesuai karton yang benar-benar ditambahkan shift ini. Nomor palet tetap; "
                      "nomor karton menyambung. Label palet dicetak ulang dengan jumlah total.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)

        form = make_form()
        form.addRow("Jumlah karton lanjutan:", self.qty)
        form.addRow("Group shift ini:", self.group)
        ok, cancel = button("Lanjutkan & Cetak Label", "primary"), button("Batal")
        ok.setDefault(True)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        layout = QVBoxLayout(self)
        layout.addWidget(summary)
        layout.addLayout(form)
        layout.addWidget(hint)
        layout.addLayout(buttons)
        ok.clicked.connect(self._accept)
        cancel.clicked.connect(self.reject)

    def _accept(self):
        if not self.group.text().strip():
            QMessageBox.warning(self, "Group wajib", "Isi group untuk shift ini.")
            return
        self.accept()

    def quantity(self):
        return self.qty.value()

    def group_name(self):
        return self.group.text().strip()


class ProductionPage(QWidget):
    """Form pembuatan label. Layout menyesuaikan layar:
    lebar  : form di kiri, preview di kanan (bisa digeser)
    sempit : form di atas, preview di bawah; form bisa digulir, tombol aksi selalu terlihat
    """
    record_created = Signal()
    open_print_queue_requested = Signal()  # sinyal pindah ke halaman antrean
    NARROW_WIDTH = 940

    def __init__(self, user, parent=None):
        super().__init__(parent)
        self.user = user
        self.staff = is_staff(user)
        self.products = {}
        self.lines = []
        self.production_iso = ""   # tanggal produksi YANG DIPILIH (manual atau mengikuti jam)
        self.shift_value = ""      # shift yang dipilih
        self.clock_iso = ""        # saran dari jam komputer
        self.clock_shift = ""
        self._manual_context = False      # False = tanggal & shift mengikuti jam sampai diubah manual
        self._updating_context = False
        self._confirmed_context = None    # pasangan (pilihan, jam) yang sudah dikonfirmasi operator
        self._open_pallet = None  # palet yang wajib dilanjutkan shift ini (bila ada)
        self._block_info = None

        #---------------queue button ------------
        self.preview_btn = button("Preview")
        self.queue_btn = button("Tambah ke Antrean", "primary")
        self.print_btn = button("Cetak Langsung", "success")
        self.clear_btn = button("Bersihkan")

        # ---------------- widget input
        self.line = QComboBox()
        self.product = QComboBox()
        self.production_code = QLineEdit()
        self.production_code.setPlaceholderText("Kode produksi")
        self.production_code.setMaxLength(30)
        self.group = QLineEdit()
        self.group.setPlaceholderText("Nama group (A-B-C-D)")
        self.group.setMaxLength(20)
        # Exp. date manual (ketik dd-MM-yyyy atau pilih dari kalender popup)
        self.exp = QDateEdit()
        self.exp.setCalendarPopup(True)
        self.exp.setDisplayFormat("dd-MM-yyyy")
        self.exp.setMinimumDate(EXP_UNSET)
        self.exp.setSpecialValueText("Pilih / ketik exp (dd-MM-yyyy)…")
        self.exp.setDate(EXP_UNSET)
        self.exp.setToolTip("Ketik tanggal (dd-MM-yyyy) atau pilih dari kalender.")
        default_cal_page = QDate.currentDate().addYears(1)
        self.exp.calendarWidget().setCurrentPage(default_cal_page.year(), default_cal_page.month())

        # Tanggal produksi & shift: isian manual. Bawaan mengikuti jam komputer sampai diubah.
        self.production_date = QDateEdit()
        self.production_date.setCalendarPopup(True)
        self.production_date.setDisplayFormat("dd-MM-yyyy")
        self.production_date.setToolTip("Hari produksi (07:00 s.d. 06:59). Bawaan mengikuti jam komputer.")
        self.shift_combo = QComboBox()
        self.shift_combo.addItems(SHIFTS)
        self.shift_combo.setToolTip("Bawaan mengikuti jam komputer; ubah bila palet ini dikerjakan shift lain.")
        self.keep_context_check = QCheckBox("Pertahankan tanggal & shift setelah cetak")
        self.keep_context_check.setChecked(True)
        self.keep_context_check.setToolTip(
            "Jika aktif, tanggal produksi dan shift yang Anda pilih tetap dipakai untuk cetak berikutnya. "
            "Jika tidak, kembali mengikuti jam komputer setelah cetak.")
        self.context_hint = QLabel()
        self.context_hint.setObjectName("hint")
        self.context_hint.setStyleSheet("color: #b45309; font-weight: 600;")
        self.context_hint.setWordWrap(True)
        self.context_hint.hide()
        self.sync_clock_btn = button("Samakan dengan jam komputer")
        self.sync_clock_btn.hide()

        # Opsi mempertahankan isian setelah cetak
        self.keep_data_check = QCheckBox("Pertahankan Kode, Group & EXP setelah cetak")
        self.keep_data_check.setChecked(True)
        self.keep_data_check.setToolTip(
            "Jika aktif, kode produksi, group, dan exp. date tetap terisi setelah cetak "
            "untuk mempermudah input palet berikutnya.")
        self.carton_quantity = QSpinBox()
        self.carton_quantity.setRange(1, 9999)
        self.carton_quantity.setValue(150)
        self.label_quantity = QSpinBox()
        self.label_quantity.setRange(1, 999)
        self.label_quantity.setToolTip("Jumlah salinan label untuk palet yang sama")
        self.hold_check = QCheckBox("Tandai HOLD (ada masalah pada palet ini)")
        self.hold_check.setStyleSheet("QCheckBox { color: #b91c1c; font-weight: 700; }")
        self.hold_reason = QLineEdit()
        self.hold_reason.setPlaceholderText("Alasan HOLD (wajib)")
        self.hold_reason.setEnabled(False)

        # ---------------- tampilan baca-saja
        self.production_display = self._chip("-")
        self.shift_display = self._chip("-")
        self.operator_display = self._chip(user["full_name"])
        self.pallet_preview = self._big_number()
        self.carton_range_preview = self._big_number()

        # ---------------- tombol aksi
        self.preview_btn = button("Preview")
        self.print_btn = button("Cetak Label Palet", "success")
        self.clear_btn = button("Bersihkan")

        # ---------------- susunan panel kiri (bisa digulir)
        self.open_card = Card("Palet belum penuh — wajib diselesaikan")
        self.open_card.setProperty("tone", "warning")
        self.open_info = QLabel()
        self.open_info.setWordWrap(True)
        self.continue_btn = button("Lanjutkan Palet Ini", "primary")
        self.open_card.body.addWidget(self.open_info)
        self.open_card.body.addWidget(self.continue_btn)
        self.open_card.hide()

        info_grid = ResponsiveGrid([field("Tanggal produksi", self.production_date),
                                    field("Shift", self.shift_combo),
                                    field("Operator", self.operator_display)], [(480, 3), (0, 1)])
        info = QWidget()
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(6)
        info_layout.addWidget(info_grid)
        info_layout.addWidget(self.keep_context_check)
        info_layout.addWidget(self.context_hint)
        info_layout.addWidget(self.sync_clock_btn)

        data_card = Card("Data palet")
        data_card.body.addWidget(ResponsiveGrid([
            field("Line", self.line), field("Produk", self.product),
            field("Kode produksi", self.production_code), field("Group", self.group),
            field("Exp. date (ketik / pilih)", self.exp), field("Jumlah karton aktual", self.carton_quantity),
            field("Jumlah cetak label", self.label_quantity),
        ], [(640, 3), (360, 2), (0, 1)]))
        data_card.body.addWidget(self.keep_data_check)

        status_card = Card("Status palet")
        status_card.body.addWidget(self.hold_check)
        status_card.body.addWidget(self.hold_reason)

        numbers_card = Card("Nomor otomatis (khusus line ini)")
        numbers_card.body.addWidget(ResponsiveGrid([
            field("Palet berikutnya", self.pallet_preview),
            field("Rentang nomor karton", self.carton_range_preview),
        ], [(300, 2), (0, 1)]))
        self.batch_hint = QLabel("Batch baru: exp date / kode / produk berbeda dari palet terakhir di line ini, "
                                 "penomoran palet dan karton dimulai dari awal.")
        self.batch_hint.setObjectName("hint")
        self.batch_hint.setStyleSheet("color: #b45309; font-weight: 600;")
        self.batch_hint.setWordWrap(True)
        self.batch_hint.hide()
        numbers_card.body.addWidget(self.batch_hint)
        note = QLabel("Nomor final ditetapkan saat label dicetak; bisa berbeda dari pratinjau bila "
                      "stasiun lain mencetak lebih dulu pada line yang sama.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        numbers_card.body.addWidget(note)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 6, 0)
        content_layout.setSpacing(10)
        for widget in (self.open_card, info, data_card, status_card, numbers_card):
            content_layout.addWidget(widget)
        content_layout.addStretch(1)

        actions = QWidget()
        actions_layout = QHBoxLayout(actions)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.addWidget(self.preview_btn, 1)
        actions_layout.addWidget(self.print_btn, 2)
        actions_layout.addWidget(self.clear_btn, 1)

        #-------------queue-----------------
        actions_layout.addWidget(self.preview_btn, 1)
        actions_layout.addWidget(self.queue_btn, 2)
        actions_layout.addWidget(self.print_btn, 2)
        actions_layout.addWidget(self.clear_btn, 1)
        

        left = QWidget()
        left.setMinimumWidth(300)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)
        left_layout.addWidget(scroll_wrap(content), 1)
        left_layout.addWidget(actions)  # di luar area gulir: selalu terlihat

        # ---------------- panel preview
        preview_card = Card("Preview label")
        self.preview = PreviewLabel("Isi data, lalu klik Preview")
        preview_card.body.addWidget(self.preview, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(left)
        self.splitter.addWidget(preview_card)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 5)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.addWidget(self.splitter)

        # ---------------- sinyal
        self.preview_btn.clicked.connect(self.update_preview)
        self.print_btn.clicked.connect(self.print_label)
        self.clear_btn.clicked.connect(self.clear_form)
        self.continue_btn.clicked.connect(self.continue_open_pallet)
        self.production_date.dateChanged.connect(self._on_context_edited)
        self.shift_combo.currentIndexChanged.connect(self._on_context_edited)
        self.sync_clock_btn.clicked.connect(self.use_clock_context)
        self.carton_quantity.valueChanged.connect(self.refresh_number_preview)
        self.product.currentIndexChanged.connect(self.apply_product_defaults)
        self.line.currentIndexChanged.connect(self.refresh_number_preview)
        self.production_code.editingFinished.connect(self.refresh_number_preview)
        self.exp.dateChanged.connect(self.refresh_number_preview)
        self.hold_check.toggled.connect(self.hold_reason.setEnabled)
        self.exp.dateChanged.connect(self._on_exp_changed)

        #---------- queue ----------------------
        self.queue_btn.clicked.connect(self.enqueue_label)
        self.print_btn.clicked.connect(self.print_label)

        self.reload_products()
        self.reload_lines()
        self.refresh_production_context()
        self.timer = QTimer(self)  # tanggal/shift ikut berubah saat pergantian shift
        self.timer.timeout.connect(self.refresh_production_context)
        self.timer.start(30_000)

    @staticmethod
    def _chip(text):
        label = QLabel(text)
        label.setObjectName("infoChip")
        label.setWordWrap(True)
        return label

    @staticmethod
    def _big_number():
        label = QLabel("-")
        label.setObjectName("bigNumber")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        return label

    # ---------------------------------------------------------------- helper exp date
    def _clear_exp(self):
        self.exp.setDate(EXP_UNSET)
        ref = QDate.fromString(self.production_iso, "yyyy-MM-dd").addYears(1)
        if not ref.isValid():
            ref = QDate.currentDate().addYears(1)
        self.exp.calendarWidget().setCurrentPage(ref.year(), ref.month())

    def _on_exp_changed(self, qdate):
        if qdate != EXP_UNSET:
            self.exp.calendarWidget().setCurrentPage(qdate.year(), qdate.month())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        orientation = (Qt.Orientation.Vertical if self.width() < self.NARROW_WIDTH
                       else Qt.Orientation.Horizontal)
        if self.splitter.orientation() != orientation:
            self.splitter.setOrientation(orientation)

    # ---------------------------------------------------------------- data master
    def showEvent(self, event):
        super().showEvent(event)
        self.reload_products()
        self.reload_lines()
        self.refresh_production_context()

    def reload_products(self):
        current = self.product.currentText()
        self.products = {p["name"]: p for p in list_products(active_only=True)}
        self.product.blockSignals(True)
        self.product.clear()
        self.product.addItems(list(self.products))
        index = self.product.findText(current)
        if index >= 0:
            self.product.setCurrentIndex(index)
        self.product.blockSignals(False)
        if index < 0 and self.products:
            self.apply_product_defaults()
        self.print_btn.setEnabled(bool(self.products))
        self.preview_btn.setEnabled(bool(self.products))
        if not self.products:
            self.preview.show_message("Belum ada produk terdaftar.\nMinta admin mendaftarkan produk.")

    def reload_lines(self):
        current = self.line.currentText()
        self.lines = [l["name"] for l in list_lines(active_only=True)]
        self.line.blockSignals(True)
        self.line.clear()
        self.line.addItems(self.lines)
        index = self.line.findText(current)
        if index >= 0:
            self.line.setCurrentIndex(index)
        self.line.blockSignals(False)
        ready = bool(self.products) and bool(self.lines)
        self.print_btn.setEnabled(ready)
        self.preview_btn.setEnabled(ready)
        if not self.lines:
            self.preview.show_message("Belum ada line terdaftar.\nMinta admin mendaftarkan line.")

    def apply_product_defaults(self):
        product = self.products.get(self.product.currentText())
        if not product:
            return
        self.carton_quantity.setValue(product["default_carton_qty"])

    # ---------------------------------------------------------------- konteks produksi
    def _selected_context(self):
        return self.production_date.date().toString("yyyy-MM-dd"), self.shift_combo.currentText()

    def _sync_selected(self):
        self.production_iso, self.shift_value = self._selected_context()

    def _apply_date_limits(self):
        """Batas tanggal yang bisa dipilih mengikuti peran (sama dengan aturan di database)."""
        clock = QDate.fromString(self.clock_iso, "yyyy-MM-dd")
        if not clock.isValid():
            return
        past = OPERATOR_SCOPE_DAYS if self.user["role"] == "operator" else MANUAL_PAST_DAYS_STAFF
        self._updating_context = True  # Qt bisa menggeser tanggal ke dalam rentang: bukan perubahan oleh pengguna
        try:
            self.production_date.setDateRange(clock.addDays(-past), clock.addDays(MANUAL_FUTURE_DAYS))
        finally:
            self._updating_context = False

    def _update_context_hint(self):
        different = bool(self.clock_iso) and (self.production_iso, self.shift_value) != (self.clock_iso, self.clock_shift)
        if different:
            clock_text = datetime.strptime(self.clock_iso, "%Y-%m-%d").strftime("%d-%m-%Y")
            self.context_hint.setText(f"Berbeda dari jam komputer (hari produksi {clock_text}, {self.clock_shift}). "
                                      "Pastikan tanggal dan shift ini benar.")
        self.context_hint.setVisible(different)
        self.sync_clock_btn.setVisible(different)

    def _on_context_edited(self, *_):
        """Pengguna mengubah tanggal/shift: sejak ini nilai manual dipakai (tidak lagi mengikuti jam)."""
        if self._updating_context:
            return
        self._manual_context = True
        self._confirmed_context = None
        self._sync_selected()
        self._update_context_hint()
        self.refresh_number_preview()

    def use_clock_context(self):
        self._manual_context = False
        self._confirmed_context = None
        self.refresh_production_context()

    def refresh_production_context(self):
        """Ambil saran dari jam komputer. Selama belum diubah manual, tanggal & shift ikut jam."""
        self.clock_iso, self.clock_shift = production_context()
        self._apply_date_limits()
        if not self._manual_context:
            self._updating_context = True
            try:
                self.production_date.setDate(QDate.fromString(self.clock_iso, "yyyy-MM-dd"))
                self.shift_combo.setCurrentText(self.clock_shift)
            finally:
                self._updating_context = False
        self._sync_selected()
        self._update_context_hint()
        self.refresh_number_preview()

    def _confirm_context(self):
        """Pilihan manual yang berbeda dari jam komputer dikonfirmasi sekali (sampai pilihan/jam berubah)."""
        selected, clock = (self.production_iso, self.shift_value), (self.clock_iso, self.clock_shift)
        if selected == clock or self._confirmed_context == (selected, clock):
            return True

        def fmt(iso):
            return datetime.strptime(iso, "%Y-%m-%d").strftime("%d-%m-%Y")
        answer = QMessageBox.question(
            self, "Tanggal/shift berbeda dari jam komputer",
            f"Pilihan Anda    : {fmt(selected[0])} · {selected[1]}\n"
            f"Jam komputer  : {fmt(clock[0])} · {clock[1]}\n\nTetap cetak dengan pilihan Anda?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            self._confirmed_context = (selected, clock)
            return True
        return False

    def refresh_number_preview(self):
        product, code, exp = self._batch_inputs()
        pallet, start, new_batch, _ = preview_numbering(self.production_iso, self.line.currentText(),
                                                        product, code, exp)
        end = start + self.carton_quantity.value() - 1
        change = batch_change_info(self.line.currentText(), product, code, exp,
                                   production_date=self.production_iso) if self.line.currentText().strip() else None
        if change and change["changes"]:
            previous = change["previous"]
            if previous.get("is_partial"):
                remaining = previous["capacity"] - previous["carton_quantity"]
                self.batch_hint.setText(
                    f"Identitas produksi berubah. PALET {pallet:03d} tetap dilanjutkan; "
                    f"kapasitas mengikuti produk awal. Sisa hanya {remaining} karton. "
                    f"Jumlah saat ini: {self.carton_quantity.value()}.")
            else:
                self.batch_hint.setText(
                    "Identitas produksi berubah. Nomor palet dan karton tetap berurutan; "
                    "perubahan tidak membuat batch/penomoran baru.")
            self.batch_hint.setVisible(True)
        else:
            self.batch_hint.setVisible(new_batch)
        self.pallet_preview.setText(f"PALET {pallet:03d}")
        self.carton_range_preview.setText(f"{start:03d} – {end:03d}")
        self.refresh_open_pallet()

    def _batch_inputs(self):
        """(produk, kode, exp 'dd-MM-yyyy') yang sudah diisi; nilai kosong = belum dibandingkan."""
        exp = self.exp.date()
        return (self.product.currentText().strip() or None, self.production_code.text().strip() or None,
                None if exp == EXP_UNSET or exp == self.exp.minimumDate() else exp.toString("dd-MM-yyyy"))

    def _confirm_new_batch(self, info):
        previous = info["previous"]
        text = f"Berbeda dari palet terakhir di line ini (PALET {previous['pallet_number']:03d}):\n"
        text += "\n".join(f"• {label}: {old} → {new}" for label, old, new in info["changes"])
        if previous["is_partial"]:
            text += (f"\n\nPALET {previous['pallet_number']:03d} masih berisi "
                     f"{previous['carton_quantity']} dari {previous['capacity']} karton. "
                     "Palet yang sama akan dilanjutkan dengan identitas baru.")
        text += ("\n\nNomor palet tetap. Nomor karton berlanjut tanpa reset. "
                 "Kapasitas palet tetap mengikuti kapasitas produk awal.\nLanjutkan perubahan identitas?")
        answer = QMessageBox.question(self, "Konfirmasi perubahan identitas produksi", text,
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    # ---------------------------------------------------------------- lanjutan palet antar shift
    def refresh_open_pallet(self):
        """Kartu 'palet belum penuh': palet tidak boleh dibiarkan parsial, jadi selama palet terakhir di line
        ini belum penuh, palet baru tidak bisa dibuat. Shift berikutnya melanjutkan; shift yang sama melengkapi."""
        line = self.line.currentText().strip()
        info = pallet_block_info(line, self.production_iso, self.shift_value) if line else None
        self._block_info = info
        self._open_pallet = info["pallet"] if info and info["kind"] == "continue" else None
        if info is None:
            self.open_card.hide()
            return
        pallet = info["pallet"]
        parts = "\n".join(
            f"Karton {x['carton_start']}-{x['carton_end']}: {x['product_name']} / "
            f"{x['production_code']} / Exp {x['exp_date']} ({x['shift']})"
            for x in pallet["segments"])
        head = (f"PALET {pallet['pallet_number']:03d} · Kapasitas awal {pallet['product_name']} "
                f"({pallet['capacity']} karton)\n{parts}\n"
                f"Total terisi {pallet['carton_quantity']} dari {pallet['capacity']} karton.\n")
        if info["kind"] == "continue":
            self.open_info.setText(head + f"Shift ini wajib melanjutkan sisa {pallet['remaining']} karton "
                                          "melalui tombol Lanjutkan Palet. Pencocokan jam dan aturan shift tetap berlaku.")
        else:
            self.open_info.setText(head + f"Palet dapat dilengkapi pada shift yang sama. Sisa kapasitas "
                                          f"{pallet['remaining']} karton. Identitas produksi boleh berubah; "
                                          "nomor palet tetap dan nomor karton berlanjut. Kapasitas mengikuti produk awal.")
        self.continue_btn.setVisible(info["kind"] == "continue")
        self.open_card.show()

    def continue_open_pallet(self):
        self.refresh_open_pallet()
        pallet = self._open_pallet
        if pallet is None:
            return
        dialog = ContinuePalletDialog(pallet, self.group.text().strip(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            printer = ask_printer(self)
            if printer is None:
                return
            copies = self.label_quantity.value()
            record = continue_pallet(pallet["id"], dialog.quantity(), dialog.group_name(), self.user,
                                     production_date=self.production_iso, shift=self.shift_value)
            self.record_created.emit()
            header = get_label_header()
            try:
                paint_labels(printer, record, header, copies)
            except Exception as exc:
                self.refresh_number_preview()
                QMessageBox.critical(
                    self, "Cetak gagal",
                    f"PALET {record['pallet_number']:03d} sudah dilanjutkan tetapi labelnya BELUM tercetak:\n{exc}\n\n"
                    "Buka menu Riwayat lalu pilih 'Cetak Ulang'.")
                return
            mark_printed(record["id"], copies, self.user)
            self.record_created.emit()
            try:  # pratinjau hanya pelengkap; kegagalan menggambar tidak boleh menutupi hasil yang sudah tersimpan
                self._show_image(render_label_image(label_record(record), header))
            except Exception:
                pass
            self.refresh_number_preview()
            QMessageBox.information(
                self, "Palet dilanjutkan",
                f"PALET {record['pallet_number']:03d} — total {record['carton_quantity']} karton\n"
                f"({record['breakdown_text']})\nKarton {record['carton_start']} – {record['carton_end']}\n\n"
                "Ganti label lama di palet dengan label yang baru dicetak.")
        except Exception as exc:
            QMessageBox.critical(self, "Kesalahan", str(exc))

    def collect_data(self):
        self._sync_selected()  # tanggal & shift = pilihan di form (bukan jam komputer)
        line = self.line.currentText().strip()
        product = self.product.currentText().strip()
        code = self.production_code.text().strip()
        group = self.group.text().strip()
        missing = [name for name, value in (("Line", line), ("Produk", product), ("Kode produksi", code),
                                            ("Group", group)) if not value]
        if missing:
            raise ValueError("Kolom wajib diisi: " + ", ".join(missing))
        hold = self.hold_check.isChecked()
        reason = self.hold_reason.text().strip()
        if hold and not reason:
            raise ValueError("Alasan HOLD wajib diisi.")
        exp = self.exp.date()
        if exp == EXP_UNSET or exp == self.exp.minimumDate():
            raise ValueError("Exp. date wajib diisi manual oleh operator.")
        if exp <= QDate.fromString(self.production_iso, "yyyy-MM-dd"):
            raise ValueError("Exp. date harus setelah tanggal produksi.")
        pallet, start, _, batch_no = preview_numbering(self.production_iso, line, product, code,
                                                       exp.toString("dd-MM-yyyy"))
        qty = self.carton_quantity.value()
        data = {
            "production_date": self.production_iso,
            "production_date_display": datetime.strptime(self.production_iso, "%Y-%m-%d").strftime("%d-%m-%Y"),
            "shift": self.shift_value, "line_name": line, "group_name": group, "production_code": code,
            "exp_date": exp.toString("dd-MM-yyyy"), "product_name": product,
            "operator": self.user["full_name"], "carton_quantity": qty,
            "pallet_number": pallet, "batch_no": batch_no, "carton_start": start, "carton_end": start + qty - 1,
            "status": "HOLD" if hold else "OK", "status_note": reason if hold else "",
        }
        data["qr_data"] = build_qr_data(data)
        return data

    # ---------------------------------------------------------------- preview
    def _show_image(self, image):
        self.preview.set_image(image)

    def update_preview(self):
        try:
            data = self.collect_data()
            self._show_image(render_label_image(data, get_label_header()))
        except Exception as exc:
            QMessageBox.warning(self, "Data belum lengkap", str(exc))

    # ---------------------------------------------------------------- cetak
    def print_label(self):
        try:
            draft = self.collect_data()  # validasi lebih awal
            if not self._confirm_context():
                return
            new_batch = False
            change = batch_change_info(draft["line_name"], draft["product_name"], draft["production_code"],
                                       draft["exp_date"], production_date=self.production_iso)

            # Periksa aturan shift lebih dahulu agar perubahan identitas tidak melewati
            # mekanisme Lanjutkan Palet yang sudah berjalan.
            self.refresh_open_pallet()
            info = self._block_info
            if info is not None and info["kind"] == "continue":
                pallet = info["pallet"]
                QMessageBox.information(
                    self, "Lanjutkan palet shift sebelumnya",
                    f"PALET {pallet['pallet_number']:03d} dari shift sebelumnya berisi "
                    f"{pallet['carton_quantity']} dari {pallet['capacity']} karton.\n"
                    f"Sisa {pallet['remaining']} karton harus dilanjutkan melalui tombol Lanjutkan Palet. "
                    "Aturan pencocokan jam dan shift tetap berlaku.")
                self.continue_open_pallet()
                return

            if change is not None:
                if not change["forced"] and not self._confirm_new_batch(change):
                    return

            # Pada palet parsial di shift yang sama, jumlah cetak dibatasi database
            # menurut sisa kapasitas produk pembuka palet. Kapasitas produk baru tidak dipakai.
            if info is None:
                capacity = (self.products.get(draft["product_name"]) or {}).get("default_carton_qty")
                if capacity and draft["carton_quantity"] < capacity:
                    answer = QMessageBox.question(
                        self, "Palet belum penuh",
                        f"Jumlah karton {draft['carton_quantity']} belum memenuhi kapasitas palet "
                        f"produk ini ({capacity}).\nPalet tetap terbuka dan dapat dilengkapi pada "
                        "pencetakan berikutnya.\n\nLanjutkan mencetak?",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                        QMessageBox.StandardButton.No)
                    if answer != QMessageBox.StandardButton.Yes:
                        return
            printer = ask_printer(self)
            if printer is None:
                return
            data = self.collect_data()  # hitung ulang: shift/tanggal bisa berganti saat dialog terbuka
            copies = self.label_quantity.value()
            record = create_pallet_record(data, self.user, new_batch=new_batch)  # nomor dialokasikan & disimpan sekali
            self.record_created.emit()
            try:
                paint_labels(printer, record, get_label_header(), copies)
            except Exception as exc:
                self._show_image(render_label_image(record, get_label_header()))
                self._after_save()
                QMessageBox.critical(
                    self, "Cetak gagal",
                    f"PALET {record['pallet_number']:03d} sudah tercatat tetapi BELUM tercetak:\n{exc}\n\n"
                    "Buka menu Riwayat lalu pilih 'Cetak Ulang'. Nomor tidak akan hilang.")
                return
            mark_printed(record["id"], copies, self.user)
            self.record_created.emit()
            self._show_image(render_label_image(record, get_label_header()))
            self._after_save()
            QMessageBox.information(
                self, "Selesai",
                f"Label palet dikirim ke printer.\n\nPALET {record['pallet_number']:03d}\n"
                f"Karton {record['carton_start']} – {record['carton_end']}\n"
                f"Jumlah: {record['carton_quantity']}\nStatus: {record['status']}")
        except Exception as exc:
            QMessageBox.critical(self, "Kesalahan", str(exc))

        # ---------------------------------------------------------------- antrean cetak
    def enqueue_label(self):
        try:
            draft = self.collect_data()
            new_batch = False
            change = batch_change_info(
                draft["line_name"],
                draft["product_name"],
                draft["production_code"],
                draft["exp_date"],
            )
            if change is not None:
                if not change["forced"] and not self._confirm_new_batch(change):
                    return
                new_batch = True
            else:
                self.refresh_open_pallet()
                info = self._block_info
                if info is not None:
                    pallet = info["pallet"]
                    if info["kind"] == "continue":
                        QMessageBox.information(
                            self,
                            "Selesaikan palet lebih dulu",
                            f"PALET {pallet['pallet_number']:03d} dari shift sebelumnya baru berisi "
                            f"{pallet['carton_quantity']} dari {pallet['capacity']} karton.\n"
                            "Selesaikan sisa karton pada palet yang sama terlebih dahulu.",
                        )
                        self.continue_open_pallet()
                    else:
                        QMessageBox.warning(
                            self,
                            "Palet belum penuh",
                            f"PALET {pallet['pallet_number']:03d} baru berisi {pallet['carton_quantity']} dari "
                            f"{pallet['capacity']} karton dan shift belum berganti.",
                        )
                    return

            capacity = (self.products.get(draft["product_name"]) or {}).get("default_carton_qty")
            if capacity and draft["carton_quantity"] < capacity:
                answer = QMessageBox.question(
                    self,
                    "Palet belum penuh",
                    f"Jumlah karton {draft['carton_quantity']} kurang dari kapasitas palet ({capacity}).\n"
                    "Lanjutkan menambahkan ke antrean?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return

            data = self.collect_data()
            copies = self.label_quantity.value()
            record = create_pallet_record(data, self.user, new_batch=new_batch)
            add_to_queue(
                record,
                copies=copies,
                source_id=record["id"],
                added_by=self.user["full_name"],
            )
            self.record_created.emit()
            self._show_image(render_label_image(record, get_label_header()))
            self._after_save()
            QMessageBox.information(
                self,
                "Antrean Dibuat",
                f"Antrean cetak sudah dibuat untuk PALET {record['pallet_number']:03d} ({copies} salinan).\n\n"
                "Anda akan diarahkan ke halaman Antrean Cetak.",
            )
            self.open_print_queue_requested.emit()
        except Exception as exc:
            QMessageBox.critical(self, "Kesalahan", str(exc))

    def _after_save(self):
        if not self.keep_context_check.isChecked():  # tidak dipertahankan: kembali mengikuti jam komputer
            self._manual_context = False
            self._confirmed_context = None
            self.refresh_production_context()
        if not self.keep_data_check.isChecked():
            self.production_code.clear()
            self.group.clear()
            self._clear_exp()
        self.hold_check.setChecked(False)
        self.hold_reason.clear()
        self.label_quantity.setValue(1)
        self.apply_product_defaults()
        self.refresh_number_preview()

    def clear_form(self):
        self.production_code.clear()
        self.group.clear()
        self._clear_exp()
        self.hold_check.setChecked(False)
        self.hold_reason.clear()
        self.label_quantity.setValue(1)
        self.apply_product_defaults()
        self.preview.show_message("Isi data, lalu klik Preview")
        self._manual_context = False  # Bersihkan: tanggal & shift kembali mengikuti jam komputer
        self._confirmed_context = None
        self.refresh_production_context()

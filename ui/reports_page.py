"""Riwayat palet (operator: hari produksi berjalan) dan Dashboard & Laporan (supervisor/admin)."""
import csv
from datetime import datetime

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDateEdit, QDialog, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QSpinBox,
                               QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget)

from core.csv_export import (DETAIL_EXPORT_HEADERS, SUMMARY_HEADERS, detail_values, summary_values,
                            write_csv, write_xlsx_a4)
from core.security import is_staff
from database import (SHIFTS, assert_can_reprint, get_label_header, get_pallet, is_last_pallet,
                      close_partial_pallet, list_lines, list_pallet_lines, list_pallet_products, list_pallets,
                      list_products, mark_printed, label_record,
                      OPERATOR_SCOPE_DAYS, production_context, set_pallet_status, summarize_pallets, update_pallet)
from ui.printing import ask_printer, paint_labels
from ui.widgets import Card, ResponsiveGrid, button, field, make_form

DETAIL_HEADERS = ["Tanggal", "Shift", "Line", "Group", "Batch", "Palet", "Karton", "Jumlah", "Rincian Shift", "Rincian Identitas", "Produk", "Kode",
                  "Exp", "Operator", "Status", "Catatan", "Tercetak", "Terakhir diubah"]
RED, YELLOW = QColor("#fde2e2"), QColor("#fff4cc")


def _table(headers):
    table = QTableWidget(0, len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True)
    table.setWordWrap(False)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    table.horizontalHeader().setStretchLastSection(True)
    return table


def _item(value, center=False, bold=False, background=None):
    item = QTableWidgetItem(str(value))
    if center:
        item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    if bold:
        font = item.font()
        font.setBold(True)
        item.setFont(font)
    if background is not None:
        item.setBackground(QBrush(background))
    return item


class PalletEditDialog(QDialog):
    """Koreksi data palet oleh supervisor/admin."""

    def __init__(self, record, can_edit_qty, parent=None):
        super().__init__(parent)
        self.record = record
        self.setWindowTitle(f"Ubah Data — PALET {record['pallet_number']:03d} ({record['production_date_display']})")
        self.setMinimumWidth(340)

        names = [p["name"] for p in list_products()]
        if record["product_name"] not in names:
            names.insert(0, record["product_name"])
        self.product = QComboBox()
        self.product.addItems(names)
        self.product.setCurrentText(record["product_name"])
        self.code = QLineEdit(record["production_code"])
        self.exp = QDateEdit(QDate.fromString(record["exp_date"], "dd-MM-yyyy"))
        self.exp.setCalendarPopup(True)
        self.exp.setDisplayFormat("dd-MM-yyyy")
        self.shift = QComboBox()
        self.shift.addItems(SHIFTS)
        self.shift.setCurrentText(record["shift"])
        line_names = [l["name"] for l in list_lines()]
        if record["line_name"] not in line_names:
            line_names.insert(0, record["line_name"])
        self.line = QComboBox()
        self.line.addItems(line_names)
        self.line.setCurrentText(record["line_name"])
        self.line.setEnabled(can_edit_qty)
        self.group = QLineEdit(record["group_name"])
        self.operator = QLineEdit(record["operator"])
        self.qty = QSpinBox()
        self.qty.setRange(1, 9999)
        self.qty.setValue(record["carton_quantity"])
        self.qty.setEnabled(can_edit_qty)
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("Alasan perubahan (wajib, dicatat di log)")

        form = make_form()
        form.addRow("Karton:", QLabel(f"{record['carton_start']} – {record['carton_end']}"))
        form.addRow("Produk:", self.product)
        form.addRow("Kode produksi:", self.code)
        form.addRow("Exp. date:", self.exp)
        form.addRow("Shift:", self.shift)
        form.addRow("Line:", self.line)
        form.addRow("Group:", self.group)
        form.addRow("Operator:", self.operator)
        form.addRow("Jumlah karton:", self.qty)
        if can_edit_qty:
            move = QLabel("Memindahkan ke line lain: nomor palet/karton otomatis mengikuti urutan line tujuan, "
                          "dan label perlu dicetak ulang.")
            move.setWordWrap(True)
            move.setObjectName("hint")
            form.addRow(move)
        if not can_edit_qty:
            hint = QLabel("Line dan jumlah karton hanya dapat diubah pada palet terakhir di line tsb. pada hari produksinya.")
            hint.setObjectName("hint")
            hint.setWordWrap(True)
            form.addRow(hint)
        if record.get("identity_breakdown_text"):
            identity_note = QLabel("Palet ini berisi beberapa identitas produksi: " + record["identity_breakdown_text"])
            identity_note.setObjectName("hint")
            identity_note.setWordWrap(True)
            form.addRow(identity_note)
        if record.get("is_combined"):
            for widget in (self.shift, self.group, self.operator):
                widget.setEnabled(False)
            note = QLabel(f"Palet gabungan beberapa shift ({record['breakdown_text']}). Shift, group, dan operator "
                          "mengikuti segmen masing-masing; perubahan jumlah karton dibebankan ke segmen shift terakhir.")
            note.setObjectName("hint")
            note.setWordWrap(True)
            form.addRow(note)
        form.addRow("Alasan:", self.reason)

        save, cancel = button("Simpan", "primary"), button("Batal")
        save.setDefault(True)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)
        save.clicked.connect(self._save)
        cancel.clicked.connect(self.reject)

    def changes(self):
        new = {
            "product_name": self.product.currentText(),
            "production_code": self.code.text().strip(),
            "exp_date": self.exp.date().toString("dd-MM-yyyy"),
            "shift": self.shift.currentText(),
            "line_name": self.line.currentText(),
            "group_name": self.group.text().strip(),
            "operator": self.operator.text().strip(),
            "carton_quantity": self.qty.value(),
        }
        return {k: v for k, v in new.items() if v != self.record[k]}

    def reason_text(self):
        return self.reason.text().strip()

    def _save(self):
        if not self.changes():
            QMessageBox.information(self, "Tidak ada perubahan", "Belum ada data yang diubah.")
            return
        if not self.reason_text():
            QMessageBox.warning(self, "Alasan wajib", "Isi alasan perubahan.")
            return
        self.accept()


class RecordsPage(QWidget):
    def __init__(self, user, parent=None):
        super().__init__(parent)
        self.user = user
        self.staff = is_staff(user)

        self.rows = []
        self._kpi_values = {}
        self._filters_user_toggled = False

        # ---- filter (grid responsif; bisa disembunyikan agar tabel lebih lega di layar kecil)
        today = QDate.fromString(production_context()[0], "yyyy-MM-dd")
        span = 0 if self.staff else OPERATOR_SCOPE_DAYS  # operator: kemarin s.d. besok (sesuai lingkup tindakannya)
        self.date_from = QDateEdit(today.addDays(-span))
        self.date_to = QDateEdit(today.addDays(span))
        for edit in (self.date_from, self.date_to):
            edit.setCalendarPopup(True)
            edit.setDisplayFormat("dd-MM-yyyy")
            edit.setEnabled(self.staff)
        self.shift = QComboBox()
        self.shift.addItems(["Semua shift", *SHIFTS])
        self.status = QComboBox()
        self.status.addItems(["Semua status", "OK", "HOLD"])
        self.product = QComboBox()
        self.line = QComboBox()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Kode / produk / operator / group")
        refresh_btn = button("Tampilkan", "primary")

        self.filter_card = Card("Filter" if self.staff else "Filter — kemarin sampai besok")
        self.filter_card.body.addWidget(ResponsiveGrid([
            field("Dari", self.date_from), field("Sampai", self.date_to), field("Shift", self.shift),
            field("Line", self.line), field("Status", self.status), field("Produk", self.product),
            field("Pencarian", self.search), field(" ", refresh_btn),
        ], [(1180, 8), (860, 4), (520, 2), (0, 1)]))

        # ---- judul halaman
        title = QLabel("Dashboard & Laporan" if self.staff else "Riwayat (kemarin – besok)")
        title.setObjectName("pageTitle")
        self.filter_toggle = button("Sembunyikan filter")
        self.filter_toggle.clicked.connect(self._toggle_filters)
        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.filter_toggle)

        # ---- kartu ringkasan (KPI)
        self.cards = {}
        for key, caption in (("pallets", "TOTAL PALET"), ("cartons", "TOTAL KARTON"), ("ok", "PALET OK"),
                             ("hold", "PALET HOLD"), ("hold_cartons", "KARTON HOLD")):
            label = QLabel()
            label.setObjectName("kpi")
            label.setProperty("tone", "danger" if "hold" in key else ("success" if key == "ok" else ""))
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.cards[key] = (label, caption)
        kpi_grid = ResponsiveGrid([label for label, _ in self.cards.values()],
                                  [(900, 5), (560, 3), (0, 2)])

        # ---- tabel
        self.table = _table(DETAIL_HEADERS)
        self.summary_table = _table(SUMMARY_HEADERS)
        tabs = QTabWidget()
        tabs.addTab(self.table, "Detail per Palet")
        tabs.addTab(self.summary_table, "Ringkasan per Shift")

        # ---- tombol aksi (grid responsif)
        self.edit_btn = button("Ubah Data")
        self.hold_btn = button("Tandai HOLD", "danger")
        self.ok_btn = button("Ubah HOLD → OK", "success")
        self.reprint_btn = button("Cetak Ulang")
        self.close_partial_btn = button("Tutup Parsial", tooltip="Pengecualian: izinkan palet tetap parsial (wajib alasan)")
        self.export_detail_btn = button("Export Riwayat Palet", tooltip="Simpan sebagai Excel A4 (.xlsx) atau CSV")
        self.export_summary_btn = button("Export Ringkasan Shift", tooltip="Simpan sebagai Excel A4 (.xlsx) atau CSV")
        action_buttons = ([self.edit_btn, self.hold_btn, self.ok_btn, self.reprint_btn, self.close_partial_btn,
                           self.export_detail_btn, self.export_summary_btn] if self.staff
                          else [self.hold_btn, self.reprint_btn])
        actions = ResponsiveGrid(action_buttons, [(1150, len(action_buttons)), (700, 3), (0, 2)])
        legend = QLabel("Batch = urutan ganti exp/kode/produk dalam sehari per line (penomoran dimulai dari awal) · Merah = HOLD · Kuning = belum pernah tercetak · Jumlah \"100 / 150\" = palet belum penuh · "
                        "Ringkasan per shift menghitung palet lanjutan "
                        "di setiap shift yang mengerjakannya")
        legend.setObjectName("hint")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)
        layout.addLayout(header)
        layout.addWidget(self.filter_card)
        layout.addWidget(kpi_grid)
        layout.addWidget(tabs, 1)
        layout.addWidget(actions)
        layout.addWidget(legend)

        refresh_btn.clicked.connect(self.refresh)
        self.search.returnPressed.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self.edit_btn.clicked.connect(self.edit_selected)
        self.hold_btn.clicked.connect(lambda: self.change_status("HOLD"))
        self.ok_btn.clicked.connect(lambda: self.change_status("OK"))
        self.reprint_btn.clicked.connect(lambda: self.reprint(None))
        self.close_partial_btn.clicked.connect(self.close_partial)
        self.export_detail_btn.clicked.connect(self.export_detail)
        self.export_summary_btn.clicked.connect(self.export_summary)
        self._reload_product_filter()
        self.refresh()

    # ---------------------------------------------------------------- responsif
    def _set_filters_visible(self, visible):
        self.filter_card.setVisible(visible)
        self.filter_toggle.setText("Sembunyikan filter" if visible else "Tampilkan filter")

    def _toggle_filters(self):
        self._filters_user_toggled = True
        self._set_filters_visible(not self.filter_card.isVisible())

    def _apply_column_visibility(self):
        """Kolom pelengkap disembunyikan otomatis di layar sempit; sisanya bisa digulir."""
        width, hidden = self.width(), set()
        if width < 1150:
            hidden |= {"Catatan", "Terakhir diubah", "Tercetak"}
        if width < 950:
            hidden |= {"Exp", "Kode", "Rincian Shift"}
        if width < 760:
            hidden |= {"Operator", "Group"}
        for index, name in enumerate(DETAIL_HEADERS):
            self.table.setColumnHidden(index, name in hidden)

    def _render_kpis(self):
        size = 16 if self.width() < 800 else 22
        for key, (label, caption) in self.cards.items():
            label.setText(f"<span style='font-size:11px'>{caption}</span><br>"
                          f"<span style='font-size:{size}px;font-weight:bold'>{self._kpi_values.get(key, 0):,}</span>")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_column_visibility()
        self._render_kpis()
        if not self._filters_user_toggled:  # layar pendek: filter otomatis dilipat
            self._set_filters_visible(self.height() >= 640)

    # ---------------------------------------------------------------- data
    def _reload_product_filter(self):
        current = self.product.currentText()
        self.product.blockSignals(True)
        self.product.clear()
        self.product.addItems(["Semua produk", *list_pallet_products()])
        index = self.product.findText(current)
        self.product.setCurrentIndex(max(0, index))
        self.product.blockSignals(False)
        current_line = self.line.currentText()
        self.line.blockSignals(True)
        self.line.clear()
        self.line.addItems(["Semua line", *list_pallet_lines()])
        self.line.setCurrentIndex(max(0, self.line.findText(current_line)))
        self.line.blockSignals(False)

    def current_filters(self):
        return {
            "date_from": self.date_from.date().toString("yyyy-MM-dd"),
            "date_to": self.date_to.date().toString("yyyy-MM-dd"),
            "shift": self.shift.currentText() if self.shift.currentIndex() > 0 else None,
            "line": self.line.currentText() if self.line.currentIndex() > 0 else None,
            "status": self.status.currentText() if self.status.currentIndex() > 0 else None,
            "product": self.product.currentText() if self.product.currentIndex() > 0 else None,
            "text": self.search.text().strip() or None,
        }

    def refresh(self):
        if not self.staff:  # operator selalu terkunci ke hari produksi berjalan
            today = QDate.fromString(production_context()[0], "yyyy-MM-dd")
            self.date_from.setDate(today.addDays(-OPERATOR_SCOPE_DAYS))
            self.date_to.setDate(today.addDays(OPERATOR_SCOPE_DAYS))
        self._reload_product_filter()
        filters = self.current_filters()
        try:
            self.rows = list_pallets(filters)
            summary = summarize_pallets(filters)
        except Exception as exc:
            QMessageBox.critical(self, "Kesalahan", str(exc))
            return

        selected_id = self._selected_id()
        self.table.setRowCount(len(self.rows))
        for r, rec in enumerate(self.rows):
            hold = rec["status"] == "HOLD"
            bg = RED if hold else (YELLOW if rec["printed_count"] == 0 else None)
            values = [
                (rec["production_date_display"], False), (rec["shift_text"], True), (rec["line_name"], True), (rec["group_text"], True), (rec["batch_no"], True),
                (f"{rec['pallet_number']:03d}", True),
                (f"{rec['carton_start']} – {rec['carton_end']}", True), (f"{rec['carton_quantity']} / {rec['capacity']}" if rec["is_partial"] else rec["carton_quantity"], True),
                (rec["breakdown_text"], False), (rec.get("identity_breakdown_text", ""), False),
                (rec["product_name"], False), (rec["production_code"], False), (rec["exp_date"], True),
                (rec["operator_text"], False), (rec["status"], True), (rec["note_text"], False),
                (rec["printed_count"], True), (rec["updated_at"] or "", False),
            ]
            for c, (value, center) in enumerate(values):
                self.table.setItem(r, c, _item(value, center, bold=(DETAIL_HEADERS[c] == "Status"), background=bg))
            self.table.item(r, 0).setData(Qt.ItemDataRole.UserRole, rec["id"])
            if rec["id"] == selected_id:
                self.table.selectRow(r)

        self.summary_table.setRowCount(len(summary))
        for r, row in enumerate(summary):
            for c, v in enumerate(summary_values(row)):
                self.summary_table.setItem(r, c, _item(v, center=c >= 4))

        holds = [x for x in self.rows if x["status"] == "HOLD"]
        values = {"pallets": len(self.rows), "cartons": sum(x["carton_quantity"] for x in self.rows),
                  "ok": len(self.rows) - len(holds), "hold": len(holds),
                  "hold_cartons": sum(x["carton_quantity"] for x in holds)}
        self._kpi_values = values
        self._render_kpis()
        self._update_buttons()

    # ---------------------------------------------------------------- pilihan
    def _selected_id(self):
        row = self.table.currentRow()
        item = self.table.item(row, 0) if row >= 0 else None
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _selected_record(self):
        pallet_id = self._selected_id()
        return get_pallet(pallet_id) if pallet_id else None

    def _update_buttons(self):
        rec = self._selected_record()
        has = rec is not None
        self.edit_btn.setEnabled(has)
        self.hold_btn.setEnabled(has and rec["status"] == "OK")
        self.ok_btn.setEnabled(has and rec["status"] == "HOLD")
        self.reprint_btn.setEnabled(has)
        self.close_partial_btn.setEnabled(has and rec["is_partial"])

    # ---------------------------------------------------------------- aksi
    def change_status(self, new_status):
        rec = self._selected_record()
        if not rec:
            return
        prompt = "Alasan HOLD:" if new_status == "HOLD" else "Catatan pengecekan (alasan menjadi OK):"
        note, ok = QInputDialog.getText(self, f"Ubah status ke {new_status}",
                                        f"PALET {rec['pallet_number']:03d} — {prompt}")
        if not ok:
            return
        try:
            rec = set_pallet_status(rec["id"], new_status, note, self.user)
        except Exception as exc:
            QMessageBox.warning(self, "Tidak dapat mengubah status", str(exc))
            return
        self.refresh()
        answer = QMessageBox.question(
            self, "Ganti label fisik?",
            f"Status PALET {rec['pallet_number']:03d} kini {new_status}.\n"
            "Label di palet masih menampilkan status lama. Cetak ulang label sekarang?")
        if answer == QMessageBox.StandardButton.Yes:
            self.reprint(rec)

    def close_partial(self):
        rec = self._selected_record()
        if not rec or not rec["is_partial"]:
            return
        reason, ok = QInputDialog.getText(
            self, "Tutup palet parsial",
            f"PALET {rec['pallet_number']:03d} baru {rec['carton_quantity']} dari {rec['capacity']} karton.\n"
            "Alasan palet dibiarkan parsial (mis. ganti produk, produksi berhenti):")
        if not ok:
            return
        restart = QMessageBox.question(
            self, "Mulai penomoran dari awal?",
            "Mulai penomoran palet dan karton dari awal (PALET 001) untuk palet berikutnya di line ini?\n\n"
            "Pilih Ya bila berganti batch (mis. exp date / kode / produk berbeda).",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes
        try:
            close_partial_pallet(rec["id"], reason, self.user, restart_numbering=restart)
        except Exception as exc:
            QMessageBox.warning(self, "Tidak dapat menutup", str(exc))
            return
        self.refresh()
        QMessageBox.information(self, "Selesai", "Palet ditutup sebagai parsial. Palet baru kini boleh dibuat di line ini.")

    def edit_selected(self):
        rec = self._selected_record()
        if not rec:
            return
        dialog = PalletEditDialog(rec, is_last_pallet(rec["id"]), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            rec = update_pallet(rec["id"], dialog.changes(), dialog.reason_text(), self.user)
        except Exception as exc:
            QMessageBox.warning(self, "Gagal menyimpan", str(exc))
            return
        self.refresh()
        answer = QMessageBox.question(self, "Data diperbarui",
                                      "Data dan QR sudah diperbarui. Cetak ulang label sekarang?")
        if answer == QMessageBox.StandardButton.Yes:
            self.reprint(rec)

    def reprint(self, rec):
        rec = rec or self._selected_record()
        if not rec:
            return
        try:
            assert_can_reprint(rec, self.user)
        except PermissionError as exc:
            QMessageBox.warning(self, "Tidak diizinkan", str(exc))
            return
        print_record = rec
        segments = rec.get("segments", [])
        identities = {(x.get("product_name"), x.get("production_code"), x.get("exp_date")) for x in segments}
        if len(identities) > 1:
            choices = [f"Karton {x['carton_start']}-{x['carton_end']} | {x['product_name']} | "
                       f"{x['production_code']} | Exp {x['exp_date']}" for x in segments]
            selected, ok = QInputDialog.getItem(self, "Pilih label untuk dicetak ulang",
                                                "Palet ini memiliki beberapa identitas produksi:", choices, 0, False)
            if not ok:
                return
            segment = segments[choices.index(selected)]
            print_record = label_record(rec, segment_seq=segment["seq"])
        copies, ok = QInputDialog.getInt(self, "Cetak ulang", "Jumlah salinan:", 1, 1, 999)
        if not ok:
            return
        printer = ask_printer(self)
        if printer is None:
            return
        try:
            paint_labels(printer, print_record, get_label_header(), copies)
            mark_printed(rec["id"], copies, self.user, reprint=True)
        except Exception as exc:
            QMessageBox.critical(self, "Cetak gagal", str(exc))
            return
        self.refresh()
        QMessageBox.information(self, "Selesai", f"PALET {rec['pallet_number']:03d} dicetak ulang ({copies} salinan).")

    # ---------------------------------------------------------------- export laporan (A4 .xlsx / .csv)
    def _range_label(self):
        f = self.current_filters()
        return f"{f['date_from']}_sd_{f['date_to']}"

    def _periode_text(self):
        return f"{self.date_from.date().toString('dd-MM-yyyy')} s/d {self.date_to.date().toString('dd-MM-yyyy')}"

    def _save_report(self, dialog_title, default_name, headers, rows, report_title, sheet_name, landscape=True):
        path, selected_filter = QFileDialog.getSaveFileName(
            self, dialog_title, default_name, "Excel A4 (*.xlsx);;CSV (*.csv)")
        if not path:
            return

        use_csv = path.lower().endswith(".csv") or (
            not path.lower().endswith(".xlsx") and "CSV" in selected_filter)
        if use_csv and not path.lower().endswith(".csv"):
            path += ".csv"
        elif not use_csv and not path.lower().endswith(".xlsx"):
            path += ".xlsx"

        try:
            if use_csv:
                write_csv(path, headers, rows)
            else:
                write_xlsx_a4(path=path, headers=headers, rows=rows, title=report_title,
                              subtitle=f"Periode: {self._periode_text()}", sheet_name=sheet_name,
                              landscape=landscape)
        except Exception as exc:
            QMessageBox.critical(self, "Export gagal", str(exc))
            return

        QMessageBox.information(self, "Export", f"{len(rows)} baris disimpan ke:\n{path}")

    def export_detail(self):
        """File 1: satu baris = satu palet."""
        rows = list_pallets(self.current_filters(), limit=100_000)
        if not rows:
            QMessageBox.information(self, "Export", "Tidak ada data untuk diexport.")
            return
        data = [detail_values(r) for r in rows]
        self._save_report(
            dialog_title="Simpan riwayat palet",
            default_name=f"riwayat_palet_{self._range_label()}.xlsx",
            headers=DETAIL_EXPORT_HEADERS, rows=data,
            report_title="RIWAYAT PRODUKSI PER PALET", sheet_name="Riwayat Palet", landscape=True)

    def export_summary(self):
        """File 2: satu baris = satu kombinasi tanggal, shift, line, dan produk."""
        summary = summarize_pallets(self.current_filters())
        if not summary:
            QMessageBox.information(self, "Export", "Tidak ada data untuk diexport.")
            return
        self._save_report(
            dialog_title="Simpan ringkasan shift",
            default_name=f"ringkasan_shift_{self._range_label()}.xlsx",
            headers=SUMMARY_HEADERS, rows=[summary_values(s) for s in summary],
            report_title="RINGKASAN PRODUKSI PER SHIFT", sheet_name="Ringkasan Shift", landscape=False)

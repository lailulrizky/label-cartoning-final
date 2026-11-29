from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core.print_queue import (
    clear_queue,
    list_queue,
    queue_summary,
    remove_from_queue,
    update_queue_copies,
)
from database import get_label_header, mark_printed
from ui.printing import run_queued_print_job
from ui.widgets import Card, button


class PrintQueuePage(QWidget):
    """Halaman pengelolaan & pencetakan antrean label (grid A4 2x4)."""

    queue_changed = Signal()
    print_completed = Signal()

    def __init__(self, user, parent=None):
        super().__init__(parent)
        self.user = user

        self.summary_label = QLabel("Antrean kosong.")
        self.summary_label.setObjectName("infoChip")

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            ["ID", "Palet", "Karton", "Produk & Kode", "Salinan", "Operator"]
        )
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)

        self.add_copy_btn = button("+1 Salinan")
        self.sub_copy_btn = button("-1 Salinan")
        self.remove_btn = button("Hapus Item")
        self.clear_btn = button("Kosongkan Antrean")
        self.print_all_btn = button("Cetak Semua Antrean", "success")

        top_bar = QHBoxLayout()
        top_bar.addWidget(self.summary_label, 1)
        top_bar.addWidget(self.add_copy_btn)
        top_bar.addWidget(self.sub_copy_btn)
        top_bar.addWidget(self.remove_btn)
        top_bar.addWidget(self.clear_btn)

        card = Card("Antrean Cetak Label (Otomatis Disusun 8 Label / Lembar A4)")
        card.body.addLayout(top_bar)
        card.body.addWidget(self.table, 1)

        bottom_bar = QHBoxLayout()
        bottom_bar.addStretch(1)
        bottom_bar.addWidget(self.print_all_btn)

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)
        root.addWidget(card, 1)
        root.addLayout(bottom_bar)

        self.add_copy_btn.clicked.connect(lambda: self._adjust_copies(1))
        self.sub_copy_btn.clicked.connect(lambda: self._adjust_copies(-1))
        self.remove_btn.clicked.connect(self._remove_selected)
        self.clear_btn.clicked.connect(self._clear_all)
        self.print_all_btn.clicked.connect(self.print_all_queue)

        self.refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self):
        items = list_queue()
        summary = queue_summary()
        total_items = summary["items"]
        total_labels = summary["labels"]
        pages = (total_labels + 7) // 8 if total_labels else 0

        if total_items == 0:
            self.summary_label.setText("Antrean kosong — belum ada label siap cetak.")
        else:
            self.summary_label.setText(
                f"Total: {total_items} item · {total_labels} label (estimasi {pages} lembar A4)"
            )

        has_items = total_items > 0
        self.print_all_btn.setEnabled(has_items)
        self.clear_btn.setEnabled(has_items)
        self.add_copy_btn.setEnabled(has_items)
        self.sub_copy_btn.setEnabled(has_items)
        self.remove_btn.setEnabled(has_items)

        self.table.setRowCount(len(items))
        for row_idx, item in enumerate(items):
            data = item["data"]
            pallet_txt = f"PALET {int(data.get('pallet_number', 0)):03d}"
            carton_txt = (
                f"{int(data.get('carton_start', 0)):03d} - "
                f"{int(data.get('carton_end', 0)):03d}"
            )
            prod_txt = f"{data.get('product_name', '-')} ({data.get('production_code', '-')})"

            cells = [
                str(item["id"]),
                pallet_txt,
                carton_txt,
                prod_txt,
                f"{item['copies']} lbr",
                item.get("added_by") or data.get("operator", "-"),
            ]
            for col_idx, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                if col_idx in (0, 1, 2, 4):
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.table.setItem(row_idx, col_idx, cell)

    def _selected_item(self):
        row = self.table.currentRow()
        if row < 0:
            return None
        queue_id = int(self.table.item(row, 0).text())
        copies_text = self.table.item(row, 4).text().split()[0]
        return queue_id, int(copies_text)

    def _adjust_copies(self, delta):
        sel = self._selected_item()
        if not sel:
            QMessageBox.information(self, "Pilih Item", "Pilih baris antrean terlebih dahulu.")
            return
        queue_id, current_copies = sel
        new_copies = current_copies + delta
        if new_copies < 1:
            return
        update_queue_copies(queue_id, new_copies)
        self.refresh()
        self.queue_changed.emit()

    def _remove_selected(self):
        sel = self._selected_item()
        if not sel:
            QMessageBox.information(self, "Pilih Item", "Pilih baris antrean terlebih dahulu.")
            return
        remove_from_queue(sel[0])
        self.refresh()
        self.queue_changed.emit()

    def _clear_all(self):
        ans = QMessageBox.question(
            self, "Kosongkan Antrean", "Hapus semua item dari antrean cetak?"
        )
        if ans == QMessageBox.StandardButton.Yes:
            clear_queue()
            self.refresh()
            self.queue_changed.emit()

    def print_all_queue(self):
        self.print_all_btn.setEnabled(False)
        try:
            result = run_queued_print_job(self, get_label_header())
            status = result.get("status")

            if status == "EMPTY":
                QMessageBox.information(
                    self, "Antrean Kosong", "Tidak ada label di antrean untuk dicetak."
                )
            elif status == "CANCELLED":
                QMessageBox.information(
                    self,
                    "Dibatalkan",
                    "Pencetakan dibatalkan. Semua item tetap tersimpan di antrean.",
                )
            elif status == "SUBMITTED":
                for item in result.get("items_detail", []):
                    if item.get("source_id"):
                        mark_printed(item["source_id"], item["copies"], self.user)
                self.print_completed.emit()
                QMessageBox.information(
                    self,
                    "Cetak Antrean Selesai",
                    f"Berhasil mencetak {result.get('items', 0)} item dari antrean.",
                )
        except Exception as exc:
            QMessageBox.critical(
                self,
                "Gagal Mencetak",
                f"Terjadi kesalahan saat mencetak:\n{exc}\n\nItem telah dikembalikan ke antrean.",
            )
        finally:
            self.refresh()
            self.queue_changed.emit()
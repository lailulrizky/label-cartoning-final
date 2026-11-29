"""Dashboard admin: pengguna, produk, line, pengaturan label, log aktivitas."""
from datetime import datetime

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QGuiApplication, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMessageBox,
                               QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget)

from core.code_images import build_qr_data
from core.label_renderer import render_label_image
from core.security import ROLE_LABELS
from database import (ROLES, add_line, backup_database, check_integrity, create_user, get_settings, list_audit,
                      list_backups, list_lines, list_products, list_users, restore_database, save_settings as _save_settings,
                      set_line_active, unlock_user,
                      production_context, reset_password, save_product, save_settings, update_user)
from ui.reports_page import _item, _table
from ui.widgets import button, make_form, scroll_wrap


def _yes_no(value):
    return "Ya" if value else "Tidak"


def _lock_text(user):
    until = user.get("locked_until")
    if until and until > datetime.now().strftime("%Y-%m-%d %H:%M:%S"):
        return f"Ya (s.d. {until[11:16]})"
    return "-"


def _button_row(*buttons):
    row = QHBoxLayout()
    for b in buttons:
        row.addWidget(b)
    row.addStretch(1)
    return row


class UserDialog(QDialog):
    def __init__(self, record=None, parent=None):
        super().__init__(parent)
        self.record = record
        self.setWindowTitle("Ubah Pengguna" if record else "Tambah Pengguna")
        self.setMinimumWidth(340)
        self.username = QLineEdit(record["username"] if record else "")
        self.username.setEnabled(record is None)
        self.full_name = QLineEdit(record["full_name"] if record else "")
        self.role = QComboBox()
        for role in ROLES:
            self.role.addItem(ROLE_LABELS[role], role)
        if record:
            self.role.setCurrentIndex(ROLES.index(record["role"]))
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("Password sementara (min. 8 karakter)")
        self.active = QCheckBox("Akun aktif")
        self.active.setChecked(bool(record["active"]) if record else True)

        form = make_form()
        form.addRow("Username:", self.username)
        form.addRow("Nama lengkap:", self.full_name)
        form.addRow("Peran:", self.role)
        if record is None:
            form.addRow("Password:", self.password)
        else:
            form.addRow("", self.active)
        save, cancel = button("Simpan", "primary"), button("Batal")
        save.setDefault(True)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)
        save.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)


class ProductDialog(QDialog):
    def __init__(self, record=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Ubah Produk" if record else "Daftarkan Produk")
        self.setMinimumWidth(340)
        self.name = QLineEdit(record["name"] if record else "")
        self.qty = QSpinBox()
        self.qty.setRange(1, 9999)
        self.qty.setValue(record["default_carton_qty"] if record else 150)
        self.active = QCheckBox("Produk aktif (tampil di form operator)")
        self.active.setChecked(bool(record["active"]) if record else True)
        note = QLabel("Exp. date diisi manual oleh operator saat membuat label.")
        note.setObjectName("hint")

        form = make_form()
        form.addRow("Nama produk:", self.name)
        form.addRow("Jumlah karton per palet (default):", self.qty)
        form.addRow("", note)
        form.addRow("", self.active)
        save, cancel = button("Simpan", "primary"), button("Batal")
        save.setDefault(True)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addLayout(buttons)
        save.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)


class UsersTab(QWidget):
    def __init__(self, admin, parent=None):
        super().__init__(parent)
        self.admin = admin
        self.table = _table(["Username", "Nama", "Peran", "Aktif", "Terkunci", "Login terakhir"])
        add, edit, reset = button("Tambah"), button("Ubah"), button("Reset Password")
        unlock = button("Buka Kunci", tooltip="Buka kunci akun yang terkunci karena salah password berulang")
        layout = QVBoxLayout(self)
        layout.addLayout(_button_row(add, edit, reset, unlock))
        layout.addWidget(self.table, 1)
        unlock.clicked.connect(self.unlock)
        add.clicked.connect(self.add_user)
        edit.clicked.connect(self.edit_user)
        reset.clicked.connect(self.reset_pw)
        self.users = []
        self.refresh()

    def refresh(self):
        self.users = list_users()
        self.table.setRowCount(len(self.users))
        for r, u in enumerate(self.users):
            for c, v in enumerate([u["username"], u["full_name"], ROLE_LABELS[u["role"]],
                                   _yes_no(u["active"]), _lock_text(u), u["last_login"] or "-"]):
                self.table.setItem(r, c, _item(v))

    def _selected(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Pilih pengguna", "Pilih satu pengguna pada tabel.")
            return None
        return self.users[row]

    def add_user(self):
        dialog = UserDialog(parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            create_user(dialog.username.text(), dialog.full_name.text(), dialog.role.currentData(),
                        dialog.password.text(), self.admin)
        except Exception as exc:
            QMessageBox.warning(self, "Gagal", str(exc))
            return
        self.refresh()

    def edit_user(self):
        user = self._selected()
        if not user:
            return
        dialog = UserDialog(user, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            update_user(user["id"], dialog.full_name.text(), dialog.role.currentData(),
                        dialog.active.isChecked(), self.admin)
        except Exception as exc:
            QMessageBox.warning(self, "Gagal", str(exc))
            return
        self.refresh()

    def unlock(self):
        user = self._selected()
        if not user:
            return
        try:
            unlock_user(user["id"], self.admin)
        except Exception as exc:
            QMessageBox.warning(self, "Gagal", str(exc))
            return
        self.refresh()

    def reset_pw(self):
        user = self._selected()
        if not user:
            return
        password, ok = QInputDialog.getText(self, "Reset Password",
                                            f"Password sementara untuk {user['username']}:",
                                            QLineEdit.EchoMode.Password)
        if not ok:
            return
        try:
            reset_password(user["id"], password, self.admin)
        except Exception as exc:
            QMessageBox.warning(self, "Gagal", str(exc))
            return
        QMessageBox.information(self, "Berhasil", "Password direset. Pengguna wajib menggantinya saat login.")


class ProductsTab(QWidget):
    def __init__(self, admin, parent=None):
        super().__init__(parent)
        self.admin = admin
        self.table = _table(["Produk", "Karton / palet", "Aktif"])
        add, edit = button("Daftarkan Produk"), button("Ubah")
        layout = QVBoxLayout(self)
        layout.addLayout(_button_row(add, edit))
        layout.addWidget(self.table, 1)
        add.clicked.connect(lambda: self.open_dialog(None))
        edit.clicked.connect(self.edit_selected)
        self.products = []
        self.refresh()

    def refresh(self):
        self.products = list_products()
        self.table.setRowCount(len(self.products))
        for r, p in enumerate(self.products):
            for c, v in enumerate([p["name"], p["default_carton_qty"], _yes_no(p["active"])]):
                self.table.setItem(r, c, _item(v, center=c > 0))

    def edit_selected(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Pilih produk", "Pilih satu produk pada tabel.")
            return
        self.open_dialog(self.products[row])

    def open_dialog(self, record):
        dialog = ProductDialog(record, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            save_product(record["id"] if record else None, dialog.name.text(), dialog.qty.value(),
                         dialog.active.isChecked(), self.admin)
        except Exception as exc:
            QMessageBox.warning(self, "Gagal", str(exc))
            return
        self.refresh()


class LinesTab(QWidget):
    def __init__(self, admin, parent=None):
        super().__init__(parent)
        self.admin = admin
        self.table = _table(["Line", "Aktif"])
        add, toggle = button("Tambah Line"), button("Aktifkan / Nonaktifkan")
        note = QLabel("Operator memilih line aktif saat membuat label. Nama line tidak dapat diganti "
                      "agar riwayat label tetap konsisten; line yang tidak dipakai cukup dinonaktifkan.")
        note.setWordWrap(True)
        note.setObjectName("hint")
        layout = QVBoxLayout(self)
        layout.addLayout(_button_row(add, toggle))
        layout.addWidget(note)
        layout.addWidget(self.table, 1)
        add.clicked.connect(self.add)
        toggle.clicked.connect(self.toggle)
        self.items = []
        self.refresh()

    def refresh(self):
        self.items = list_lines()
        self.table.setRowCount(len(self.items))
        for r, line in enumerate(self.items):
            self.table.setItem(r, 0, _item(line["name"]))
            self.table.setItem(r, 1, _item(_yes_no(line["active"]), center=True))

    def add(self):
        name, ok = QInputDialog.getText(self, "Tambah Line", "Nama line (mis. PACK-P2):")
        if not ok:
            return
        try:
            add_line(name, self.admin)
        except Exception as exc:
            QMessageBox.warning(self, "Gagal", str(exc))
            return
        self.refresh()

    def toggle(self):
        row = self.table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Pilih line", "Pilih satu line pada tabel.")
            return
        line = self.items[row]
        try:
            set_line_active(line["id"], not line["active"], self.admin)
        except Exception as exc:
            QMessageBox.warning(self, "Gagal", str(exc))
            return
        self.refresh()


class SettingsTab(QWidget):
    def __init__(self, admin, parent=None):
        super().__init__(parent)
        self.admin = admin
        settings = get_settings()
        self.company = QLineEdit(settings.get("company_name", ""))
        self.division = QLineEdit(settings.get("division_name", ""))
        self.logo = QLineEdit(settings.get("logo_path", ""))
        self.logo.setPlaceholderText("Kosong = assets/company_logo.png (bila ada)")
        browse = button("Pilih…")
        logo_row = QHBoxLayout()
        logo_row.addWidget(self.logo, 1)
        logo_row.addWidget(browse)

        form = make_form()
        form.addRow("Nama perusahaan (header label):", self.company)
        form.addRow("Teks cadangan header (dipakai bila line kosong):", self.division)
        form.addRow("File logo (hitam-putih disarankan):", logo_row)
        save, preview = button("Simpan"), button("Preview Label Contoh")
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.addLayout(form)
        layout.addLayout(_button_row(save, preview))
        layout.addStretch(1)
        outer = QVBoxLayout(self)  # bisa digulir di layar pendek
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll_wrap(content))
        browse.clicked.connect(self.pick_logo)
        save.clicked.connect(self.save)
        preview.clicked.connect(self.show_preview)

    def pick_logo(self):
        path, _ = QFileDialog.getOpenFileName(self, "Pilih logo", "", "Gambar (*.png *.jpg *.jpeg *.bmp)")
        if path:
            self.logo.setText(path)

    def _header(self):
        return {"company": self.company.text().strip(), "division": self.division.text().strip(),
                "logo_path": self.logo.text().strip()}

    def save(self):
        h = self._header()
        if not h["company"]:
            QMessageBox.warning(self, "Wajib", "Nama perusahaan wajib diisi.")
            return
        save_settings({"company_name": h["company"], "division_name": h["division"],
                       "logo_path": h["logo_path"]}, self.admin)
        QMessageBox.information(self, "Tersimpan", "Pengaturan label disimpan.")

    def show_preview(self):
        data = {"production_date": "2026-11-20", "production_date_display": "20-11-2026",
                "shift": "Shift 1", "line_name": "PACK-P1", "group_name": "A", "production_code": "B2611-01",
                "exp_date": "20-11-2027", "product_name": "Contoh Produk 20g", "operator": "Nama Operator",
                "carton_quantity": 150, "pallet_number": 3, "carton_start": 301, "carton_end": 450,
                "status": "OK"}
        data["qr_data"] = build_qr_data(data)
        image = render_label_image(data, self._header(), 1000)
        dialog = QDialog(self)
        dialog.setWindowTitle("Preview label contoh (100 × 50 mm)")
        label = QLabel()
        width = min(1000, int(QGuiApplication.primaryScreen().availableGeometry().width() * 0.8))
        label.setPixmap(QPixmap.fromImage(image).scaledToWidth(width, Qt.TransformationMode.SmoothTransformation))
        QVBoxLayout(dialog).addWidget(label)
        dialog.exec()


class BackupTab(QWidget):
    """Cadangan database: manual, otomatis harian, dan pemulihan. Simpan salinan di lokasi LAIN (flashdisk/server)."""

    def __init__(self, admin, parent=None):
        super().__init__(parent)
        self.admin = admin
        self.folder = QLineEdit(get_settings().get("backup_dir", ""))
        self.folder.setPlaceholderText("Kosong = folder data/backups di komputer ini")
        browse = button("Pilih folder…")
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)
        form = make_form()
        form.addRow("Folder cadangan:", folder_row)
        note = QLabel("Cadangan otomatis dibuat satu kali per hari (30 terbaru disimpan). Disarankan memilih folder di "
                      "flashdisk/komputer lain, karena cadangan di disk yang sama tidak melindungi dari kerusakan disk.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        backup_btn = button("Cadangkan Sekarang", "primary")
        check_btn = button("Periksa Integritas")
        restore_btn = button("Pulihkan dari Cadangan…", "danger")
        self.table = _table(["Berkas cadangan", "Ukuran (MB)"])
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addLayout(_button_row(backup_btn, check_btn, restore_btn))
        layout.addWidget(self.status)
        layout.addWidget(self.table, 1)
        browse.clicked.connect(self.choose_folder)
        self.folder.editingFinished.connect(self.save_folder)
        backup_btn.clicked.connect(self.backup_now)
        check_btn.clicked.connect(self.check)
        restore_btn.clicked.connect(self.restore)
        self.refresh()

    def refresh(self):
        files = list(reversed(list_backups()))
        self.table.setRowCount(len(files))
        for r, f in enumerate(files):
            self.table.setItem(r, 0, _item(f.name))
            self.table.setItem(r, 1, _item(f"{f.stat().st_size / 1e6:.1f}", center=True))

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "Pilih folder cadangan", self.folder.text())
        if path:
            self.folder.setText(path)
            self.save_folder()

    def save_folder(self):
        try:
            _save_settings({"backup_dir": self.folder.text().strip()}, self.admin)
        except Exception as exc:
            QMessageBox.warning(self, "Gagal", str(exc))
            return
        self.refresh()

    def backup_now(self):
        try:
            path = backup_database()
        except Exception as exc:
            self.status.setText(f"Cadangan GAGAL: {exc}")
            return
        self.status.setText(f"Cadangan berhasil: {path}")
        self.refresh()

    def check(self):
        ok, message = check_integrity()
        self.status.setText("Database sehat (integrity_check: ok)." if ok else f"DATABASE RUSAK: {message}")

    def restore(self):
        path, _ = QFileDialog.getOpenFileName(self, "Pilih berkas cadangan", self.folder.text(), "Cadangan (labels_*.db)")
        if not path:
            return
        answer = QMessageBox.question(
            self, "Pulihkan database?",
            "Seluruh data saat ini akan DIGANTI dengan isi cadangan (data setelah waktu cadangan akan hilang dari "
            "aplikasi; berkas lama tetap disimpan sebagai labels.db.rusak_...).\n\nTutup aplikasi di komputer lain "
            "yang memakai database ini sebelum melanjutkan.\n\nLanjutkan?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            restore_database(path)
        except Exception as exc:
            QMessageBox.critical(self, "Pemulihan gagal", str(exc))
            return
        QMessageBox.information(self, "Selesai", "Database dipulihkan. Tutup lalu buka kembali aplikasi.")
        self.status.setText("Database dipulihkan dari cadangan. Silakan restart aplikasi.")


class AuditTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.table = _table(["Waktu", "User", "Aksi", "ID Palet", "Detail"])
        refresh = button("Muat ulang")
        layout = QVBoxLayout(self)
        layout.addLayout(_button_row(refresh, QLabel("500 aktivitas terakhir")))
        layout.addWidget(self.table, 1)
        refresh.clicked.connect(self.refresh)
        self.refresh()

    def refresh(self):
        rows = list_audit(500)
        self.table.setRowCount(len(rows))
        for r, a in enumerate(rows):
            for c, v in enumerate([a["ts"], a["username"], a["action"], a["pallet_id"] or "", a["detail"]]):
                self.table.setItem(r, c, _item(v))


class AdminPage(QTabWidget):
    def __init__(self, admin, parent=None):
        super().__init__(parent)
        self.addTab(UsersTab(admin), "Pengguna")
        self.addTab(ProductsTab(admin), "Produk")
        self.addTab(LinesTab(admin), "Line Produksi")
        self.addTab(SettingsTab(admin), "Pengaturan Label")
        self.addTab(BackupTab(admin), "Cadangan")
        self.audit = AuditTab()
        self.addTab(self.audit, "Log Aktivitas")
        self.currentChanged.connect(lambda i: self.audit.refresh() if self.widget(i) is self.audit else None)

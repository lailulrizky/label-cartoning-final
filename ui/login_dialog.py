from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout)

from database import AccountLocked, authenticate, change_password


def _password_edit(placeholder):
    edit = QLineEdit()
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    edit.setPlaceholderText(placeholder)
    return edit


class LoginDialog(QDialog):
    """Tiga portal login terpisah. Akun hanya bisa masuk lewat portal sesuai perannya."""

    PORTALS = (("operator", "Operator"), ("supervisor", "Supervisor"), ("admin", "Admin"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.user = None
        self.role = "operator"
        self.setWindowTitle("Login — Label Printer System")
        self.setMinimumWidth(320)
        self.resize(420, 380)

        title = QLabel("LABEL PRINTER SYSTEM")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setObjectName("pageTitle")

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        portal_row = QHBoxLayout()
        self.portal_buttons = {}
        for role, label in self.PORTALS:
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty("portal", "true")
            self.group.addButton(button)
            self.portal_buttons[role] = button
            portal_row.addWidget(button)
            button.clicked.connect(lambda _checked=False, r=role: self.select_portal(r))

        self.heading = QLabel()
        self.heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.heading.setObjectName("cardTitle")
        self.username = QLineEdit()
        self.username.setPlaceholderText("Username")
        self.password = _password_edit("Password")
        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        self.hint = QLabel("Lupa password? Hubungi admin untuk reset password.")
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Username:", self.username)
        form.addRow("Password:", self.password)

        login_btn = QPushButton("Masuk")
        login_btn.setProperty("variant", "primary")
        login_btn.setDefault(True)
        exit_btn = QPushButton("Keluar")
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(exit_btn)
        buttons.addWidget(login_btn)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addLayout(portal_row)
        layout.addWidget(self.heading)
        layout.addLayout(form)
        layout.addWidget(self.error)
        layout.addWidget(self.hint)
        layout.addLayout(buttons)

        login_btn.clicked.connect(self.attempt)
        exit_btn.clicked.connect(self.reject)
        self.username.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self.attempt)
        self.select_portal("operator")

    def select_portal(self, role):
        self.role = role
        self.portal_buttons[role].setChecked(True)
        label = dict(self.PORTALS)[role]
        self.heading.setText(f"Login {label}")
        self.hint.setVisible(role != "admin")
        self.error.clear()
        self.username.clear()
        self.password.clear()
        self.username.setFocus()

    def attempt(self):
        username, password = self.username.text().strip(), self.password.text()
        if not username or not password:
            self.error.setText("Username dan password wajib diisi.")
            return
        try:
            user = authenticate(username, password, self.role)
        except AccountLocked as exc:
            self.error.setText(str(exc))
            self.password.clear()
            return
        except Exception as exc:
            self.error.setText(f"Gagal mengakses database: {exc}")
            return
        if user is None:
            label = dict(self.PORTALS)[self.role]
            self.error.setText(f"Username/password salah, akun nonaktif, atau bukan akun {label}.")
            self.password.clear()
            self.password.setFocus()
            return
        self.user = user
        self.accept()


class ChangePasswordDialog(QDialog):
    def __init__(self, user, forced=False, parent=None):
        super().__init__(parent)
        self.user = user
        self.forced = forced
        self.setWindowTitle("Ganti Password")
        self.setMinimumWidth(380)

        self.old = _password_edit("Password lama")
        self.new = _password_edit("Minimal 8 karakter")
        self.confirm = _password_edit("Ulangi password baru")
        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.setWordWrap(True)

        layout = QVBoxLayout(self)
        if forced:
            layout.addWidget(QLabel("Anda wajib mengganti password sebelum melanjutkan."))
        form = QFormLayout()
        if not forced:
            form.addRow("Password lama:", self.old)
        form.addRow("Password baru:", self.new)
        form.addRow("Ulangi:", self.confirm)
        layout.addLayout(form)
        layout.addWidget(self.error)

        save_btn = QPushButton("Simpan")
        save_btn.setProperty("variant", "primary")
        save_btn.setDefault(True)
        cancel_btn = QPushButton("Batal")
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(cancel_btn)
        buttons.addWidget(save_btn)
        layout.addLayout(buttons)
        save_btn.clicked.connect(self.save)
        cancel_btn.clicked.connect(self.reject)

    def save(self):
        if self.new.text() != self.confirm.text():
            self.error.setText("Konfirmasi password tidak sama.")
            return
        try:
            change_password(self.user["id"], self.new.text(),
                            None if self.forced else self.old.text())
        except Exception as exc:
            self.error.setText(str(exc))
            return
        self.accept()

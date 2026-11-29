import logging

from PySide6.QtCore import Qt, QDateTime, QTimer
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (QApplication, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu,
                               QMessageBox, QPushButton, QStackedWidget, QToolButton, QVBoxLayout,
                               QWidget)

from core.print_queue import list_unfinished_jobs, queue_summary, recover_interrupted_job
from core.security import ROLE_LABELS, is_admin, is_staff
from database import ensure_daily_backup, production_context
from ui.admin_page import AdminPage
from ui.login_dialog import ChangePasswordDialog
from ui.print_queue_page import PrintQueuePage
from ui.production_page import ProductionPage
from ui.reports_page import RecordsPage


class MainWindow(QMainWindow):
    """Kerangka bergaya HMI/MES: header status + sidebar navigasi + area halaman.

    - Ukuran jendela mengikuti layar dan bisa diperkecil sampai 640 x 440.
    - Sidebar otomatis mengecil (hanya singkatan) di layar sempit; tombol ☰ untuk mengubah manual.
    Halaman mengikuti peran:
      operator   : Produksi, Antrean Cetak, Riwayat Hari Ini
      supervisor : Produksi, Antrean Cetak, Dashboard & Laporan
      admin      : Produksi, Antrean Cetak, Dashboard & Laporan, Admin
    """
    SIDEBAR_FULL = 190
    SIDEBAR_MINI = 58
    COLLAPSE_BELOW = 1000
    HIDE_CLOCK_BELOW = 820

    def __init__(self, user):
        super().__init__()
        self.user = user
        self.logout_requested = False
        self._collapsed = False
        self._sidebar_user_toggled = False
        self.setWindowTitle(f"Label Printer System — {user['full_name']} ({ROLE_LABELS[user['role']]})")

        screen = QGuiApplication.primaryScreen().availableGeometry()
        self.resize(min(1400, int(screen.width() * 0.92)), min(880, int(screen.height() * 0.92)))
        self.setMinimumSize(640, 440)

        # ---------------- halaman
        self.production = ProductionPage(user)
        self.print_queue = PrintQueuePage(user)
        self.records = RecordsPage(user)
        pages = [
            ("Produksi", "PR", self.production),
            ("Antrean Cetak", "AN", self.print_queue),
            (
                "Dashboard & Laporan" if is_staff(user) else "Riwayat Hari Ini",
                "DB" if is_staff(user) else "RW",
                self.records,
                ),
                ]
        if is_admin(user):
            pages.append(("Admin", "AD", self._wrap_admin(AdminPage(user))))

        self.stack = QStackedWidget()
        self.nav = []
        sidebar_layout_items = []
        for index, (full, short, widget) in enumerate(pages):
            self.stack.addWidget(widget)
            nav_button = QPushButton(full)
            nav_button.setObjectName("navButton")
            nav_button.setCheckable(True)
            nav_button.setAutoExclusive(True)
            nav_button.setToolTip(full)
            nav_button.setCursor(Qt.CursorShape.PointingHandCursor)
            nav_button.clicked.connect(lambda _checked=False, i=index: self._select(i))
            self.nav.append((nav_button, full, short))
            sidebar_layout_items.append(nav_button)

        # ---------------- sidebar
        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        side = QVBoxLayout(self.sidebar)
        side.setContentsMargins(8, 10, 8, 10)
        side.setSpacing(4)
        for nav_button in sidebar_layout_items:
            side.addWidget(nav_button)
        side.addStretch(1)

        # ---------------- header
        self.header = self._build_header()

        body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        body_layout.addWidget(self.sidebar)
        body_layout.addWidget(self.stack, 1)

        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self.header)
        root.addWidget(body, 1)
        self.setCentralWidget(central)

        self.production.record_created.connect(self.records.refresh)
        self._select(0)
        self._set_sidebar_collapsed(False)
        self._update_clock()
        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._update_clock)
        self.clock_timer.start(10_000)
        self.backup_timer = QTimer(self)  # cadangan harian otomatis (aplikasi di PC produksi jarang dimatikan)
        self.backup_timer.timeout.connect(self._daily_backup)
        self.backup_timer.start(3_600_000)

    # ---------------- sinyal antrean & riwayat
        self.production.record_created.connect(self.records.refresh)
        self.production.record_created.connect(self.print_queue.refresh)
        self.production.record_created.connect(self._update_queue_badge)
        self.production.open_print_queue_requested.connect(self._go_to_print_queue)
        self.print_queue.print_completed.connect(self.records.refresh)
        self.print_queue.queue_changed.connect(self._update_queue_badge)
    
        self._select(0)
        self._set_sidebar_collapsed(False)
        self._update_queue_badge()
        self._update_clock()
    
        QTimer.singleShot(300, self._check_unfinished_print_jobs)
    
        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._update_clock)
        self.clock_timer.start(10_000)
        self.backup_timer = QTimer(self)  # cadangan harian otomatis (aplikasi di PC produksi jarang dimatikan)
        self.backup_timer.timeout.connect(self._daily_backup)
        self.backup_timer.start(3_600_000)

    # ---------------------------------------------------------------- komponen
    @staticmethod
    def _wrap_admin(admin_page):
        holder = QWidget()
        layout = QVBoxLayout(holder)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        title = QLabel("Administrasi")
        title.setObjectName("pageTitle")
        layout.addWidget(title)
        layout.addWidget(admin_page, 1)
        return holder

    def _build_header(self):
        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(48)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(8, 0, 10, 0)
        layout.setSpacing(8)

        self.menu_button = QToolButton()
        self.menu_button.setObjectName("headerButton")
        self.menu_button.setText("☰")
        self.menu_button.setToolTip("Perkecil / perbesar menu")
        self.menu_button.clicked.connect(self._toggle_sidebar)

        self.title_label = QLabel("LABEL PRINTER SYSTEM")
        self.title_label.setObjectName("headerTitle")
        self.day_chip = QLabel()
        self.day_chip.setObjectName("chip")
        self.day_chip.setToolTip("Menurut jam komputer. Tanggal & shift label diatur di form Produksi.")
        self.shift_chip = QLabel()
        self.shift_chip.setObjectName("chip")
        self.shift_chip.setToolTip("Menurut jam komputer. Tanggal & shift label diatur di form Produksi.")
        self.clock_chip = QLabel()
        self.clock_chip.setObjectName("chip")

        self.user_button = QToolButton()
        self.user_button.setObjectName("userButton")
        self.user_button.setText(f"{self.user['full_name']}  ·  {ROLE_LABELS[self.user['role']]}")
        self.user_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.user_button)
        if is_admin(self.user):  # hanya admin yang boleh mengganti password sendiri
            change = QAction("Ganti password…", self)
            change.triggered.connect(lambda: ChangePasswordDialog(self.user, parent=self).exec())
            menu.addAction(change)
        logout = QAction("Logout", self)
        logout.triggered.connect(self.logout)
        quit_ = QAction("Keluar aplikasi", self)
        quit_.triggered.connect(self.close)
        menu.addAction(logout)
        menu.addSeparator()
        menu.addAction(quit_)
        self.user_button.setMenu(menu)

        layout.addWidget(self.menu_button)
        layout.addWidget(self.title_label)
        layout.addStretch(1)
        layout.addWidget(self.day_chip)
        layout.addWidget(self.shift_chip)
        layout.addWidget(self.clock_chip)
        layout.addWidget(self.user_button)
        return header

    # -------------------------- printing queue -----------------
    def _go_to_print_queue(self):
        self.print_queue.refresh()
        self._select(1)  # indeks halaman Antrean Cetak

    def _update_queue_badge(self):
        if len(self.nav) <= 1:
            return
        summary = queue_summary()
        count = summary["labels"]
        btn, full, short = self.nav[1]
        label_full = f"{full} ({count})" if count else full
        label_short = f"{short}:{count}" if count else short
        btn.setText(label_short if self._collapsed else label_full)

    def _check_unfinished_print_jobs(self):
        unfinished = list_unfinished_jobs()
        if not unfinished:
            return
        for job in unfinished:
            job_id = job["id"]
            box = QMessageBox(self)
            box.setWindowTitle("Job Cetak Terhenti")
            box.setText(
                f"Ditemukan job cetak yang belum selesai (ID: {job_id[:8]}..., status: {job['status']}).\n"
                "Apakah label pada job ini sudah tercetak?"
            )
            btn_restore = box.addButton(
                "Belum — Kembalikan ke Antrean", QMessageBox.ButtonRole.AcceptRole
            )
            btn_printed = box.addButton(
                "Sudah Tercetak — Tandai Selesai", QMessageBox.ButtonRole.ActionRole
            )
            box.exec()

            if box.clickedButton() == btn_printed:
                recover_interrupted_job(job_id, "assume_printed")
            elif box.clickedButton() == btn_restore:
                recover_interrupted_job(job_id, "restore")

        self.print_queue.refresh()
        self._update_queue_badge()

    # ---------------------------------------------------------------- perilaku
    def _daily_backup(self):
        try:
            path = ensure_daily_backup()
            if path:
                logging.getLogger("labelsystem").info("Cadangan harian dibuat: %s", path)
        except Exception:
            logging.getLogger("labelsystem").exception("Cadangan harian gagal")

    def _update_clock(self):
        day_iso, shift = production_context()
        self.day_chip.setText("Hari produksi " + "-".join(reversed(day_iso.split("-"))))
        self.shift_chip.setText(shift)
        self.clock_chip.setText(QDateTime.currentDateTime().toString("HH:mm"))

    def _select(self, index):
        self.stack.setCurrentIndex(index)
        for i, (nav_button, _full, _short) in enumerate(self.nav):
            nav_button.setChecked(i == index)
        if self.stack.currentWidget() is self.records:
            self.records.refresh()

    def _set_sidebar_collapsed(self, collapsed):
        self._collapsed = collapsed
        self.sidebar.setFixedWidth(self.SIDEBAR_MINI if collapsed else self.SIDEBAR_FULL)
        for nav_button, full, short in self.nav:
            nav_button.setText(short if collapsed else full)

    def _toggle_sidebar(self):
        self._sidebar_user_toggled = True
        self._set_sidebar_collapsed(not self._collapsed)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width = self.width()
        if not self._sidebar_user_toggled:
            should_collapse = width < self.COLLAPSE_BELOW
            if should_collapse != self._collapsed:
                self._set_sidebar_collapsed(should_collapse)
        roomy = width >= self.HIDE_CLOCK_BELOW
        self.title_label.setVisible(roomy)
        self.clock_chip.setVisible(roomy)
        self.day_chip.setVisible(width >= 700)

    def logout(self):
        answer = QMessageBox.question(self, "Logout", "Keluar dari akun ini?")
        if answer == QMessageBox.StandardButton.Yes:
            self.logout_requested = True
            self.close()

    def closeEvent(self, event):
        event.accept()
        QApplication.instance().quit()

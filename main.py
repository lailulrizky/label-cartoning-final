import sys

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

import logging

from core import app_log
from database import DB_PATH, check_integrity, ensure_daily_backup, init_db, list_backups, restore_database
from ui.login_dialog import ChangePasswordDialog, LoginDialog
from ui.main_window import MainWindow
from ui.theme import STYLESHEET



def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Label Printer System")
    app.setStyleSheet(STYLESHEET)
    app.setQuitOnLastWindowClosed(False)  # keluar diatur oleh MainWindow.closeEvent

    logger = app_log.setup_logging(DB_PATH.parent / "logs")
    app_log.install_excepthook(lambda title, text: QMessageBox.critical(None, title, text))
    logger.info("Aplikasi dimulai; database: %s", DB_PATH)

    if DB_PATH.exists():  # deteksi kerusakan database sebelum dipakai
        ok, message = check_integrity()
        if not ok:
            logger.error("Database rusak: %s", message)
            backups = list_backups()
            if not backups:
                QMessageBox.critical(None, "Database rusak",
                                     f"Database rusak dan tidak ada cadangan.\n{message}\n\nHubungi admin/IT.")
                return 2
            answer = QMessageBox.question(
                None, "Database rusak",
                f"Database rusak:\n{message}\n\nPulihkan dari cadangan terbaru ({backups[-1].name})?\n"
                "Berkas rusak tetap disimpan untuk analisis.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return 2
            try:
                restore_database(backups[-1])
                logger.warning("Database dipulihkan dari %s", backups[-1])
            except Exception as exc:
                logger.exception("Pemulihan gagal")
                QMessageBox.critical(None, "Pemulihan gagal", str(exc))
                return 2
    try:
        init_db()
    except Exception as exc:
        logger.exception("init_db gagal")
        QMessageBox.critical(None, "Database", f"Database tidak dapat dibuka:\n{exc}")
        return 1
    try:
        created = ensure_daily_backup()
        if created:
            logger.info("Cadangan harian dibuat: %s", created)
    except Exception:
        logger.exception("Cadangan harian gagal")  # tidak boleh menghalangi produksi

    while True:  # satu putaran = satu sesi login; logout kembali ke sini
        login = LoginDialog()
        if login.exec() != QDialog.DialogCode.Accepted:
            return 0
        user = login.user
        if user["must_change"]:
            if ChangePasswordDialog(user, forced=True).exec() != QDialog.DialogCode.Accepted:
                continue
            user["must_change"] = 0
        window = MainWindow(user)
        window.show()
        app.exec()
        if not window.logout_requested:
            return 0


if __name__ == "__main__":
    sys.exit(main())

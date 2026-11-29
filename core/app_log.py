"""Pencatatan galat aplikasi ke berkas yang berputar + penangkap galat tak terduga."""
import logging
import sys
import traceback
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "labelsystem"


def setup_logging(log_dir):
    """Log ke <log_dir>/app.log (maks 2 MB x 5 berkas, agar disk tidak penuh)."""
    log_dir = Path(log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    handler = RotatingFileHandler(log_dir / "app.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    return logger


def install_excepthook(show_dialog):
    """Galat yang tidak tertangkap dicatat lengkap dengan traceback, lalu pengguna diberi tahu.
    Kegagalan di dalam penangkap ini sendiri tidak boleh menjatuhkan aplikasi."""
    def hook(exc_type, exc, tb):
        try:
            text = "".join(traceback.format_exception(exc_type, exc, tb))
            logging.getLogger(LOGGER_NAME).error("Galat tak tertangkap:\n%s", text)
            for handler in logging.getLogger(LOGGER_NAME).handlers:
                handler.flush()
        except Exception:
            pass
        try:
            show_dialog("Terjadi kesalahan tak terduga",
                        f"{exc_type.__name__}: {exc}\n\nRincian dicatat di data/logs/app.log")
        except Exception:
            pass
    sys.excepthook = hook

"""Tema visual bergaya HMI/MES industri: kontras jelas, status berwarna konsisten, target sentuh nyaman.

Warna status dipakai seragam di seluruh aplikasi:
  hijau = OK / cetak, merah = HOLD / bahaya, kuning = perlu perhatian, biru = aksi utama.
"""

NAVY = "#0f172a"
SIDEBAR = "#111827"
BG = "#eef1f5"
SURFACE = "#ffffff"
BORDER = "#d0d7e2"
TEXT = "#1f2937"
MUTED = "#6b7280"
PRIMARY = "#1d4ed8"
PRIMARY_DARK = "#1e40af"
SUCCESS = "#15803d"
SUCCESS_DARK = "#166534"
DANGER = "#b91c1c"
DANGER_DARK = "#991b1b"
HOLD_BG = "#fde2e2"
UNPRINTED_BG = "#fff4cc"

STYLESHEET = f"""
* {{ font-family: "Segoe UI", "Noto Sans", "DejaVu Sans", Arial, sans-serif; font-size: 13px; color: {TEXT}; }}
QMainWindow, QDialog {{ background: {BG}; }}
QToolTip {{ background: {NAVY}; color: white; border: 0; padding: 4px 8px; }}

/* ---------- kerangka utama ---------- */
QFrame#header {{ background: {NAVY}; }}
QFrame#sidebar {{ background: {SIDEBAR}; }}
QLabel#headerTitle {{ color: white; font-size: 15px; font-weight: 700; }}
QLabel#chip {{ background: #1e293b; color: #e2e8f0; border-radius: 10px; padding: 3px 10px; font-weight: 600; }}
QLabel#chipHold {{ background: {DANGER}; color: white; border-radius: 10px; padding: 3px 10px; font-weight: 700; }}
QToolButton#headerButton, QToolButton#userButton {{
    color: white; background: #1e293b; border: 0; border-radius: 6px; padding: 6px 10px; font-weight: 600; }}
QToolButton#headerButton:hover, QToolButton#userButton:hover {{ background: #334155; }}
QToolButton#userButton::menu-indicator {{ image: none; }}
QPushButton#navButton {{
    text-align: left; border: 0; background: transparent; color: #cbd5e1;
    padding: 10px 14px; border-radius: 6px; font-weight: 600; }}
QPushButton#navButton:hover {{ background: #1f2937; color: white; }}
QPushButton#navButton:checked {{ background: {PRIMARY}; color: white; }}

/* ---------- kartu & label ---------- */
QFrame#card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#card[tone="warning"] {{ background: #fffbeb; border: 1px solid #f5d36b; }}
QLabel#cardTitle {{ font-size: 12px; font-weight: 700; color: #334155; }}
QLabel#caption {{ color: {MUTED}; font-size: 11px; font-weight: 600; }}
QLabel#hint {{ color: {MUTED}; font-size: 11px; }}
QLabel#infoChip {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px 10px; font-weight: 700; }}
QLabel#bigNumber {{ font-size: 22px; font-weight: 800; color: {PRIMARY}; background: #eef4ff;
    border: 1px solid #c9d8fb; border-radius: 8px; padding: 6px 12px; }}
QLabel#kpi {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; padding: 8px; }}
QLabel#kpi[tone="danger"] {{ background: #fff5f5; border-color: #f3b4b4; }}
QLabel#kpi[tone="success"] {{ background: #f2fbf5; border-color: #b7e3c5; }}
QLabel#previewArea {{ background: #e5e9f0; border: 1px dashed #a8b3c4; border-radius: 8px; color: #475569; }}
QLabel#error {{ color: {DANGER}; }}
QLabel#pageTitle {{ font-size: 18px; font-weight: 800; color: {NAVY}; }}

/* ---------- tombol ---------- */
QPushButton {{ background: {SURFACE}; border: 1px solid #c4ccd8; border-radius: 6px;
    padding: 6px 14px; min-height: 20px; font-weight: 600; }}
QPushButton:hover {{ background: #f3f6fb; }}
QPushButton:pressed {{ background: #e4e9f2; }}
QPushButton:disabled {{ color: #9aa4b2; background: #f1f3f6; border-color: #e1e5ec; }}
QPushButton[variant="primary"] {{ background: {PRIMARY}; border-color: {PRIMARY}; color: white; }}
QPushButton[variant="primary"]:hover {{ background: {PRIMARY_DARK}; }}
QPushButton[variant="success"] {{ background: {SUCCESS}; border-color: {SUCCESS}; color: white; }}
QPushButton[variant="success"]:hover {{ background: {SUCCESS_DARK}; }}
QPushButton[variant="danger"] {{ background: {DANGER}; border-color: {DANGER}; color: white; }}
QPushButton[variant="danger"]:hover {{ background: {DANGER_DARK}; }}
QPushButton[variant="primary"]:disabled, QPushButton[variant="success"]:disabled,
QPushButton[variant="danger"]:disabled {{ background: #cbd5e1; border-color: #cbd5e1; color: #f8fafc; }}
QPushButton[portal="true"]:checked {{ background: {PRIMARY}; border-color: {PRIMARY}; color: white; }}

/* ---------- input ---------- */
QLineEdit, QDateEdit, QSpinBox, QComboBox {{
    background: {SURFACE}; border: 1px solid #c4ccd8; border-radius: 6px; padding: 3px 8px;
    min-height: 26px; selection-background-color: {PRIMARY}; selection-color: white; }}
QLineEdit:focus, QDateEdit:focus, QSpinBox:focus, QComboBox:focus {{ border: 1px solid {PRIMARY}; }}
QLineEdit:disabled, QDateEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{ background: #f1f3f6; color: {MUTED}; }}
QComboBox QAbstractItemView {{ background: {SURFACE}; selection-background-color: #dbe7ff; selection-color: #111827; }}
QCheckBox {{ spacing: 8px; }}

/* ---------- tabel ---------- */
QTableWidget {{ background: {SURFACE}; alternate-background-color: #f7f9fc; gridline-color: #e5e9f0;
    border: 1px solid {BORDER}; border-radius: 6px; selection-background-color: #dbe7ff; selection-color: #111827; }}
QHeaderView::section {{ background: #e8edf4; color: #334155; font-weight: 700; padding: 6px 8px;
    border: 0; border-right: 1px solid {BORDER}; border-bottom: 1px solid {BORDER}; }}

/* ---------- tab ---------- */
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 6px; background: {SURFACE}; top: -1px; }}
QTabBar::tab {{ background: #e3e8f0; padding: 8px 16px; border: 1px solid {BORDER}; border-bottom: 0;
    border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px; font-weight: 600; }}
QTabBar::tab:selected {{ background: {SURFACE}; color: {PRIMARY}; font-weight: 700; }}
QTabBar::tab:hover:!selected {{ background: #eef2f8; }}

/* ---------- scroll & splitter ---------- */
QScrollArea {{ border: 0; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #b8c2d1; border-radius: 5px; min-height: 28px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #b8c2d1; border-radius: 5px; min-width: 28px; margin: 2px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QSplitter::handle {{ background: transparent; }}
QSplitter::handle:horizontal {{ width: 10px; }}
QSplitter::handle:vertical {{ height: 10px; }}
QMessageBox {{ background: {SURFACE}; }}
"""

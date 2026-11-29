"""QR code: matriks modul + payload ringkas (satu-satunya tempat format QR dibuat)."""
import re

import qrcode
from qrcode.constants import ERROR_CORRECT_M


def qr_matrix(value, border=2):
    """Matriks bool (True = modul hitam). border = quiet zone dalam modul."""
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, box_size=1, border=border)
    qr.add_data(value)
    qr.make(fit=True)
    return qr.get_matrix()


def _clean(value):
    # '|' adalah pemisah field, jadi tidak boleh ada di dalam nilai.
    return str(value).replace("|", "/").replace("\r", " ").replace("\n", " ").strip()


def _compact_exp(exp):
    m = re.fullmatch(r"(\d{2})-(\d{2})-(\d{4})", str(exp))
    return f"{m[3]}{m[2]}{m[1]}" if m else _clean(exp)


def build_qr_data(d):
    """
    Format: PLT|YYYYMMDD|S1|LINE|GROUP|PALET|KARTON-AWAL-AKHIR|JUMLAH|KODE|EXPYYYYMMDD|B<batch>
    Contoh: PLT|20261120|S1|P1|A|003|151-300|150|B2611|20271120
    Sengaja pendek (~45 karakter) agar modul QR besar dan tajam di printer thermal.
    Status OK/HOLD tidak dimasukkan karena bisa berubah; cek status lewat database.
    """
    return "|".join([
        "PLT",
        _clean(d["production_date"]).replace("-", ""),
        _clean(d["shift"]).replace("Shift ", "S"),
        _clean(d.get("line_name", "")),
        _clean(d["group_name"]),
        f"{int(d['pallet_number']):03d}",
        f"{int(d['carton_start']):03d}-{int(d['carton_end']):03d}",
        str(int(d["carton_quantity"])),
        _clean(d["production_code"]),
        _compact_exp(d["exp_date"]),
        f"B{int(d.get('batch_no') or 1)}",
    ])

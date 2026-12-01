# Cara membuat installer & merilis upgrade

## Sekali saja (komputer build, Windows)
1. Pasang Python (versi yang didukung PySide6 & PyInstaller), lalu:
   `python -m venv .venv && .venv\Scripts\activate && pip install -r requirements.txt pyinstaller`
2. Pasang Inno Setup 6 (jrsoftware.org).

## Setiap rilis
1. Naikkan `__version__` di `core/version.py` (mis. 1.0.0 -> 1.1.0).
2. `python tools/build.py`  -> hasil di `release/`:
   - `LabelCartoning-Setup-1.1.0.exe`  (installer)
   - `latest.json` (berisi versi + SHA-256)
3. Salin KEDUA berkas ke sumber update (folder jaringan atau web).
4. Komputer yang sudah terpasang akan menawarkan pembaruan saat aplikasi dibuka.
   Komputer baru cukup menjalankan Setup.exe.

## Mengaktifkan pembaruan otomatis di tiap komputer
Buat `C:\ProgramData\LabelCartoning\update.json`:
    {"source": "\\\\server\\rilis\\label"}      atau      {"source": "https://contoh.com/label"}

## Data aman saat upgrade
Database, log, cadangan ada di `C:\ProgramData\LabelCartoning\` (terpisah dari folder program).
Saat versi berubah, aplikasi otomatis membuat `backups\pre_upgrade_<lama>_to_<baru>.db`
sebelum migrasi skema berjalan.

## Memindahkan data dari versi lama (folder zip)
Salin `data\labels.db` (tutup aplikasi dulu) ke `C:\ProgramData\LabelCartoning\` sebelum pemakaian pertama.

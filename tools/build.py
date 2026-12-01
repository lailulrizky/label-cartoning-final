"""Bangun rilis:  python tools/build.py
Hasil: release/LabelCartoning-Setup-<versi>.exe + release/latest.json  (unggah/salin keduanya ke sumber update).
Prasyarat (Windows): pip install -r requirements.txt pyinstaller ; Inno Setup 6 terpasang (ISCC.exe)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.version import __version__  # noqa: E402

ISCC_CANDIDATES = [os.environ.get("ISCC", ""), r"C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
                   r"C:\Program Files\Inno Setup 6\ISCC.exe"]


def make_icon():
    ico = ROOT / "assets" / "app.ico"
    logo = ROOT / "assets" / "company_logo.png"
    if not ico.exists() and logo.exists():
        try:
            from PIL import Image
            Image.open(logo).convert("RGBA").save(ico, sizes=[(16, 16), (32, 32), (48, 48), (256, 256)])
        except Exception:
            return None
    return ico if ico.exists() else None


def main():
    print(f"== Membangun versi {__version__}")
    shutil.rmtree(ROOT / "dist", ignore_errors=True)
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed",
           "--name", "LabelCartoning", "--add-data", f"assets{os.pathsep}assets", "main.py"]
    icon = make_icon()
    if icon:
        cmd[-1:-1] = ["--icon", str(icon)]
    subprocess.run(cmd, cwd=ROOT, check=True)

    iscc = next((c for c in ISCC_CANDIDATES if c and Path(c).exists()), None) or shutil.which("ISCC")
    if not iscc:
        sys.exit("Inno Setup (ISCC.exe) tidak ditemukan. Pasang Inno Setup 6 atau set variabel ISCC.")
    subprocess.run([iscc, f"/DMyAppVersion={__version__}", str(ROOT / "packaging" / "installer.iss")], check=True)

    setup = ROOT / "release" / f"LabelCartoning-Setup-{__version__}.exe"
    digest = hashlib.sha256(setup.read_bytes()).hexdigest()
    manifest = {"version": __version__, "file": setup.name, "sha256": digest,
                "notes": "Isi catatan rilis di sini."}
    (ROOT / "release" / "latest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"== Selesai: {setup}\n   SHA-256: {digest}")


if __name__ == "__main__":
    main()

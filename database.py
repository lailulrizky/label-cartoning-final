import os
import re
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from core.code_images import build_qr_data
from core.security import hash_password, is_staff, verify_password

DB_PATH = Path(__file__).parent / "data" / "labels.db"
ROLES = ("operator", "supervisor", "admin")
SHIFTS = ("Shift 1", "Shift 2", "Shift 3")
STATUSES = ("OK", "HOLD")

# Batas isian (juga membatasi panjang QR agar tetap terbaca di printer thermal)
LIMITS = {"production_code": 30, "group_name": 20, "product_name": 60, "line_name": 40, "full_name": 60,
          "operator": 60, "note": 200, "exp_date": 10, "shift": 10}
SETTING_LIMITS = {"company_name": 80, "division_name": 40, "logo_path": 300, "backup_dir": 300}
MAX_CARTONS = 9999

# Tanggal produksi & shift boleh diisi manual. Batas wajar menahan salah ketik (mis. tahun/bulan keliru):
MANUAL_FUTURE_DAYS = 1        # paling jauh 1 hari ke depan dari hari produksi menurut jam komputer
MANUAL_PAST_DAYS_STAFF = 7    # supervisor/admin: sampai 7 hari ke belakang (input susulan)
OPERATOR_SCOPE_DAYS = 1       # operator: hanya +-1 hari (untuk input maupun tindakan HOLD/cetak ulang)
MIN_PASSWORD = 8
MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15


class AccountLocked(Exception):
    """Akun terkunci sementara karena terlalu banyak percobaan login gagal."""


def _clean_text(value, label, max_len, required=True):
    text = "" if value is None else str(value).strip()
    if required and not text:
        raise ValueError(f"{label} wajib diisi.")
    if len(text) > max_len:
        raise ValueError(f"{label} maksimal {max_len} karakter.")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValueError(f"{label} tidak boleh mengandung karakter kontrol (baris baru/tab).")
    return text


def _clean_quantity(value, label="Jumlah karton", maximum=MAX_CARTONS):
    if isinstance(value, bool) or value is None or (isinstance(value, str) and not value.strip()):
        raise ValueError(f"{label} wajib berupa angka.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} wajib berupa angka.")
    if number != int(number):
        raise ValueError(f"{label} harus bilangan bulat.")
    number = int(number)
    if not 1 <= number <= maximum:
        raise ValueError(f"{label} harus antara 1 dan {maximum}.")
    return number


def _validate_password(password, username=""):
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise ValueError(f"Password minimal {MIN_PASSWORD} karakter.")
    if len(password) > 128:
        raise ValueError("Password maksimal 128 karakter.")
    if len(set(password)) < 4:
        raise ValueError("Password terlalu mudah ditebak (karakter terlalu sedikit ragamnya).")
    if username and password.lower() == username.lower():
        raise ValueError("Password tidak boleh sama dengan username.")

DEFAULT_ADMIN = ("admin", "admin123")  # wajib diganti saat login pertama

PALLET_EXTRA_COLUMNS = {
    "group_name": "TEXT NOT NULL DEFAULT ''",
    "line_name": "TEXT NOT NULL DEFAULT ''",
    "status": "TEXT NOT NULL DEFAULT 'OK' CHECK(status IN ('OK','HOLD'))",
    "status_note": "TEXT NOT NULL DEFAULT ''",
    "printed_count": "INTEGER NOT NULL DEFAULT 0",
    "last_printed_at": "TEXT",
    "created_by": "TEXT NOT NULL DEFAULT ''",
    "updated_by": "TEXT",
    "updated_at": "TEXT",
    "partial_closed": "INTEGER NOT NULL DEFAULT 0",
    "partial_note": "TEXT NOT NULL DEFAULT ''",
    "batch_no": "INTEGER NOT NULL DEFAULT 1",
    "batch_closed": "INTEGER NOT NULL DEFAULT 0",
}

EDITABLE_FIELDS = ("production_code", "exp_date", "product_name", "shift",
                   "group_name", "line_name", "operator", "carton_quantity")
FIELD_LABELS = {
    "production_code": "Kode produksi", "exp_date": "Exp. date", "product_name": "Produk",
    "shift": "Shift", "line_name": "Line", "group_name": "Group", "operator": "Operator",
    "carton_quantity": "Jumlah karton",
}


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def production_context(now=None):
    """SARAN tanggal produksi & shift dari jam komputer. Hari produksi berjalan 07:00 s.d. 06:59.
    Operator dapat menggantinya manual di form (lihat resolve_context)."""
    now = now or datetime.now()
    hour = now.hour
    if 7 <= hour < 15:
        shift, day = "Shift 1", now.date()
    elif 15 <= hour < 23:
        shift, day = "Shift 2", now.date()
    elif hour >= 23:
        shift, day = "Shift 3", now.date()
    else:
        shift, day = "Shift 3", (now - timedelta(days=1)).date()
    return day.isoformat(), shift


def resolve_context(production_date=None, shift=None):
    """Konteks produksi efektif: nilai MANUAL bila diberikan, selain itu saran dari jam komputer."""
    clock_date, clock_shift = production_context()
    day = clock_date if production_date in (None, "") else str(production_date).strip()
    chosen = clock_shift if shift in (None, "") else str(shift).strip()
    try:
        datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        raise ValueError("Tanggal produksi harus berformat yyyy-mm-dd dan berupa tanggal yang valid.")
    if chosen not in SHIFTS:
        raise ValueError("Shift tidak valid (Shift 1 / Shift 2 / Shift 3).")
    return day, chosen


def _days_from_clock(day_iso):
    clock_date = datetime.strptime(production_context()[0], "%Y-%m-%d").date()
    return (datetime.strptime(day_iso, "%Y-%m-%d").date() - clock_date).days


def _assert_date_in_window(day_iso, user):
    """Tolak tanggal produksi manual yang tidak masuk akal (operator +-1 hari; supervisor/admin -7..+1 hari)."""
    delta = _days_from_clock(day_iso)
    past = OPERATOR_SCOPE_DAYS if user["role"] == "operator" else MANUAL_PAST_DAYS_STAFF
    if delta < -past or delta > MANUAL_FUTURE_DAYS:
        raise ValueError(f"Tanggal produksi di luar batas yang diizinkan untuk peran Anda "
                         f"({past} hari ke belakang, {MANUAL_FUTURE_DAYS} hari ke depan dari hari produksi menurut jam komputer).")


def operator_date_range():
    """Rentang tanggal produksi yang boleh diproses/dilihat operator (ISO): (dari, sampai)."""
    clock_date = datetime.strptime(production_context()[0], "%Y-%m-%d").date()
    return ((clock_date - timedelta(days=OPERATOR_SCOPE_DAYS)).isoformat(),
            (clock_date + timedelta(days=OPERATOR_SCOPE_DAYS)).isoformat())


# --------------------------------------------------------------------------- koneksi
@contextmanager
def session(immediate=False):
    """Koneksi dengan commit/rollback otomatis dan SELALU ditutup."""
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=FULL")  # data yang sudah di-commit selamat dari listrik padam
    try:
        if immediate:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _log(conn, username, action, pallet_id=None, detail=""):
    conn.execute(
        "INSERT INTO audit_log (ts, username, action, pallet_id, detail) VALUES (?,?,?,?,?)",
        (now_str(), username, action, pallet_id, detail))


def _pallet_table_sql():
    """Nomor palet dan rentang karton unik per (hari produksi, line, batch). Ganti exp/kode/produk = batch baru."""
    extra = ",\n                ".join(f"{k} {v}" for k, v in PALLET_EXTRA_COLUMNS.items())
    return f"""
            CREATE TABLE IF NOT EXISTS pallet_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                production_date TEXT NOT NULL,
                shift TEXT NOT NULL,
                pallet_number INTEGER NOT NULL,
                carton_start INTEGER NOT NULL,
                carton_end INTEGER NOT NULL,
                carton_quantity INTEGER NOT NULL CHECK(carton_quantity > 0),
                production_code TEXT NOT NULL,
                exp_date TEXT NOT NULL,
                product_name TEXT NOT NULL,
                operator TEXT NOT NULL,
                qr_data TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                {extra},
                UNIQUE(production_date, line_name, batch_no, pallet_number),
                UNIQUE(production_date, line_name, batch_no, carton_start),
                CHECK(carton_end >= carton_start),
                CHECK(carton_end - carton_start + 1 = carton_quantity)
            )"""


def _ensure_batch_constraints():
    """
    Database lama memakai keunikan (hari, line, nomor). Sekarang (hari, line, batch, nomor).
    SQLite tidak bisa mengubah constraint tabel, jadi tabel dibangun ulang dengan data & id yang sama
    (prosedur resmi SQLite: tabel baru -> salin -> hapus lama -> rename; foreign key dimatikan sementara
    karena tabel segmen mereferensikan pallet_records) lalu diverifikasi dengan foreign_key_check.
    """
    with session() as conn:
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='pallet_records'").fetchone()[0]
    if "UNIQUE(production_date, line_name, batch_no, pallet_number)" in sql:
        return
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        cols = ", ".join(r["name"] for r in conn.execute("PRAGMA table_info(pallet_records)"))
        conn.execute(_pallet_table_sql().replace("CREATE TABLE IF NOT EXISTS pallet_records",
                                                 "CREATE TABLE pallet_records_new"))
        conn.execute(f"INSERT INTO pallet_records_new ({cols}) SELECT {cols} FROM pallet_records")
        conn.execute("DROP TABLE pallet_records")
        conn.execute("ALTER TABLE pallet_records_new RENAME TO pallet_records")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pallet_day ON pallet_records(production_date, line_name, shift)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pallet_status ON pallet_records(status)")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("Migrasi dibatalkan: relasi segmen palet tidak konsisten.")
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _install_protections():
    """Ketertelusuran: jejak audit tidak bisa diubah/dihapus dan data palet tidak bisa dihapus lewat SQL biasa
    (koreksi dilakukan dengan 'Ubah Data' yang tercatat). Palet dari versi lama tanpa catatan pembuatan diberi catatan."""
    with session() as conn:
        conn.execute("""
            INSERT INTO audit_log (ts, username, action, pallet_id, detail)
            SELECT COALESCE(created_at, ?), COALESCE(NULLIF(created_by, ''), 'migrasi'), 'PALET_BUAT', id,
                   'dicatat saat migrasi dari versi lama'
            FROM pallet_records
            WHERE id NOT IN (SELECT pallet_id FROM audit_log WHERE action = 'PALET_BUAT' AND pallet_id IS NOT NULL)""",
                     (now_str(),))
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_audit_no_update BEFORE UPDATE ON audit_log
                        BEGIN SELECT RAISE(ABORT, 'jejak audit tidak boleh diubah'); END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_audit_no_delete BEFORE DELETE ON audit_log
                        BEGIN SELECT RAISE(ABORT, 'jejak audit tidak boleh dihapus'); END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_pallet_no_delete BEFORE DELETE ON pallet_records
                        BEGIN SELECT RAISE(ABORT, 'data palet tidak boleh dihapus'); END""")
        conn.execute("""CREATE TRIGGER IF NOT EXISTS trg_segment_no_delete BEFORE DELETE ON pallet_segments
                        BEGIN SELECT RAISE(ABORT, 'data segmen palet tidak boleh dihapus'); END""")


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with session() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                full_name TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('operator','supervisor','admin')),
                password_hash TEXT NOT NULL,
                salt TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                must_change INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                last_login TEXT
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                default_carton_qty INTEGER NOT NULL DEFAULT 150 CHECK(default_carton_qty > 0),
                shelf_life_months INTEGER NOT NULL DEFAULT 12 CHECK(shelf_life_months > 0),
                active INTEGER NOT NULL DEFAULT 1
            )""")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS lines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE,
                active INTEGER NOT NULL DEFAULT 1
            )""")
        user_cols = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
        for col, ddl in (("failed_attempts", "INTEGER NOT NULL DEFAULT 0"), ("locked_until", "TEXT")):
            if col not in user_cols:
                conn.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
        conn.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                pallet_id INTEGER,
                detail TEXT NOT NULL DEFAULT ''
            )""")
        conn.execute(_pallet_table_sql())
        # Migrasi database lama (versi sebelum ada group/status).
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(pallet_records)")}
        needs_line_backfill = "line_name" not in existing
        for name, ddl in PALLET_EXTRA_COLUMNS.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE pallet_records ADD COLUMN {name} {ddl}")

        if conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            digest, salt = hash_password(DEFAULT_ADMIN[1])
            conn.execute(
                "INSERT INTO users (username, full_name, role, password_hash, salt, active, must_change, created_at)"
                " VALUES (?,?,?,?,?,1,1,?)",
                (DEFAULT_ADMIN[0], "Administrator", "admin", digest, salt, now_str()))
        conn.execute("UPDATE users SET must_change=0 WHERE role<>'admin'")
        for key, value in {"company_name": "PT.MOTASA INDONESIA",
                           "division_name": "PACK-P1", "logo_path": "", "backup_dir": ""}.items():
            conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?,?)", (key, value))
        # Line awal diambil dari nama divisi lama; record lama diberi line tersebut.
        division = conn.execute("SELECT value FROM settings WHERE key='division_name'").fetchone()[0] or "LINE 1"
        if conn.execute("SELECT COUNT(*) FROM lines").fetchone()[0] == 0:
            conn.execute("INSERT INTO lines (name, active) VALUES (?, 1)", (division,))
        if needs_line_backfill:
            conn.execute("UPDATE pallet_records SET line_name = ? WHERE line_name = ''", (division,))

        # Migrasi: aturan unik lama (per hari) diganti per (hari, line). SQLite tidak bisa mengubah
        # constraint tabel, jadi tabel dibangun ulang dengan data & id yang sama.
        table_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='pallet_records'").fetchone()[0]
        if "UNIQUE(production_date, pallet_number)" in table_sql:
            cols = ", ".join(r["name"] for r in conn.execute("PRAGMA table_info(pallet_records)"))
            conn.execute("ALTER TABLE pallet_records RENAME TO pallet_records_old")
            conn.execute(_pallet_table_sql())
            conn.execute(f"INSERT INTO pallet_records ({cols}) SELECT {cols} FROM pallet_records_old")
            conn.execute("DROP TABLE pallet_records_old")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pallet_day "
                     "ON pallet_records(production_date, line_name, shift)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_pallet_status ON pallet_records(status)")

        # Segmen = bagian palet yang dikerjakan satu shift. Palet fisik tetap SATU baris di pallet_records;
        # bila shift berikutnya melanjutkan palet yang sama (hari produksi sama), ditambahkan segmen baru.
        conn.execute("""
            CREATE TABLE IF NOT EXISTS pallet_segments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pallet_id INTEGER NOT NULL REFERENCES pallet_records(id),
                seq INTEGER NOT NULL,
                shift TEXT NOT NULL,
                group_name TEXT NOT NULL DEFAULT '',
                operator TEXT NOT NULL,
                product_name TEXT NOT NULL DEFAULT '',
                production_code TEXT NOT NULL DEFAULT '',
                exp_date TEXT NOT NULL DEFAULT '',
                carton_start INTEGER NOT NULL,
                carton_end INTEGER NOT NULL,
                quantity INTEGER NOT NULL CHECK(quantity > 0),
                created_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(pallet_id, seq),
                CHECK(carton_end - carton_start + 1 = quantity)
            )""")
        # Migrasi aman: identitas produksi disimpan per segmen, bukan hanya pada header palet.
        segment_columns = {r["name"] for r in conn.execute("PRAGMA table_info(pallet_segments)")}
        for name in ("product_name", "production_code", "exp_date"):
            if name not in segment_columns:
                conn.execute(f"ALTER TABLE pallet_segments ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
        conn.execute("""UPDATE pallet_segments SET
                       product_name=COALESCE(NULLIF(product_name,''),(SELECT product_name FROM pallet_records p WHERE p.id=pallet_segments.pallet_id)),
                       production_code=COALESCE(NULLIF(production_code,''),(SELECT production_code FROM pallet_records p WHERE p.id=pallet_segments.pallet_id)),
                       exp_date=COALESCE(NULLIF(exp_date,''),(SELECT exp_date FROM pallet_records p WHERE p.id=pallet_segments.pallet_id))""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_segment_pallet ON pallet_segments(pallet_id, seq)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_segment_shift ON pallet_segments(shift)")
        # Palet lama (sebelum fitur ini) otomatis menjadi palet dengan satu segmen.
        conn.execute("""
            INSERT INTO pallet_segments (pallet_id, seq, shift, group_name, operator, product_name,
                                         production_code, exp_date, carton_start, carton_end, quantity, created_by, created_at)
            SELECT id, 1, shift, group_name, operator, product_name, production_code, exp_date,
                   carton_start, carton_end, carton_quantity, created_by, created_at
            FROM pallet_records WHERE id NOT IN (SELECT pallet_id FROM pallet_segments)""")
    _ensure_batch_constraints()
    _install_protections()


# --------------------------------------------------------------------------- pengguna
def _public_user(row):
    d = dict(row)
    d.pop("password_hash", None)
    d.pop("salt", None)
    return d


_DUMMY_HASH = hash_password("kata-sandi-tiruan-untuk-menyamakan-waktu")


def _verify_actor(actor):
    """Peran & status akun SELALU dibaca ulang dari database (bukan dari salinan sesi), sehingga akun yang
    dinonaktifkan/diturunkan langsung kehilangan akses dan nama/peran tidak bisa dipalsukan."""
    if not isinstance(actor, dict) or actor.get("id") is None:
        raise PermissionError("Sesi tidak valid. Silakan login ulang.")
    with session() as conn:
        row = conn.execute("SELECT id, username, full_name, role, active FROM users WHERE id = ?",
                           (actor["id"],)).fetchone()
    if row is None or not row["active"]:
        raise PermissionError("Akun tidak aktif atau sesi tidak valid. Silakan login ulang.")
    return dict(row)


def _require_admin(actor):
    verified = _verify_actor(actor)
    if verified["role"] != "admin":
        raise PermissionError("Hanya admin yang dapat melakukan tindakan ini.")
    return verified


def authenticate(username, password, role):
    """Login per portal. Setelah MAX_FAILED_LOGINS kali gagal berturut-turut akun dikunci LOCK_MINUTES menit."""
    if role not in ROLES or not isinstance(password, str):
        return None
    username = (username or "").strip()
    locked_minutes = None
    user = None
    with session(immediate=True) as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        now = datetime.now()
        if row is None:
            verify_password(password, *_DUMMY_HASH)          # samakan waktu respons agar nama pengguna tidak bisa ditebak
            _log(conn, username[:50], "LOGIN_GAGAL", None, f"portal {role}")
        else:
            locked_until = None
            if row["locked_until"]:
                try:
                    locked_until = datetime.strptime(row["locked_until"], "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    locked_until = None
            if locked_until and locked_until > now:
                locked_minutes = int((locked_until - now).total_seconds() // 60) + 1
                _log(conn, row["username"], "LOGIN_TERKUNCI", None, f"portal {role}")
            else:
                ok = bool(row["active"]) and row["role"] == role and verify_password(
                    password, row["password_hash"], row["salt"])
                if ok:
                    conn.execute("UPDATE users SET last_login=?, failed_attempts=0, locked_until=NULL WHERE id=?",
                                 (now_str(), row["id"]))
                    _log(conn, row["username"], "LOGIN", None, f"portal {role}")
                    user = _public_user(row)
                else:
                    failed = (row["failed_attempts"] or 0) + 1
                    if failed >= MAX_FAILED_LOGINS:
                        until = (now + timedelta(minutes=LOCK_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
                        conn.execute("UPDATE users SET failed_attempts=0, locked_until=? WHERE id=?", (until, row["id"]))
                        _log(conn, row["username"], "AKUN_DIKUNCI", None, f"{failed} kali gagal; kunci {LOCK_MINUTES} menit")
                    else:
                        conn.execute("UPDATE users SET failed_attempts=? WHERE id=?", (failed, row["id"]))
                    _log(conn, row["username"], "LOGIN_GAGAL", None, f"portal {role}")
    if locked_minutes is not None:
        raise AccountLocked(f"Akun terkunci sementara karena terlalu banyak percobaan gagal. "
                            f"Coba lagi dalam {locked_minutes} menit atau minta admin membuka kunci.")
    return user


def list_users():
    with session() as conn:
        return [_public_user(r) for r in conn.execute(
            "SELECT * FROM users ORDER BY role, username")]


def _ensure_other_admin(conn, user_id):
    others = conn.execute(
        "SELECT COUNT(*) FROM users WHERE role='admin' AND active=1 AND id<>?", (user_id,)).fetchone()[0]
    if others == 0:
        raise ValueError("Harus ada minimal satu admin aktif.")


def create_user(username, full_name, role, password, actor):
    actor = _require_admin(actor)
    username = (username or "").strip()
    full_name = _clean_text(full_name, "Nama lengkap", LIMITS["full_name"])
    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,30}", username):
        raise ValueError("Username 3-30 karakter: huruf, angka, titik, strip, underscore.")
    if role not in ROLES:
        raise ValueError("Peran tidak valid.")
    _validate_password(password, username)
    digest, salt = hash_password(password)
    try:
        with session() as conn:
            conn.execute(
                "INSERT INTO users (username, full_name, role, password_hash, salt, active, must_change, created_at)"
                " VALUES (?,?,?,?,?,1,?,?)",
                (username, full_name, role, digest, salt, 1 if role == "admin" else 0, now_str()))
            _log(conn, actor["username"], "USER_TAMBAH", None, f"{username} ({role})")
    except sqlite3.IntegrityError:
        raise ValueError("Username sudah dipakai.")


def update_user(user_id, full_name, role, active, actor):
    actor = _require_admin(actor)
    full_name = _clean_text(full_name, "Nama lengkap", LIMITS["full_name"])
    if role not in ROLES:
        raise ValueError("Peran tidak valid.")
    with session(immediate=True) as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise ValueError("Pengguna tidak ditemukan.")
        if row["role"] == "admin" and row["active"] and (role != "admin" or not active):
            _ensure_other_admin(conn, user_id)
        conn.execute("UPDATE users SET full_name=?, role=?, active=? WHERE id=?",
                     (full_name, role, 1 if active else 0, user_id))
        _log(conn, actor["username"], "USER_UBAH", None,
             f"{row['username']}: role={role}, aktif={int(bool(active))}")


def reset_password(user_id, new_password, actor):
    """Admin mengatur ulang password; sekaligus membuka kunci akun."""
    actor = _require_admin(actor)
    with session() as conn:
        row = conn.execute("SELECT username, role FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise ValueError("Pengguna tidak ditemukan.")
        _validate_password(new_password, row["username"])
        digest, salt = hash_password(new_password)
        # Operator/supervisor tidak boleh mengganti password sendiri, jadi tidak dipaksa.
        conn.execute("""UPDATE users SET password_hash=?, salt=?, must_change=?, failed_attempts=0,
                        locked_until=NULL WHERE id=?""",
                     (digest, salt, 1 if row["role"] == "admin" else 0, user_id))
        _log(conn, actor["username"], "USER_RESET_PASSWORD", None, row["username"])


def unlock_user(user_id, actor):
    actor = _require_admin(actor)
    with session() as conn:
        row = conn.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise ValueError("Pengguna tidak ditemukan.")
        conn.execute("UPDATE users SET failed_attempts=0, locked_until=NULL WHERE id=?", (user_id,))
        _log(conn, actor["username"], "USER_BUKA_KUNCI", None, row["username"])


def change_password(user_id, new_password, old_password=None):
    with session() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if row is None:
            raise ValueError("Pengguna tidak ditemukan.")
        if row["role"] != "admin":
            raise PermissionError("Hanya admin yang dapat mengganti password. Hubungi admin untuk reset password.")
        _validate_password(new_password, row["username"])
        if old_password is not None and not verify_password(old_password, row["password_hash"], row["salt"]):
            raise ValueError("Password lama salah.")
        digest, salt = hash_password(new_password)
        conn.execute("UPDATE users SET password_hash=?, salt=?, must_change=0 WHERE id=?",
                     (digest, salt, user_id))
        _log(conn, row["username"], "GANTI_PASSWORD")


# --------------------------------------------------------------------------- produk & pengaturan
def list_products(active_only=False):
    sql = "SELECT * FROM products" + (" WHERE active=1" if active_only else "") + " ORDER BY name"
    with session() as conn:
        return [dict(r) for r in conn.execute(sql)]


def save_product(product_id, name, default_carton_qty, active, actor):
    """Exp date diisi manual oleh operator, jadi produk hanya menyimpan nama & jumlah karton default."""
    actor = _require_admin(actor)
    name = _clean_text(name, "Nama produk", LIMITS["product_name"])
    default_carton_qty = _clean_quantity(default_carton_qty, "Jumlah karton default")
    try:
        with session() as conn:
            if product_id is None:
                conn.execute("INSERT INTO products (name, default_carton_qty, active) VALUES (?,?,?)",
                             (name, int(default_carton_qty), 1 if active else 0))
                _log(conn, actor["username"], "PRODUK_TAMBAH", None, name)
            else:
                conn.execute("UPDATE products SET name=?, default_carton_qty=?, active=? WHERE id=?",
                             (name, int(default_carton_qty), 1 if active else 0, product_id))
                _log(conn, actor["username"], "PRODUK_UBAH", None,
                     f"{name}: qty={default_carton_qty}, aktif={int(bool(active))}")
    except sqlite3.IntegrityError:
        raise ValueError("Nama produk sudah terdaftar.")


def get_settings():
    with session() as conn:
        return {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM settings")}


def save_settings(values, actor):
    actor = _require_admin(actor)
    unknown = set(values) - set(SETTING_LIMITS)
    if unknown:
        raise ValueError(f"Pengaturan tidak dikenal: {', '.join(sorted(unknown))}")
    values = {k: _clean_text(v, k, SETTING_LIMITS[k], required=(k == "company_name")) for k, v in values.items()}
    with session() as conn:
        for key, value in values.items():
            conn.execute("INSERT INTO settings (key, value) VALUES (?,?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
        _log(conn, actor["username"], "PENGATURAN_UBAH", None, ", ".join(values))


def get_label_header():
    s = get_settings()
    return {"company": s.get("company_name", ""), "division": s.get("division_name", ""),
            "logo_path": s.get("logo_path", "")}


# --------------------------------------------------------------------------- line produksi
def list_lines(active_only=False):
    sql = "SELECT * FROM lines" + (" WHERE active=1" if active_only else "") + " ORDER BY name"
    with session() as conn:
        return [dict(r) for r in conn.execute(sql)]


def add_line(name, actor):
    actor = _require_admin(actor)
    name = _clean_text(name, "Nama line", LIMITS["line_name"])
    try:
        with session() as conn:
            conn.execute("INSERT INTO lines (name, active) VALUES (?, 1)", (name,))
            _log(conn, actor["username"], "LINE_TAMBAH", None, name)
    except sqlite3.IntegrityError:
        raise ValueError("Nama line sudah terdaftar.")


def set_line_active(line_id, active, actor):
    """Line tidak diganti namanya agar riwayat label tetap konsisten; cukup dinonaktifkan."""
    actor = _require_admin(actor)
    with session() as conn:
        row = conn.execute("SELECT name FROM lines WHERE id=?", (line_id,)).fetchone()
        if row is None:
            raise ValueError("Line tidak ditemukan.")
        conn.execute("UPDATE lines SET active=? WHERE id=?", (1 if active else 0, line_id))
        _log(conn, actor["username"], "LINE_UBAH", None, f"{row['name']}: aktif={int(bool(active))}")


# --------------------------------------------------------------------------- palet
def _record(row):
    d = dict(row)
    d["production_date_display"] = datetime.strptime(d["production_date"], "%Y-%m-%d").strftime("%d-%m-%Y")
    return d


class BatchChangeRequired(ValueError):
    """Kompatibilitas exception lama; perubahan identitas kini ditangani sebagai segmen dalam palet."""

    def __init__(self, info):
        self.info = info
        detail = "; ".join(f"{label}: {old} → {new}" for label, old, new in info["changes"])
        super().__init__(f"Terdeteksi pergantian batch ({detail}). Konfirmasi diperlukan karena "
                         "penomoran palet dan karton dimulai dari awal.")


def _norm(value):
    return str(value or "").strip().upper()


def _batch_changes(last, product=None, code=None, exp_date=None):
    """Perbedaan batch terhadap palet terakhir di line. Nilai None/kosong tidak dibandingkan."""
    changes = []
    for label, key, new in (("Produk", "product_name", product), ("Kode produksi", "production_code", code),
                            ("Exp. date", "exp_date", exp_date)):
        if str(new or "").strip() and _norm(new) != _norm(last[key]):
            changes.append((label, last[key], str(new).strip()))
    return changes


def _last_pallet_row(conn, production_iso, line_name):
    """Palet terbaru di line pada hari produksi tsb. (batch terbaru, nomor terbesar)."""
    return conn.execute("""
        SELECT * FROM pallet_records WHERE production_date = ? AND line_name = ?
        ORDER BY batch_no DESC, pallet_number DESC LIMIT 1""", (production_iso, line_name)).fetchone()


def _current_pallet_identity(conn, pallet_row):
    """Identitas produksi segmen terakhir; fallback ke header untuk database lama."""
    identity = dict(pallet_row)
    seg = conn.execute("SELECT product_name,production_code,exp_date FROM pallet_segments "
                       "WHERE pallet_id=? ORDER BY seq DESC LIMIT 1", (pallet_row["id"],)).fetchone()
    if seg:
        for key in ("product_name", "production_code", "exp_date"):
            if seg[key]:
                identity[key] = seg[key]
    return identity


def preview_numbering(production_date, line_name, product=None, code=None, exp_date=None):
    """Pratinjau tanpa reservasi: (nomor palet, nomor karton awal, batch_baru?, nomor batch).
    Bila produk/kode/exp berbeda dari palet terakhir di line ini, penomoran dimulai dari 1."""
    line = (line_name or "").strip()
    with session() as conn:
        last = _last_pallet_row(conn, production_date, line)
        if last is None:
            return 1, 1, False, 1
        if last["batch_closed"]:
            return 1, 1, True, last["batch_no"] + 1
        # Palet parsial selalu menjadi target berikutnya, baik identitas sama maupun berubah.
        # Kapasitasnya tetap dihitung dari produk pembuka palet di _unfinished_pallet().
        open_info = _unfinished_pallet(conn, line, production_date)
        if open_info is not None:
            open_row, capacity, remaining = open_info
            return open_row["pallet_number"], open_row["carton_end"] + 1, False, open_row["batch_no"]
        row = conn.execute("""
            SELECT COALESCE(MAX(pallet_number), 0) AS last_pallet, COALESCE(MAX(carton_end), 0) AS last_carton
            FROM pallet_records WHERE production_date = ? AND line_name = ? AND batch_no = ?""",
                           (production_date, line, last["batch_no"])).fetchone()
    return row["last_pallet"] + 1, row["last_carton"] + 1, False, last["batch_no"]


def preview_next_numbers(production_date, line_name):
    """Kompatibel: nomor berikutnya pada batch yang sedang berjalan."""
    pallet, carton, _, _ = preview_numbering(production_date, line_name)
    return pallet, carton


def batch_change_info(line_name, product=None, code=None, exp_date=None, production_date=None):
    """None bila palet baru melanjutkan batch yang sama. Selain itu info pergantian batch:
    changes [(label, lama, baru)], previous (palet terakhir), forced (batch ditutup supervisor)."""
    if not (line_name or "").strip():
        return None
    production_iso, _ = resolve_context(production_date, None)
    with session() as conn:
        last = _last_pallet_row(conn, production_iso, line_name.strip())
        if last is None:
            return None
        changes = _batch_changes(_current_pallet_identity(conn, last), product, code, exp_date)
        forced = bool(last["batch_closed"]) and not changes
        if not changes and not forced:
            return None
        previous = _attach_segments(conn, [_record(last)])[0]
    return {"changes": changes, "forced": forced, "previous": previous}


def _shift_index(shift):
    return SHIFTS.index(shift) if shift in SHIFTS else -1


def _join_unique(values):
    seen = []
    for v in values:
        if v and v not in seen:
            seen.append(v)
    return " + ".join(seen)


def _compact_shifts(segments):
    """['Shift 1', 'Shift 2'] -> 'Shift 1+2'."""
    shifts = []
    for seg in segments:
        if seg["shift"] not in shifts:
            shifts.append(seg["shift"])
    numbers = [x.replace("Shift ", "") for x in shifts]
    if numbers and all(n.isdigit() for n in numbers):
        return "Shift " + "+".join(numbers)
    return " + ".join(shifts)


def _attach_segments(conn, records):
    """Tambahkan rincian per shift dan status kapasitas ke setiap record palet."""
    segs = {}
    ids = [r["id"] for r in records]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        marks = ",".join("?" * len(chunk))
        for seg in conn.execute(
                f"SELECT * FROM pallet_segments WHERE pallet_id IN ({marks}) ORDER BY pallet_id, seq", chunk):
            segs.setdefault(seg["pallet_id"], []).append(dict(seg))
    capacities = {row["name"].lower(): row["default_carton_qty"]
                  for row in conn.execute("SELECT name, default_carton_qty FROM products")}
    for r in records:
        parts = segs.get(r["id"], [])
        r["segments"] = parts
        r["is_combined"] = len(parts) > 1
        r["shift_text"] = _compact_shifts(parts) if parts else r["shift"]
        r["group_text"] = _join_unique([x["group_name"] for x in parts]) if parts else r["group_name"]
        r["operator_text"] = _join_unique([x["operator"] for x in parts]) if parts else r["operator"]
        r["breakdown_text"] = (" · ".join(f"{x['shift']}: {x['quantity']}" for x in parts)
                               if len(parts) > 1 else "")
        identities = []
        for part in parts:
            identity = (part.get("product_name", ""), part.get("production_code", ""), part.get("exp_date", ""))
            if identity not in identities:
                identities.append(identity)
        r["identity_breakdown_text"] = (" | ".join(
            f"{x['carton_start']}-{x['carton_end']}: {x.get('product_name','')} / "
            f"{x.get('production_code','')} / Exp {x.get('exp_date','')}" for x in parts)
            if len(identities) > 1 else "")
        capacity = capacities.get(str(r["product_name"]).lower())
        r["capacity"] = capacity
        r["is_partial"] = bool(capacity is not None and r["carton_quantity"] < capacity
                               and not r.get("partial_closed"))
        notes = [r["status_note"]] if r.get("status_note") else []
        if r.get("partial_closed"):
            notes.append(f"Ditutup parsial: {r.get('partial_note') or '-'}")
        if r.get("batch_closed"):
            notes.append("Penomoran dimulai ulang setelah palet ini")
        r["note_text"] = " | ".join(notes)
    return records


def _short_shift(shift):
    return shift.replace("Shift ", "S")


def label_record(record, segment_seq=None):
    """Data cetak. segment_seq memilih label identitas tertentu untuk cetak ulang palet multi-identitas."""
    if segment_seq is not None:
        segment = next((x for x in record.get("segments", []) if x["seq"] == segment_seq), None)
        if segment is None:
            raise ValueError("Segmen label tidak ditemukan.")
        view = dict(record)
        view.update({"product_name": segment["product_name"],
                     "production_code": segment["production_code"], "exp_date": segment["exp_date"],
                     "carton_start": segment["carton_start"], "carton_end": segment["carton_end"],
                     "carton_quantity": segment["quantity"], "shift": segment["shift"],
                     "group_name": segment["group_name"], "operator": segment["operator"],
                     "is_combined": False, "breakdown_label": ""})
        view["qr_data"] = build_qr_data(view)
        return view
    if not record.get("is_combined"):
        return record
    view = dict(record)
    view["shift"] = record["shift_text"]
    view["group_name"] = record["group_text"]
    view["operator"] = record["operator_text"]
    view["breakdown_label"] = " + ".join(f"{_short_shift(x['shift'])}: {x['quantity']}"
                                         for x in record["segments"])
    return view


def get_pallet(pallet_id):
    with session() as conn:
        row = conn.execute("SELECT * FROM pallet_records WHERE id=?", (pallet_id,)).fetchone()
        if row is None:
            return None
        return _attach_segments(conn, [_record(row)])[0]


def create_pallet_record(data, user, new_batch=False):
    """Alokasi nomor palet/karton + simpan, atomik. Tanggal & shift dihitung ulang di sini.
    Bila produk/kode/exp berubah, identitas baru ditambahkan sebagai segmen. Jika palet masih parsial,
    segmen baru memakai nomor palet yang sama dan karton berlanjut. Kapasitas tetap milik produk awal."""
    user = _verify_actor(user)
    qty = _clean_quantity(data.get("carton_quantity"))
    status = data.get("status", "OK")
    if status not in STATUSES:
        raise ValueError("Status tidak valid.")
    note = _clean_text(data.get("status_note"), "Alasan HOLD", LIMITS["note"], required=(status == "HOLD"))
    data = dict(data, carton_quantity=qty, status_note=note)
    for key, label in (("production_code", "Kode produksi"), ("product_name", "Produk"), ("group_name", "Group"),
                       ("exp_date", "Exp. date"), ("line_name", "Line")):
        data[key] = _clean_text(data.get(key), label, LIMITS.get(key, 10))

    with session(immediate=True) as conn:
        production_iso, shift = resolve_context(data.get("production_date"), data.get("shift"))
        _assert_date_in_window(production_iso, user)
        if not conn.execute("SELECT 1 FROM lines WHERE name=? AND active=1",
                            (data["line_name"].strip(),)).fetchone():
            raise ValueError("Line tidak terdaftar atau nonaktif.")
        try:
            exp_day = datetime.strptime(data["exp_date"], "%d-%m-%Y").date()
        except ValueError:
            raise ValueError("Format Exp. date harus dd-mm-yyyy.")
        if exp_day <= datetime.strptime(production_iso, "%Y-%m-%d").date():
            raise ValueError("Exp. date harus setelah tanggal produksi.")
        line = data["line_name"].strip()
        last = _last_pallet_row(conn, production_iso, line)
        batch_no, restart = 1, False
        if last is not None and user["role"] == "operator":  # shift tidak boleh mundur (cegah salah pilih shift)
            last_seg = conn.execute("SELECT shift FROM pallet_segments WHERE pallet_id = ? ORDER BY seq DESC LIMIT 1",
                                    (last["id"],)).fetchone()
            if last_seg is not None and _shift_index(shift) < _shift_index(last_seg["shift"]):
                raise ValueError(f"Shift yang dipilih ({shift}) lebih awal dari palet terakhir di line ini "
                                 f"(PALET {last['pallet_number']:03d}, {last_seg['shift']}). Periksa pilihan shift. "
                                 "Input susulan mundur hanya dapat dilakukan supervisor/admin.")
        changes = []
        append_to_existing = False
        append_capacity = None
        append_remaining = None
        if last is not None:
            changes = _batch_changes(_current_pallet_identity(conn, last), data["product_name"],
                                     data["production_code"], data["exp_date"])
            if last["batch_closed"]:
                batch_no, restart = last["batch_no"] + 1, True
            elif changes:
                unfinished = _unfinished_pallet(conn, line, production_iso)
                if unfinished is not None:
                    pallet_row, append_capacity, append_remaining = unfinished
                    if _last_segment_is_earlier(conn, pallet_row["id"], shift):
                        raise ValueError(
                            f"PALET {pallet_row['pallet_number']:03d} berasal dari shift sebelumnya. "
                            "Selesaikan melalui fungsi Lanjutkan Palet terlebih dahulu; "
                            "perubahan identitas diterapkan setelah aturan shift ini diselesaikan."
                        )
                    if qty > append_remaining:
                        raise ValueError(
                            f"Pergantian identitas produksi terjadi di PALET {pallet_row['pallet_number']:03d}. "
                            f"Kapasitas palet mengikuti produk awal ({append_capacity} karton); "
                            f"sisa yang dapat dimasukkan hanya {append_remaining} karton. "
                            "Kurangi jumlah cetak untuk menyelesaikan palet ini terlebih dahulu."
                        )
                    append_to_existing = True
                    batch_no = pallet_row["batch_no"]
                    last = pallet_row
                else:
                    # Palet sebelumnya sudah penuh/ditutup. Identitas baru memakai nomor palet berikutnya
                    # dalam urutan produksi yang sama; pergantian identitas bukan batch baru.
                    batch_no = last["batch_no"]
            else:
                batch_no = last["batch_no"]
                unfinished = _unfinished_pallet(conn, line, production_iso)
                if unfinished is not None:
                    u_row, append_capacity, append_remaining = unfinished
                    label = f"PALET {u_row['pallet_number']:03d}"
                    have = f"baru berisi {u_row['carton_quantity']} dari {append_capacity} karton"
                    if _last_segment_is_earlier(conn, u_row["id"], shift):
                        raise ValueError(
                            f"{label} berasal dari shift sebelumnya ({have}). "
                            f"Lanjutkan palet melalui fungsi Lanjutkan Palet terlebih dahulu "
                            f"(sisa {append_remaining} karton); aturan pergantian shift tetap berlaku."
                        )
                    if qty > append_remaining:
                        raise ValueError(
                            f"{label} {have}. Sisa yang dapat dimasukkan hanya {append_remaining} karton. "
                            "Kurangi jumlah cetak agar tidak melewati kapasitas produk awal."
                        )
                    # Identitas tetap dan shift sama: tambahkan segmen pencatatan pada palet fisik yang sama.
                    append_to_existing = True
                    last = u_row
        if append_to_existing:
            pallet_id = last["id"]
            start_carton = last["carton_end"] + 1
            end_carton = start_carton + qty - 1
            seq = conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM pallet_segments WHERE pallet_id=?",
                               (pallet_id,)).fetchone()[0]
            conn.execute("""INSERT INTO pallet_segments
                (pallet_id,seq,shift,group_name,operator,product_name,production_code,exp_date,
                 carton_start,carton_end,quantity,created_by,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (pallet_id, seq, shift, data["group_name"].strip(), user["full_name"],
                 data["product_name"].strip(), data["production_code"].strip(), data["exp_date"],
                 start_carton, end_carton, qty, user["username"], now_str()))
            total_qty = last["carton_quantity"] + qty
            aggregate = dict(last)
            aggregate["carton_quantity"] = total_qty
            aggregate["carton_end"] = end_carton
            aggregate["qr_data"] = build_qr_data(aggregate)
            conn.execute("""UPDATE pallet_records SET carton_quantity=?,carton_end=?,qr_data=?,
                         updated_by=?,updated_at=? WHERE id=?""",
                         (total_qty,end_carton,aggregate["qr_data"],user["username"],now_str(),pallet_id))
            if changes:
                action = "IDENTITAS_PRODUK_BERUBAH"
                detail = f"{'; '.join(f'{a}: {b} -> {c}' for a,b,c in changes)}; "
            else:
                action = "PALET_LENGKAPI_SHIFT_SAMA"
                detail = "Melengkapi palet pada shift yang sama; "
            _log(conn, user["username"], action, pallet_id,
                 f"{detail}PALET {last['pallet_number']:03d}, karton {start_carton}-{end_carton}; "
                 f"kapasitas produk awal {append_capacity}")
            saved_row = conn.execute("SELECT * FROM pallet_records WHERE id=?", (pallet_id,)).fetchone()
            result = _attach_segments(conn, [_record(saved_row)])[0]
            # Label fisik yang baru dicetak harus menampilkan identitas segmen ini, bukan header lama.
            result.update({"carton_start": start_carton, "carton_end": end_carton,
                           "carton_quantity": qty, "product_name": data["product_name"].strip(),
                           "production_code": data["production_code"].strip(), "exp_date": data["exp_date"],
                           "group_name": data["group_name"].strip(), "shift": shift,
                           "operator": user["full_name"], "status": status,
                           "is_combined": False, "shift_text": shift, "group_text": data["group_name"].strip(),
                           "operator_text": user["full_name"]})
            result["qr_data"] = build_qr_data(result)
            result["breakdown_label"] = ""
            return result

        if restart or last is None:
            last_pallet, last_carton = 0, 0
        else:
            row = conn.execute("""
                SELECT COALESCE(MAX(pallet_number), 0) AS last_pallet, COALESCE(MAX(carton_end), 0) AS last_carton
                FROM pallet_records WHERE production_date = ? AND line_name = ? AND batch_no = ?""",
                               (production_iso, line, batch_no)).fetchone()
            last_pallet, last_carton = row["last_pallet"], row["last_carton"]
        record = {
            "production_date": production_iso, "shift": shift,
            "pallet_number": last_pallet + 1, "batch_no": batch_no,
            "carton_start": last_carton + 1,
            "carton_quantity": qty,
            "production_code": data["production_code"].strip(),
            "exp_date": data["exp_date"], "product_name": data["product_name"].strip(),
            "group_name": data["group_name"].strip(), "line_name": data["line_name"].strip(),
            "operator": user["full_name"],
        }
        record["carton_end"] = record["carton_start"] + qty - 1
        record["qr_data"] = build_qr_data(record)
        cur = conn.execute("""
            INSERT INTO pallet_records (
                production_date, shift, pallet_number, carton_start, carton_end, carton_quantity,
                production_code, exp_date, product_name, operator, qr_data, group_name, line_name,
                status, status_note, created_by, created_at, batch_no
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            record["production_date"], record["shift"], record["pallet_number"],
            record["carton_start"], record["carton_end"], qty, record["production_code"],
            record["exp_date"], record["product_name"], record["operator"], record["qr_data"],
            record["group_name"], record["line_name"], status, note if status == "HOLD" else "",
            user["username"], now_str(), batch_no))
        pallet_id = cur.lastrowid
        conn.execute("""
            INSERT INTO pallet_segments (pallet_id, seq, shift, group_name, operator, product_name,
                                         production_code, exp_date, carton_start, carton_end, quantity, created_by, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            pallet_id, 1, shift, record["group_name"], record["operator"], record["product_name"],
            record["production_code"], record["exp_date"], record["carton_start"],
            record["carton_end"], qty, user["username"], now_str()))
        _log(conn, user["username"], "PALET_BUAT", pallet_id,
             f"{production_iso} {shift} batch {batch_no} palet {record['pallet_number']:03d} "
             f"karton {record['carton_start']}-{record['carton_end']} status={status}")
    return get_pallet(pallet_id)


def _where(f, by_segment=False):
    """Klausa WHERE. Tabel palet selalu beralias p; bila by_segment, segmen beralias s."""
    clauses, params = [], []
    if f.get("date_from"):
        clauses.append("p.production_date >= ?"); params.append(f["date_from"])
    if f.get("date_to"):
        clauses.append("p.production_date <= ?"); params.append(f["date_to"])
    if f.get("shift"):
        if by_segment:
            clauses.append("s.shift = ?")
        else:  # palet gabungan tampil di setiap shift yang mengerjakannya
            clauses.append("EXISTS (SELECT 1 FROM pallet_segments sx WHERE sx.pallet_id = p.id AND sx.shift = ?)")
        params.append(f["shift"])
    for key, column in (("line", "p.line_name"), ("status", "p.status"), ("product", "p.product_name")):
        if f.get(key):
            clauses.append(f"{column} = ?"); params.append(f[key])
    if f.get("text"):
        like = f"%{f['text']}%"
        clauses.append("(p.production_code LIKE ? OR p.product_name LIKE ? OR EXISTS ("
                       "SELECT 1 FROM pallet_segments tx WHERE tx.pallet_id = p.id "
                       "AND (tx.operator LIKE ? OR tx.group_name LIKE ?)))")
        params += [like] * 4
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def list_pallets(filters=None, limit=5000):
    """Satu baris = satu PALET FISIK (dengan rincian segmen per shift)."""
    where, params = _where(filters or {})
    with session() as conn:
        rows = conn.execute(
            f"SELECT p.* FROM pallet_records p{where} "
            "ORDER BY p.production_date DESC, p.line_name, p.batch_no DESC, p.pallet_number DESC LIMIT ?",
            (*params, limit)).fetchall()
        return _attach_segments(conn, [_record(r) for r in rows])


def summarize_pallets(filters=None):
    """Ringkasan per tanggal + shift + line + produk, dihitung dari segmen: palet lanjutan dihitung
    di setiap shift yang mengerjakannya (Shift 1: 100 karton, Shift 2: 50 karton)."""
    where, params = _where(filters or {}, by_segment=True)
    with session() as conn:
        rows = conn.execute(f"""
            SELECT p.production_date, s.shift, p.line_name, p.product_name,
                   COUNT(*) AS pallets, SUM(s.quantity) AS cartons,
                   SUM(p.status='HOLD') AS hold_pallets,
                   SUM(CASE WHEN p.status='HOLD' THEN s.quantity ELSE 0 END) AS hold_cartons,
                   SUM(s.seq > 1) AS continued_pallets
            FROM pallet_segments s JOIN pallet_records p ON p.id = s.pallet_id{where}
            GROUP BY p.production_date, s.shift, p.line_name, p.product_name
            ORDER BY p.production_date DESC, s.shift, p.line_name, p.product_name""", params).fetchall()
    return [dict(r) for r in rows]


def list_pallet_products():
    with session() as conn:
        return [r[0] for r in conn.execute("SELECT DISTINCT product_name FROM pallet_records ORDER BY 1")]


def list_pallet_lines():
    with session() as conn:
        return [r[0] for r in conn.execute(
            "SELECT DISTINCT line_name FROM pallet_records WHERE line_name<>'' ORDER BY 1")]


def is_last_pallet(pallet_id):
    """True bila palet ini yang terakhir pada line, hari produksi, dan batch-nya."""
    with session() as conn:
        row = conn.execute("SELECT production_date, line_name, batch_no, carton_end FROM pallet_records WHERE id=?",
                           (pallet_id,)).fetchone()
        if row is None:
            return False
        top = conn.execute("""SELECT MAX(carton_end) FROM pallet_records
                              WHERE production_date=? AND line_name=? AND batch_no=?""",
                           (row["production_date"], row["line_name"], row["batch_no"])).fetchone()[0]
    return row["carton_end"] == top


def _unfinished_pallet(conn, line_name, production_iso):
    """
    Palet TERAKHIR di line ini pada hari produksi yang dipilih bila belum penuh, atau None.
    Dihitung belum penuh bila: status OK, belum ditutup parsial oleh supervisor, produknya punya
    kapasitas (jumlah karton default) dan jumlah karton < kapasitas. Palet HOLD dikecualikan
    (sudah dipisahkan karena masalah) agar tidak menahan produksi.
    Return (row, kapasitas, sisa).
    """
    row = _last_pallet_row(conn, production_iso, line_name)
    if row is None or row["status"] != "OK" or row["partial_closed"] or row["batch_closed"]:
        return None
    product = conn.execute("SELECT default_carton_qty FROM products WHERE name = ?",
                           (row["product_name"],)).fetchone()
    if product is None:
        return None
    capacity = product["default_carton_qty"]
    remaining = capacity - row["carton_quantity"]
    if remaining <= 0:
        return None
    return row, capacity, remaining


def _last_segment_is_earlier(conn, pallet_id, shift):
    """True bila segmen terakhir palet dikerjakan shift yang lebih awal dari shift yang dipilih."""
    last = conn.execute("SELECT shift FROM pallet_segments WHERE pallet_id = ? ORDER BY seq DESC LIMIT 1",
                        (pallet_id,)).fetchone()
    return last is not None and _shift_index(last["shift"]) < _shift_index(shift)


def _open_pallet_row(conn, line_name, production_iso, shift):
    """Palet belum penuh yang WAJIB dilanjutkan shift yang dipilih (segmen terakhirnya dari shift lebih awal)."""
    found = _unfinished_pallet(conn, line_name, production_iso)
    if found is None or not _last_segment_is_earlier(conn, found[0]["id"], shift):
        return None
    return found


def pallet_block_info(line_name, production_date=None, shift=None):
    """
    Palet tidak boleh dibiarkan parsial. Selama palet terakhir di line ini belum penuh, palet baru
    tidak boleh dibuat. Return None bila boleh; selain itu dict:
      kind 'continue'   : palet dari shift sebelumnya -> shift ini wajib melanjutkannya
      kind 'same_shift' : shift belum berganti -> palet harus dilengkapi lebih dulu
      pallet            : record palet (dengan 'capacity' dan 'remaining')
    """
    if not (line_name or "").strip():
        return None
    production_iso, shift = resolve_context(production_date, shift)
    with session() as conn:
        found = _unfinished_pallet(conn, line_name.strip(), production_iso)
        if found is None:
            return None
        row, capacity, remaining = found
        earlier = _last_segment_is_earlier(conn, row["id"], shift)
        record = _attach_segments(conn, [_record(row)])[0]
    record["capacity"], record["remaining"] = capacity, remaining
    return {"kind": "continue" if earlier else "same_shift", "pallet": record}


def find_open_pallet(line_name, production_date=None, shift=None):
    """Palet belum penuh dari shift sebelumnya yang wajib dilanjutkan, atau None."""
    info = pallet_block_info(line_name, production_date, shift)
    return info["pallet"] if info and info["kind"] == "continue" else None


def continue_pallet(pallet_id, quantity, group_name, user, production_date=None, shift=None):
    """Shift berjalan menyelesaikan sisa karton pada palet yang SAMA. Total palet bertambah, nomor palet
    tetap, nomor karton lanjutan menyambung, dan jumlah dicatat sebagai segmen shift ini."""
    user = _verify_actor(user)
    qty = _clean_quantity(quantity, "Jumlah karton lanjutan")
    group_name = _clean_text(group_name, "Group", LIMITS["group_name"])
    production_iso, shift = resolve_context(production_date, shift)
    _assert_date_in_window(production_iso, user)
    with session(immediate=True) as conn:
        row = conn.execute("SELECT * FROM pallet_records WHERE id=?", (pallet_id,)).fetchone()
        if row is None:
            raise ValueError("Palet tidak ditemukan.")
        found = _open_pallet_row(conn, row["line_name"], production_iso, shift)
        if found is None or found[0]["id"] != pallet_id:
            raise ValueError("Palet ini tidak dapat dilanjutkan. Syaratnya: hari produksi sama, shift lebih akhir, "
                             "status OK, belum penuh, dan masih menjadi palet terakhir di line tersebut.")
        _, capacity, remaining = found
        if qty > remaining:
            raise ValueError(f"Jumlah melebihi sisa kapasitas palet ({remaining} karton).")
        seq = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM pallet_segments WHERE pallet_id=?",
                           (pallet_id,)).fetchone()[0]
        current_identity = _current_pallet_identity(conn, row)
        start, end = row["carton_end"] + 1, row["carton_end"] + qty
        conn.execute("""
            INSERT INTO pallet_segments (pallet_id, seq, shift, group_name, operator, product_name,
                                         production_code, exp_date, carton_start, carton_end, quantity, created_by, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", (pallet_id, seq, shift, group_name, user["full_name"],
                current_identity["product_name"], current_identity["production_code"],
                current_identity["exp_date"], start, end, qty,
                user["username"], now_str()))
        record = dict(row)
        record["carton_quantity"] = row["carton_quantity"] + qty
        record["carton_end"] = end
        record["qr_data"] = build_qr_data(record)
        conn.execute("""UPDATE pallet_records SET carton_quantity=?, carton_end=?, qr_data=?,
                        updated_by=?, updated_at=? WHERE id=?""",
                     (record["carton_quantity"], end, record["qr_data"], user["username"], now_str(), pallet_id))
        _log(conn, user["username"], "PALET_LANJUT", pallet_id,
             f"{shift} (group {group_name}) +{qty} karton {start}-{end}; total {record['carton_quantity']}/{capacity}")
    return get_pallet(pallet_id)


def close_partial_pallet(pallet_id, reason, user, restart_numbering=False):
    """Pengecualian oleh supervisor/admin: palet dibiarkan parsial secara resmi (mis. ganti produk atau
    produksi berhenti). Alasan wajib dan tercatat di log. Setelahnya palet baru boleh dibuat di line itu.
    restart_numbering=True: palet berikutnya di line ini memulai batch baru (penomoran dari 1)."""
    user = _verify_actor(user)
    if not is_staff(user):
        raise PermissionError("Hanya supervisor/admin yang dapat menutup palet parsial.")
    reason = _clean_text(reason, "Alasan", LIMITS["note"])
    with session(immediate=True) as conn:
        row = conn.execute("SELECT * FROM pallet_records WHERE id=?", (pallet_id,)).fetchone()
        if row is None:
            raise ValueError("Palet tidak ditemukan.")
        product = conn.execute("SELECT default_carton_qty FROM products WHERE name = ?",
                               (row["product_name"],)).fetchone()
        if row["partial_closed"]:
            raise ValueError("Palet ini sudah ditutup parsial.")
        if product is None or row["carton_quantity"] >= product["default_carton_qty"]:
            raise ValueError("Palet ini sudah penuh, tidak perlu ditutup parsial.")
        if restart_numbering:
            last = _last_pallet_row(conn, row["production_date"], row["line_name"])
            if last["id"] != pallet_id:
                raise ValueError("Mulai penomoran dari awal hanya dapat dipilih untuk palet terakhir di line tersebut.")
        conn.execute("""UPDATE pallet_records SET partial_closed=1, partial_note=?, batch_closed=?,
                        updated_by=?, updated_at=? WHERE id=?""",
                     (reason, 1 if restart_numbering else 0, user["username"], now_str(), pallet_id))
        _log(conn, user["username"], "PALET_TUTUP_PARSIAL", pallet_id,
             f"{row['carton_quantity']} dari {product['default_carton_qty']} karton"
             f"{' | penomoran dimulai ulang' if restart_numbering else ''} | alasan: {reason}")
    return get_pallet(pallet_id)


def _assert_operator_scope(record, user):
    if user["role"] == "operator" and abs(_days_from_clock(record["production_date"])) > OPERATOR_SCOPE_DAYS:
        raise PermissionError("Operator hanya dapat memproses palet pada hari produksi berjalan (kemarin sampai besok).")


def assert_can_reprint(record, user):
    _assert_operator_scope(record, _verify_actor(user))


def mark_printed(pallet_id, copies, user, reprint=False):
    user = _verify_actor(user)
    copies = _clean_quantity(copies, "Jumlah salinan", maximum=999)
    with session() as conn:
        conn.execute("UPDATE pallet_records SET printed_count = printed_count + ?, last_printed_at = ? WHERE id = ?",
                     (int(copies), now_str(), pallet_id))
        _log(conn, user["username"], "PALET_CETAK_ULANG" if reprint else "PALET_CETAK", pallet_id,
             f"{copies} salinan")


def set_pallet_status(pallet_id, new_status, note, user):
    """Operator: hanya OK -> HOLD pada hari produksi berjalan. Supervisor/admin: bebas."""
    user = _verify_actor(user)
    if new_status not in STATUSES:
        raise ValueError("Status tidak valid.")
    note = _clean_text(note, "Catatan/alasan", LIMITS["note"])
    with session(immediate=True) as conn:
        row = conn.execute("SELECT * FROM pallet_records WHERE id=?", (pallet_id,)).fetchone()
        if row is None:
            raise ValueError("Palet tidak ditemukan.")
        if row["status"] == new_status:
            raise ValueError(f"Palet sudah berstatus {new_status}.")
        if new_status == "OK" and not is_staff(user):
            raise PermissionError("Hanya supervisor/admin yang dapat mengubah HOLD menjadi OK.")
        _assert_operator_scope(row, user)
        conn.execute("UPDATE pallet_records SET status=?, status_note=?, updated_by=?, updated_at=? WHERE id=?",
                     (new_status, note, user["username"], now_str(), pallet_id))
        _log(conn, user["username"], "PALET_STATUS", pallet_id, f"{row['status']} -> {new_status}: {note}")
    return get_pallet(pallet_id)


def update_pallet(pallet_id, changes, reason, user):
    """Koreksi data palet oleh supervisor/admin. QR dibuat ulang; setiap perubahan dicatat."""
    user = _verify_actor(user)
    if not is_staff(user):
        raise PermissionError("Hanya supervisor/admin yang dapat mengubah data palet.")
    reason = _clean_text(reason, "Alasan perubahan", LIMITS["note"])
    unknown = set(changes) - set(EDITABLE_FIELDS)
    if unknown:
        raise ValueError(f"Kolom tidak boleh diubah: {', '.join(sorted(unknown))}")

    clean = {}
    for key, value in changes.items():
        if key == "carton_quantity":
            value = _clean_quantity(value)
        else:
            value = _clean_text(value, FIELD_LABELS[key], LIMITS.get(key, 60))
        if key == "shift" and value not in SHIFTS:
            raise ValueError("Shift tidak valid.")
        if key == "exp_date":
            try:
                datetime.strptime(value, "%d-%m-%Y")
            except ValueError:
                raise ValueError("Format Exp. date harus dd-mm-yyyy.")
        clean[key] = value

    with session(immediate=True) as conn:
        row = conn.execute("SELECT * FROM pallet_records WHERE id=?", (pallet_id,)).fetchone()
        if row is None:
            raise ValueError("Palet tidak ditemukan.")
        diff = {k: v for k, v in clean.items() if row[k] != v}
        if not diff:
            raise ValueError("Tidak ada perubahan data.")
        if "exp_date" in diff and (datetime.strptime(diff["exp_date"], "%d-%m-%Y").date()
                                   <= datetime.strptime(row["production_date"], "%Y-%m-%d").date()):
            raise ValueError("Exp. date harus setelah tanggal produksi.")
        if "line_name" in diff and not conn.execute("SELECT 1 FROM lines WHERE name=?",
                                                    (diff["line_name"],)).fetchone():
            raise ValueError("Line tidak terdaftar.")
        segments = [dict(x) for x in conn.execute(
            "SELECT * FROM pallet_segments WHERE pallet_id=? ORDER BY seq", (pallet_id,))]
        if len(segments) > 1 and {"shift", "group_name", "operator"} & set(diff):
            raise ValueError("Palet gabungan beberapa shift: shift, group, dan operator mengikuti segmen "
                             "masing-masing dan tidak dapat diubah dari sini.")
        record = dict(row)
        if "carton_quantity" in diff or "line_name" in diff:
            top = conn.execute(
                """SELECT MAX(carton_end) FROM pallet_records
                   WHERE production_date=? AND line_name=? AND batch_no=?""",
                (row["production_date"], row["line_name"], row["batch_no"])).fetchone()[0]
            if row["carton_end"] != top:
                raise ValueError("Jumlah karton atau line hanya dapat diubah pada palet TERAKHIR di batch tersebut "
                                 "(line dan hari produksi yang sama), karena akan menggeser nomor palet/karton sesudahnya.")
        record.update(diff)
        if "line_name" in diff:  # pindah line: ikut batch yang sama di line tujuan, nomor berikutnya
            source_last = _last_pallet_row(conn, row["production_date"], row["line_name"])
            if source_last["id"] != pallet_id:
                raise ValueError("Pindah line hanya dapat dilakukan pada palet terakhir di line asal; "
                                 "setelah palet ini sudah ada batch lain.")
            target_last = _last_pallet_row(conn, row["production_date"], record["line_name"])
            if target_last is None:
                record["batch_no"], last_pallet, last_carton = 1, 0, 0
            else:
                if (_batch_changes(target_last, record["product_name"], record["production_code"], record["exp_date"])
                        or target_last["batch_closed"]):
                    raise ValueError("Line tujuan sedang mengerjakan batch lain (produk/kode/exp berbeda) "
                                     "sehingga palet tidak dapat dipindahkan ke sana.")
                target = conn.execute("""
                    SELECT COALESCE(MAX(pallet_number), 0) AS last_pallet, COALESCE(MAX(carton_end), 0) AS last_carton
                    FROM pallet_records WHERE production_date = ? AND line_name = ? AND batch_no = ?""",
                                      (row["production_date"], record["line_name"], target_last["batch_no"])).fetchone()
                record["batch_no"] = target_last["batch_no"]
                last_pallet, last_carton = target["last_pallet"], target["last_carton"]
            record["pallet_number"] = last_pallet + 1
            record["carton_start"] = last_carton + 1
        record["carton_end"] = record["carton_start"] + record["carton_quantity"] - 1
        record["qr_data"] = build_qr_data(record)
        if segments:  # jaga segmen tetap konsisten dengan palet
            if "line_name" in diff:  # nomor karton baru: geser semua segmen
                offset = record["carton_start"] - row["carton_start"]
                for seg in segments:
                    seg["carton_start"] += offset
                    seg["carton_end"] += offset
            if "carton_quantity" in diff:  # selisih dibebankan ke segmen shift TERAKHIR
                last = segments[-1]
                new_qty = last["quantity"] + (record["carton_quantity"] - row["carton_quantity"])
                if new_qty <= 0:
                    raise ValueError("Total jumlah karton tidak boleh lebih kecil dari jumlah segmen shift sebelumnya.")
                last["quantity"] = new_qty
                last["carton_end"] = last["carton_start"] + new_qty - 1
            if len(segments) == 1:
                segments[0].update(shift=record["shift"], group_name=record["group_name"],
                                   operator=record["operator"])
            for seg in segments:
                conn.execute("""UPDATE pallet_segments SET shift=?, group_name=?, operator=?, carton_start=?,
                                carton_end=?, quantity=? WHERE id=?""",
                             (seg["shift"], seg["group_name"], seg["operator"], seg["carton_start"],
                              seg["carton_end"], seg["quantity"], seg["id"]))
        conn.execute("""
            UPDATE pallet_records SET production_code=?, exp_date=?, product_name=?, shift=?, group_name=?, line_name=?,
                   operator=?, pallet_number=?, carton_start=?, carton_quantity=?, carton_end=?, qr_data=?, updated_by=?, updated_at=?,
                   batch_no=?
            WHERE id=?""", (
            record["production_code"], record["exp_date"], record["product_name"], record["shift"],
            record["group_name"], record["line_name"], record["operator"], record["pallet_number"],
            record["carton_start"], record["carton_quantity"], record["carton_end"],
            record["qr_data"], user["username"], now_str(), record["batch_no"], pallet_id))
        detail = "; ".join(f"{FIELD_LABELS[k]}: {row[k]!r} -> {v!r}" for k, v in diff.items())
        if "line_name" in diff:
            detail += (f"; Palet: {row['pallet_number']} -> {record['pallet_number']}; "
                       f"Karton: {row['carton_start']}-{row['carton_end']} -> "
                       f"{record['carton_start']}-{record['carton_end']}")
        _log(conn, user["username"], "PALET_UBAH", pallet_id, f"{detail} | alasan: {reason}")
    return get_pallet(pallet_id)


# --------------------------------------------------------------------------- cadangan & pemulihan
def _backup_dir(dest_dir=None):
    if dest_dir:
        return Path(dest_dir)
    configured = ""
    try:
        configured = get_settings().get("backup_dir", "")
    except sqlite3.DatabaseError:
        pass
    return Path(configured) if configured else DB_PATH.parent / "backups"


def list_backups(dest_dir=None):
    folder = _backup_dir(dest_dir)
    return sorted(folder.glob("labels_*.db")) if folder.exists() else []


def backup_database(dest_dir=None, keep=30):
    """Cadangan online yang konsisten (API backup SQLite) walau aplikasi lain sedang menulis. Berkas diverifikasi
    (integrity_check) sebelum dianggap berhasil; hanya `keep` cadangan terbaru yang disimpan."""
    folder = _backup_dir(dest_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"labels_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.db"
    src = sqlite3.connect(DB_PATH, timeout=30)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
        dst.execute("PRAGMA journal_mode=DELETE")  # berkas cadangan berdiri sendiri (tanpa -wal/-shm)
        verdict = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if verdict != "ok":
            raise RuntimeError(f"Cadangan gagal diverifikasi: {verdict}")
    except Exception:
        dst.close(); src.close()
        target.unlink(missing_ok=True)
        raise
    dst.close(); src.close()
    for old in sorted(folder.glob("labels_*.db"))[:-max(1, int(keep))]:
        old.unlink(missing_ok=True)
    return str(target)


def ensure_daily_backup(dest_dir=None, keep=30):
    """Satu cadangan per hari kalender. Return path cadangan baru, atau None bila hari ini sudah ada."""
    today = datetime.now().strftime("%Y%m%d")
    if any(p.name.startswith(f"labels_{today}_") for p in list_backups(dest_dir)):
        return None
    return backup_database(dest_dir, keep)


def check_integrity():
    """(True, 'ok') bila database sehat; (False, pesan) bila rusak atau tidak dapat dibuka."""
    try:
        conn = sqlite3.connect(DB_PATH, timeout=30)
        try:
            rows = [r[0] for r in conn.execute("PRAGMA integrity_check").fetchall()]
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        return False, str(exc)
    return (True, "ok") if rows == ["ok"] else (False, "; ".join(rows[:5]))


def restore_database(backup_path):
    """Pulihkan dari cadangan. Cadangan divalidasi dulu; berkas database lama DISIMPAN sebagai
    labels.db.rusak_<waktu> (bukan dihapus). Tutup aplikasi lain yang memakai database sebelum memulihkan."""
    backup_path = Path(backup_path)
    try:
        probe = sqlite3.connect(f"file:{backup_path.as_posix()}?mode=ro", uri=True)
        try:
            verdict = probe.execute("PRAGMA integrity_check").fetchone()[0]
            has_data = probe.execute("SELECT 1 FROM sqlite_master WHERE name='pallet_records'").fetchone()
        finally:
            probe.close()
    except sqlite3.DatabaseError as exc:
        raise ValueError(f"Berkas cadangan bukan database yang valid: {exc}")
    if verdict != "ok" or not has_data:
        raise ValueError("Berkas cadangan tidak lolos pemeriksaan integritas atau bukan database aplikasi ini.")
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        shutil.copy2(DB_PATH, DB_PATH.with_name(f"{DB_PATH.name}.rusak_{datetime.now().strftime('%Y%m%d_%H%M%S')}"))
    for ext in ("-wal", "-shm"):
        Path(str(DB_PATH) + ext).unlink(missing_ok=True)
    staging = DB_PATH.with_name(DB_PATH.name + ".pulih_tmp")
    shutil.copy2(backup_path, staging)
    os.replace(staging, DB_PATH)
    init_db()  # menerapkan migrasi bila cadangan berasal dari versi lebih lama


def list_audit(limit=500):
    with session() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))]

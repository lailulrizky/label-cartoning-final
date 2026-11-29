"""Persistent SQLite queue for immutable label snapshots."""
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from database import DB_PATH


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _connect():
    path = Path(DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_queue():
    with _connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS label_print_queue (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER,
            snapshot_json TEXT NOT NULL,
            copies INTEGER NOT NULL CHECK(copies > 0),
            added_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS label_print_jobs (
            id TEXT PRIMARY KEY, status TEXT NOT NULL,
            created_at TEXT NOT NULL, finished_at TEXT, error_message TEXT
        );
        CREATE TABLE IF NOT EXISTS label_print_job_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_id TEXT NOT NULL, queue_id INTEGER, source_id INTEGER,
            snapshot_json TEXT NOT NULL, copies INTEGER NOT NULL,
            added_by TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
            FOREIGN KEY(job_id) REFERENCES label_print_jobs(id) ON DELETE CASCADE
        );
        CREATE INDEX IF NOT EXISTS idx_label_queue_order ON label_print_queue(id);
        CREATE INDEX IF NOT EXISTS idx_label_job_items_order
            ON label_print_job_items(job_id, id);
        """)

def check_unfinished_print_jobs(self) -> None:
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
        btn_restore = box.addButton("Belum — Kembalikan ke Antrean", QMessageBox.ButtonRole.AcceptRole)
        btn_printed = box.addButton("Sudah Tercetak — Tandai Selesai", QMessageBox.ButtonRole.ActionRole)
        box.exec()

        if box.clickedButton() == btn_printed:
            recover_interrupted_job(job_id, "assume_printed")
        elif box.clickedButton() == btn_restore:
            recover_interrupted_job(job_id, "restore")

    self.refresh_queue_ui()

def _snapshot(data):
    if not isinstance(data, dict):
        raise TypeError("Data label harus berupa dictionary.")
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=str)


def add_to_queue(data, copies=1, source_id=None, added_by=""):
    copies = int(copies)
    if copies < 1:
        raise ValueError("Jumlah label minimal 1.")
    init_queue()
    with _connect() as conn:
        cur = conn.execute(
            """INSERT INTO label_print_queue
            (source_id,snapshot_json,copies,added_by,created_at)
            VALUES(?,?,?,?,?)""",
            (source_id, _snapshot(data), copies, str(added_by or ""), _now()),
        )
        return cur.lastrowid


def list_queue():
    init_queue()
    with _connect() as conn:
        rows = conn.execute(
            """SELECT id,source_id,snapshot_json,copies,added_by,created_at
            FROM label_print_queue ORDER BY id"""
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["data"] = json.loads(item.pop("snapshot_json"))
        result.append(item)
    return result


def queue_summary():
    items = list_queue()
    return {"items": len(items), "labels": sum(x["copies"] for x in items)}


def update_queue_copies(queue_id, copies):
    copies = int(copies)
    if copies < 1:
        raise ValueError("Jumlah label minimal 1.")
    init_queue()
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE label_print_queue SET copies=? WHERE id=?",
            (copies, int(queue_id)),
        )
        return cur.rowcount > 0


def remove_from_queue(queue_id):
    init_queue()
    with _connect() as conn:
        cur = conn.execute("DELETE FROM label_print_queue WHERE id=?", (int(queue_id),))
        return cur.rowcount > 0


def clear_queue():
    init_queue()
    with _connect() as conn:
        return conn.execute("DELETE FROM label_print_queue").rowcount


def begin_print_job():
    """Move current queue atomically into SPOOLING; never auto-resend after a crash."""
    init_queue()
    job_id, stamp = str(uuid.uuid4()), _now()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """SELECT id,source_id,snapshot_json,copies,added_by,created_at
            FROM label_print_queue ORDER BY id"""
        ).fetchall()
        if not rows:
            conn.rollback()
            return None
        conn.execute(
            "INSERT INTO label_print_jobs(id,status,created_at) VALUES(?, 'SPOOLING',?)",
            (job_id, stamp),
        )
        for r in rows:
            conn.execute(
                """INSERT INTO label_print_job_items
                (job_id,queue_id,source_id,snapshot_json,copies,added_by,created_at)
                VALUES(?,?,?,?,?,?,?)""",
                (job_id, r["id"], r["source_id"], r["snapshot_json"],
                 r["copies"], r["added_by"], r["created_at"]),
            )
        conn.execute("DELETE FROM label_print_queue")
        conn.commit()
    return {
        "job_id": job_id,
        "items": [{
            "id": r["id"], "source_id": r["source_id"],
            "data": json.loads(r["snapshot_json"]), "copies": r["copies"],
            "added_by": r["added_by"], "created_at": r["created_at"],
        } for r in rows],
    }


def complete_print_job(job_id):
    init_queue()
    with _connect() as conn:
        cur = conn.execute(
            """UPDATE label_print_jobs SET status='SUBMITTED',finished_at=?,
            error_message=NULL WHERE id=? AND status='SPOOLING'""",
            (_now(), str(job_id)),
        )
        return cur.rowcount > 0


def _restore_items(conn, job_id):
    rows = conn.execute(
        """SELECT queue_id,source_id,snapshot_json,copies,added_by,created_at
        FROM label_print_job_items WHERE job_id=? ORDER BY id""",
        (str(job_id),),
    ).fetchall()
    for r in rows:
        try:
            conn.execute(
                """INSERT INTO label_print_queue
                (id,source_id,snapshot_json,copies,added_by,created_at)
                VALUES(?,?,?,?,?,?)""",
                (r["queue_id"], r["source_id"], r["snapshot_json"],
                 r["copies"], r["added_by"], r["created_at"]),
            )
        except sqlite3.IntegrityError:
            conn.execute(
                """INSERT INTO label_print_queue
                (source_id,snapshot_json,copies,added_by,created_at)
                VALUES(?,?,?,?,?)""",
                (r["source_id"], r["snapshot_json"], r["copies"],
                 r["added_by"], r["created_at"]),
            )


def fail_print_job(job_id, error):
    """Restore to queue only when failure before submission is confirmed."""
    init_queue()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute(
            "SELECT status FROM label_print_jobs WHERE id=?", (str(job_id),)
        ).fetchone()
        if not job or job["status"] != "SPOOLING":
            conn.rollback()
            return False
        _restore_items(conn, job_id)
        conn.execute(
            """UPDATE label_print_jobs SET status='FAILED',finished_at=?,
            error_message=? WHERE id=?""",
            (_now(), str(error), str(job_id)),
        )
        conn.commit()
    return True


def list_unfinished_jobs():
    init_queue()
    with _connect() as conn:
        rows = conn.execute(
            """SELECT id,status,created_at,finished_at,error_message
            FROM label_print_jobs WHERE status IN ('SPOOLING','UNKNOWN')
            ORDER BY created_at"""
        ).fetchall()
    return [dict(r) for r in rows]


def recover_interrupted_job(job_id, action="restore"):
    """Operator decision after checking printer: restore or mark as submitted."""
    if action not in ("restore", "assume_printed"):
        raise ValueError("action harus 'restore' atau 'assume_printed'.")
    init_queue()
    with _connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        job = conn.execute(
            "SELECT status FROM label_print_jobs WHERE id=?", (str(job_id),)
        ).fetchone()
        if not job or job["status"] not in ("SPOOLING", "UNKNOWN"):
            conn.rollback()
            return False
        if action == "restore":
            _restore_items(conn, job_id)
            status = "RESTORED"
        else:
            status = "SUBMITTED"
        conn.execute(
            "UPDATE label_print_jobs SET status=?,finished_at=? WHERE id=?",
            (status, _now(), str(job_id)),
        )
        conn.commit()
    return True

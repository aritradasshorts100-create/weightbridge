"""SQLite WAL-mode database initialization, seeding, and online backup."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import logging
import os
from pathlib import Path
import secrets
import sqlite3
import threading
from typing import Iterator

from weighbridge.auth.security import Role, hash_password
from weighbridge.config import load_env_file

logger = logging.getLogger("weighbridge.db")


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT UNIQUE NOT NULL,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('ADMIN', 'OPERATOR', 'VIEWER')),
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vehicles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    vehicle_no TEXT UNIQUE NOT NULL,
    owner_name TEXT NOT NULL DEFAULT '',
    vehicle_type TEXT NOT NULL DEFAULT 'Truck',
    stored_tare_kg REAL NOT NULL DEFAULT 0.0,
    use_stored_tare INTEGER NOT NULL DEFAULT 0,
    max_capacity_kg REAL NOT NULL DEFAULT 45000.0,
    default_party TEXT NOT NULL DEFAULT '',
    default_material TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS parties (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    party_type TEXT NOT NULL DEFAULT 'BOTH',
    phone TEXT NOT NULL DEFAULT '',
    address TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS materials (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    code TEXT NOT NULL DEFAULT '',
    default_unit TEXT NOT NULL DEFAULT 'kg',
    active INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS ticket_sequences (
    seq_date TEXT PRIMARY KEY,
    last_seq INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS weighments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_no TEXT UNIQUE NOT NULL,
    vehicle_no TEXT NOT NULL,
    party_name TEXT NOT NULL DEFAULT '',
    material_name TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT 'AUTO',
    resolved_direction TEXT NOT NULL DEFAULT 'INBOUND',
    status TEXT NOT NULL CHECK (status IN ('OPEN', 'COMPLETED', 'CANCELLED')),
    weight_1_kg REAL NOT NULL,
    weight_1_time TEXT NOT NULL,
    weight_1_source TEXT NOT NULL DEFAULT 'AUTO',
    weight_1_photo TEXT NOT NULL DEFAULT '',
    weight_1_raw TEXT NOT NULL DEFAULT '',
    weight_1_stable_locked_kg REAL,
    weight_1_jump_detected INTEGER NOT NULL DEFAULT 0,
    weight_1_jump_detail TEXT NOT NULL DEFAULT '',
    weight_2_kg REAL,
    weight_2_time TEXT,
    weight_2_source TEXT NOT NULL DEFAULT 'AUTO',
    weight_2_photo TEXT NOT NULL DEFAULT '',
    weight_2_raw TEXT NOT NULL DEFAULT '',
    weight_2_stable_locked_kg REAL,
    weight_2_jump_detected INTEGER NOT NULL DEFAULT 0,
    weight_2_jump_detail TEXT NOT NULL DEFAULT '',
    used_stored_tare INTEGER NOT NULL DEFAULT 0,
    gross_weight_kg REAL,
    tare_weight_kg REAL,
    net_weight_kg REAL,
    unit TEXT NOT NULL DEFAULT 'kg',
    printed_weight_kg REAL,
    is_flagged INTEGER NOT NULL DEFAULT 0,
    flag_reasons_json TEXT NOT NULL DEFAULT '[]',
    flag_review_status TEXT NOT NULL DEFAULT 'NONE',
    flag_reviewed_by TEXT NOT NULL DEFAULT '',
    flag_reviewed_at TEXT NOT NULL DEFAULT '',
    flag_review_note TEXT NOT NULL DEFAULT '',
    manual_reason TEXT NOT NULL DEFAULT '',
    operator_username TEXT NOT NULL DEFAULT '',
    slip_pdf_path TEXT NOT NULL DEFAULT '',
    excel_sync_status TEXT NOT NULL DEFAULT 'NOT_READY',
    excel_sync_error TEXT NOT NULL DEFAULT '',
    excel_last_attempt TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_weighments_vehicle_status ON weighments(vehicle_no, status);
CREATE INDEX IF NOT EXISTS idx_weighments_status ON weighments(status);
CREATE INDEX IF NOT EXISTS idx_weighments_created ON weighments(created_at);
CREATE INDEX IF NOT EXISTS idx_weighments_excel_sync ON weighments(excel_sync_status);

CREATE TABLE IF NOT EXISTS scale_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at TEXT NOT NULL,
    weight_kg REAL NOT NULL,
    raw_line TEXT NOT NULL DEFAULT '',
    jump_detected INTEGER NOT NULL DEFAULT 0,
    jump_detail TEXT NOT NULL DEFAULT '',
    vehicle_no TEXT NOT NULL DEFAULT '',
    photo_path TEXT NOT NULL DEFAULT '',
    weighment_id INTEGER,
    status TEXT NOT NULL DEFAULT 'CAPTURED'
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    username TEXT NOT NULL,
    user_role TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    old_value_json TEXT NOT NULL,
    new_value_json TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL
);
"""


class Database:
    """Thread-safe SQLite database wrapper configured for power-loss durability."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=10000;")
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self.connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def initialize(self) -> None:
        with self.transaction() as conn:
            conn.executescript(SCHEMA_SQL)
            self._seed_defaults(conn)
        logger.info("SQLite database initialized at %s (WAL mode)", self.db_path)

    def _seed_defaults(self, conn: sqlite3.Connection) -> None:
        now = datetime.now(timezone.utc).isoformat()
        user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count == 0:
            load_env_file()
            admin_pw = os.environ.get("WEIGHBRIDGE_ADMIN_PASSWORD") or secrets.token_urlsafe(12)
            oper_pw = os.environ.get("WEIGHBRIDGE_OPERATOR_PASSWORD") or secrets.token_urlsafe(12)
            view_pw = os.environ.get("WEIGHBRIDGE_VIEWER_PASSWORD") or secrets.token_urlsafe(12)
            if not os.environ.get("WEIGHBRIDGE_ADMIN_PASSWORD"):
                logger.warning(
                    "WEIGHBRIDGE_ADMIN_PASSWORD not set in .env; generated random bootstrap passwords for seeded accounts."
                )
            default_users = [
                ("admin", "System Administrator", Role.ADMIN.value, hash_password(admin_pw)),
                ("operator", "Weighbridge Operator", Role.OPERATOR.value, hash_password(oper_pw)),
                ("viewer", "Audit Viewer", Role.VIEWER.value, hash_password(view_pw)),
            ]
            conn.executemany(
                """
                INSERT INTO users (username, full_name, role, password_hash, active, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                [(u, fn, r, ph, now) for u, fn, r, ph in default_users],
            )

        party_count = conn.execute("SELECT COUNT(*) FROM parties").fetchone()[0]
        if party_count == 0:
            parties = [
                ("Shree Balaji Minerals", "SUPPLIER", "9820112233", "Raipur Industrial Area"),
                ("Bharat Steel & Ispat Ltd.", "CUSTOMER", "9811445566", "Jamshedpur Sector 4"),
                ("Kaveri Agro Rice Mills", "BOTH", "9845098450", "Karnal Grain Market"),
                ("Deccan Infra Logistics", "CUSTOMER", "9880012345", "Pune Chakan MIDC"),
            ]
            conn.executemany(
                "INSERT INTO parties (name, party_type, phone, address, active) VALUES (?, ?, ?, ?, 1)",
                parties,
            )

        material_count = conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0]
        if material_count == 0:
            materials = [
                ("Iron Ore Fines", "MAT-IOF", "kg"),
                ("Paddy (Raw Rice)", "MAT-PAD", "kg"),
                ("TMT Steel Bars", "MAT-TMT", "kg"),
                ("Steam Coal", "MAT-COL", "kg"),
                ("Crushed Aggregate 20mm", "MAT-AGG", "kg"),
            ]
            conn.executemany(
                "INSERT INTO materials (name, code, default_unit, active) VALUES (?, ?, ?, 1)",
                materials,
            )

        vehicle_count = conn.execute("SELECT COUNT(*) FROM vehicles").fetchone()[0]
        if vehicle_count == 0:
            vehicles = [
                ("MH12AB1234", "Deccan Logistics", "12-Wheeler Truck", 10200.0, 0, 35000.0, "Shree Balaji Minerals", "Iron Ore Fines"),
                ("OD02CD5678", "Kalinga Transport", "14-Wheeler Dumper", 11850.0, 1, 42000.0, "Bharat Steel & Ispat Ltd.", "Steam Coal"),
                ("HR05EF9012", "Haryana Agro Fleet", "10-Wheeler Truck", 8900.0, 0, 28000.0, "Kaveri Agro Rice Mills", "Paddy (Raw Rice)"),
                ("KA01GH3456", "Southern Carriers", "Trailer 18-Wheeler", 14500.0, 0, 49000.0, "Deccan Infra Logistics", "TMT Steel Bars"),
            ]
            conn.executemany(
                """
                INSERT INTO vehicles (
                    vehicle_no, owner_name, vehicle_type, stored_tare_kg,
                    use_stored_tare, max_capacity_kg, default_party, default_material,
                    notes, active, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', 1, ?, ?)
                """,
                [(v, o, vt, st, ust, mc, dp, dm, now, now) for v, o, vt, st, ust, mc, dp, dm in vehicles],
            )

    def backup_to(self, target_db_path: Path) -> Path:
        """Perform an online consistent SQLite backup safe during live writes."""
        target_db_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target_db_path.with_suffix(".db.tmp")
        with self._lock:
            src = self.connect()
            dst = sqlite3.connect(str(tmp_path))
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
        tmp_path.replace(target_db_path)
        logger.info("SQLite online backup written to %s", target_db_path)
        return target_db_path

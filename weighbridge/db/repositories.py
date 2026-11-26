"""Data access repositories and hash-chained tamper-proof audit log."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import sqlite3
from typing import Any

from weighbridge.auth.security import Role, UserSession, hash_password, verify_password
from weighbridge.db.database import Database


GENESIS_HASH = "GENESIS"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_vehicle_no(vehicle_no: str) -> str:
    return "".join(ch for ch in vehicle_no.strip().upper() if ch.isalnum() or ch == "-")


def compute_audit_hash(
    prev_hash: str,
    timestamp: str,
    username: str,
    user_role: str,
    action: str,
    entity_type: str,
    entity_id: str,
    old_value_json: str,
    new_value_json: str,
    reason: str,
) -> str:
    payload = "|".join(
        [
            prev_hash,
            timestamp,
            username,
            user_role,
            action,
            entity_type,
            entity_id,
            old_value_json,
            new_value_json,
            reason,
        ]
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class AuditVerificationResult:
    valid: bool
    total_entries: int
    broken_at_id: int | None
    message: str


class AuditRepository:
    """Append-only hash-chained audit log repository."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def log(
        self,
        username: str,
        user_role: str,
        action: str,
        entity_type: str,
        entity_id: str,
        old_value: Any = None,
        new_value: Any = None,
        reason: str = "",
        conn: sqlite3.Connection | None = None,
    ) -> int:
        old_json = json.dumps(old_value, sort_keys=True, default=str)
        new_json = json.dumps(new_value, sort_keys=True, default=str)
        ts = utc_now_iso()

        def _insert(c: sqlite3.Connection) -> int:
            last = c.execute("SELECT entry_hash FROM audit_logs ORDER BY id DESC LIMIT 1").fetchone()
            prev_hash = last["entry_hash"] if last else GENESIS_HASH
            entry_hash = compute_audit_hash(
                prev_hash=prev_hash,
                timestamp=ts,
                username=username,
                user_role=user_role,
                action=action,
                entity_type=entity_type,
                entity_id=str(entity_id),
                old_value_json=old_json,
                new_value_json=new_json,
                reason=reason,
            )
            cur = c.execute(
                """
                INSERT INTO audit_logs (
                    timestamp, username, user_role, action, entity_type, entity_id,
                    old_value_json, new_value_json, reason, prev_hash, entry_hash
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ts,
                    username,
                    user_role,
                    action,
                    entity_type,
                    str(entity_id),
                    old_json,
                    new_json,
                    reason,
                    prev_hash,
                    entry_hash,
                ),
            )
            return int(cur.lastrowid)

        if conn is not None:
            return _insert(conn)
        with self.db.transaction() as c:
            return _insert(c)

    def list_entries(self, limit: int = 500, search: str = "") -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            if search.strip():
                like = f"%{search.strip()}%"
                rows = conn.execute(
                    """
                    SELECT * FROM audit_logs
                    WHERE username LIKE ? OR action LIKE ? OR entity_type LIKE ?
                       OR entity_id LIKE ? OR reason LIKE ?
                    ORDER BY id DESC LIMIT ?
                    """,
                    (like, like, like, like, like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def verify_chain(self) -> AuditVerificationResult:
        with self.db.transaction() as conn:
            rows = conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
            seq_row = conn.execute(
                "SELECT seq FROM sqlite_sequence WHERE name='audit_logs'"
            ).fetchone()
            recorded_seq = int(seq_row["seq"]) if seq_row else 0

        if not rows:
            if recorded_seq > 0:
                return AuditVerificationResult(
                    valid=False,
                    total_entries=0,
                    broken_at_id=1,
                    message=f"Audit log sequence shows {recorded_seq} entries, but table is empty (records deleted).",
                )
            return AuditVerificationResult(
                valid=True,
                total_entries=0,
                broken_at_id=None,
                message="Audit log is empty (0 entries).",
            )

        expected_prev = GENESIS_HASH
        expected_id = 1
        for row in rows:
            row_id = int(row["id"])
            if row_id != expected_id:
                return AuditVerificationResult(
                    valid=False,
                    total_entries=len(rows),
                    broken_at_id=row_id,
                    message=f"Missing audit record ID before #{row_id} (expected #{expected_id}) — record deletion detected.",
                )
            if row["prev_hash"] != expected_prev:
                return AuditVerificationResult(
                    valid=False,
                    total_entries=len(rows),
                    broken_at_id=row_id,
                    message=f"Hash chain link broken at audit entry #{row_id}.",
                )
            recomputed = compute_audit_hash(
                prev_hash=row["prev_hash"],
                timestamp=row["timestamp"],
                username=row["username"],
                user_role=row["user_role"],
                action=row["action"],
                entity_type=row["entity_type"],
                entity_id=row["entity_id"],
                old_value_json=row["old_value_json"],
                new_value_json=row["new_value_json"],
                reason=row["reason"],
            )
            if recomputed != row["entry_hash"]:
                return AuditVerificationResult(
                    valid=False,
                    total_entries=len(rows),
                    broken_at_id=row_id,
                    message=f"Tampered payload detected at audit entry #{row_id}.",
                )
            expected_prev = row["entry_hash"]
            expected_id += 1

        max_id = int(rows[-1]["id"])
        if recorded_seq > max_id:
            return AuditVerificationResult(
                valid=False,
                total_entries=len(rows),
                broken_at_id=max_id,
                message=f"Tail deletion detected: highest ID is #{max_id} but sqlite_sequence is {recorded_seq}.",
            )

        return AuditVerificationResult(
            valid=True,
            total_entries=len(rows),
            broken_at_id=None,
            message=f"VERIFIED: All {len(rows)} audit entries have an intact SHA-256 hash chain.",
        )


class UserRepository:
    def __init__(self, db: Database, audit: AuditRepository) -> None:
        self.db = db
        self.audit = audit

    def authenticate(self, username: str, password: str) -> UserSession | None:
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE LOWER(username) = LOWER(?) AND active = 1",
                (username.strip(),),
            ).fetchone()
        if not row:
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        return UserSession(
            user_id=int(row["id"]),
            username=row["username"],
            full_name=row["full_name"],
            role=Role(row["role"]),
        )

    def list_users(self) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT id, username, full_name, role, active, created_at FROM users ORDER BY id ASC"
            ).fetchall()
        return [dict(r) for r in rows]

    def create_user(
        self,
        username: str,
        full_name: str,
        role: str,
        password: str,
        actor: UserSession,
    ) -> int:
        uname = username.strip().lower()
        pw_hash = hash_password(password)
        now = utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO users (username, full_name, role, password_hash, active, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (uname, full_name.strip(), role, pw_hash, now),
            )
            uid = int(cur.lastrowid)
            self.audit.log(
                actor.username,
                actor.role.value,
                "CREATE_USER",
                "user",
                str(uid),
                old_value=None,
                new_value={"username": uname, "full_name": full_name, "role": role},
                reason="Admin created user account",
                conn=conn,
            )
            return uid

    def reset_password(self, user_id: int, new_password: str, actor: UserSession) -> None:
        pw_hash = hash_password(new_password)
        with self.db.transaction() as conn:
            row = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                raise ValueError(f"User ID {user_id} not found")
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (pw_hash, user_id))
            self.audit.log(
                actor.username,
                actor.role.value,
                "RESET_PASSWORD",
                "user",
                str(user_id),
                old_value={"username": row["username"]},
                new_value={"password_changed": True},
                reason="Admin password reset",
                conn=conn,
            )

    def set_active(self, user_id: int, active: bool, actor: UserSession) -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT username, active FROM users WHERE id = ?", (user_id,)).fetchone()
            if not row:
                raise ValueError(f"User ID {user_id} not found")
            conn.execute("UPDATE users SET active = ? WHERE id = ?", (1 if active else 0, user_id))
            self.audit.log(
                actor.username,
                actor.role.value,
                "UPDATE_USER_STATUS",
                "user",
                str(user_id),
                old_value={"active": bool(row["active"])},
                new_value={"active": active},
                reason="Admin toggled user active state",
                conn=conn,
            )


class MasterDataRepository:
    """CRUD for vehicles, parties/suppliers, and materials."""

    def __init__(self, db: Database, audit: AuditRepository) -> None:
        self.db = db
        self.audit = audit

    # --- Vehicles ---
    def list_vehicles(self, active_only: bool = True) -> list[dict[str, Any]]:
        query = "SELECT * FROM vehicles" + (" WHERE active = 1" if active_only else "") + " ORDER BY vehicle_no ASC"
        with self.db.transaction() as conn:
            return [dict(r) for r in conn.execute(query).fetchall()]

    def get_vehicle(self, vehicle_no: str) -> dict[str, Any] | None:
        norm = normalize_vehicle_no(vehicle_no)
        if not norm:
            return None
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM vehicles WHERE vehicle_no = ?", (norm,)).fetchone()
        return dict(row) if row else None

    def upsert_vehicle(self, data: dict[str, Any], actor: UserSession | None = None) -> int:
        vno = normalize_vehicle_no(data["vehicle_no"])
        if not vno:
            raise ValueError("Vehicle number cannot be empty.")
        now = utc_now_iso()
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT * FROM vehicles WHERE vehicle_no = ?", (vno,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE vehicles SET
                        owner_name = ?, vehicle_type = ?, stored_tare_kg = ?,
                        use_stored_tare = ?, max_capacity_kg = ?, default_party = ?,
                        default_material = ?, notes = ?, active = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        data.get("owner_name", ""),
                        data.get("vehicle_type", "Truck"),
                        float(data.get("stored_tare_kg", 0.0)),
                        1 if data.get("use_stored_tare") else 0,
                        float(data.get("max_capacity_kg", 45000.0)),
                        data.get("default_party", ""),
                        data.get("default_material", ""),
                        data.get("notes", ""),
                        1 if data.get("active", True) else 0,
                        now,
                        existing["id"],
                    ),
                )
                vid = int(existing["id"])
                if actor:
                    self.audit.log(
                        actor.username,
                        actor.role.value,
                        "UPDATE_VEHICLE",
                        "vehicle",
                        vno,
                        old_value=dict(existing),
                        new_value=data,
                        conn=conn,
                    )
                return vid
            cur = conn.execute(
                """
                INSERT INTO vehicles (
                    vehicle_no, owner_name, vehicle_type, stored_tare_kg,
                    use_stored_tare, max_capacity_kg, default_party,
                    default_material, notes, active, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vno,
                    data.get("owner_name", ""),
                    data.get("vehicle_type", "Truck"),
                    float(data.get("stored_tare_kg", 0.0)),
                    1 if data.get("use_stored_tare") else 0,
                    float(data.get("max_capacity_kg", 45000.0)),
                    data.get("default_party", ""),
                    data.get("default_material", ""),
                    data.get("notes", ""),
                    1 if data.get("active", True) else 0,
                    now,
                    now,
                ),
            )
            vid = int(cur.lastrowid)
            if actor:
                self.audit.log(
                    actor.username,
                    actor.role.value,
                    "CREATE_VEHICLE",
                    "vehicle",
                    vno,
                    old_value=None,
                    new_value=data,
                    conn=conn,
                )
            return vid

    def delete_vehicle(self, vehicle_id: int, actor: UserSession) -> None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM vehicles WHERE id = ?", (vehicle_id,)).fetchone()
            if not row:
                return
            conn.execute("UPDATE vehicles SET active = 0, updated_at = ? WHERE id = ?", (utc_now_iso(), vehicle_id))
            self.audit.log(
                actor.username,
                actor.role.value,
                "DEACTIVATE_VEHICLE",
                "vehicle",
                row["vehicle_no"],
                old_value=dict(row),
                new_value={"active": False},
                conn=conn,
            )

    # --- Parties ---
    def list_parties(self, active_only: bool = True) -> list[dict[str, Any]]:
        query = "SELECT * FROM parties" + (" WHERE active = 1" if active_only else "") + " ORDER BY name ASC"
        with self.db.transaction() as conn:
            return [dict(r) for r in conn.execute(query).fetchall()]

    def upsert_party(self, name: str, party_type: str = "BOTH", phone: str = "", address: str = "") -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Party name cannot be empty.")
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT id FROM parties WHERE name = ?", (clean,)).fetchone()
            if existing:
                conn.execute(
                    "UPDATE parties SET party_type = ?, phone = ?, address = ?, active = 1 WHERE id = ?",
                    (party_type, phone, address, existing["id"]),
                )
                return int(existing["id"])
            cur = conn.execute(
                "INSERT INTO parties (name, party_type, phone, address, active) VALUES (?, ?, ?, ?, 1)",
                (clean, party_type, phone, address),
            )
            return int(cur.lastrowid)

    # --- Materials ---
    def list_materials(self, active_only: bool = True) -> list[dict[str, Any]]:
        query = "SELECT * FROM materials" + (" WHERE active = 1" if active_only else "") + " ORDER BY name ASC"
        with self.db.transaction() as conn:
            return [dict(r) for r in conn.execute(query).fetchall()]

    def upsert_material(self, name: str, code: str = "", default_unit: str = "kg") -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Material name cannot be empty.")
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT id FROM materials WHERE name = ?", (clean,)).fetchone()
            if existing:
                conn.execute(
                    "UPDATE materials SET code = ?, default_unit = ?, active = 1 WHERE id = ?",
                    (code, default_unit, existing["id"]),
                )
                return int(existing["id"])
            cur = conn.execute(
                "INSERT INTO materials (name, code, default_unit, active) VALUES (?, ?, ?, 1)",
                (clean, code, default_unit),
            )
            return int(cur.lastrowid)


class WeighmentRepository:
    """Persistent store for scale events, pending trips, completed weighments, and Excel sync state."""

    def __init__(self, db: Database, audit: AuditRepository) -> None:
        self.db = db
        self.audit = audit

    def next_ticket_number(self, conn: sqlite3.Connection, dt: datetime | None = None) -> str:
        local_dt = (dt or datetime.now()).astimezone()
        date_key = local_dt.strftime("%Y%m%d")
        row = conn.execute(
            "SELECT last_seq FROM ticket_sequences WHERE seq_date = ?",
            (date_key,),
        ).fetchone()
        if row:
            next_seq = int(row["last_seq"]) + 1
            conn.execute(
                "UPDATE ticket_sequences SET last_seq = ? WHERE seq_date = ?",
                (next_seq, date_key),
            )
        else:
            next_seq = 1
            conn.execute(
                "INSERT INTO ticket_sequences (seq_date, last_seq) VALUES (?, ?)",
                (date_key, next_seq),
            )
        return f"WB-{date_key}-{next_seq:04d}"

    def record_scale_event(
        self,
        weight_kg: float,
        raw_line: str = "",
        jump_detected: bool = False,
        jump_detail: str = "",
        vehicle_no: str = "",
        photo_path: str = "",
    ) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO scale_events (
                    captured_at, weight_kg, raw_line, jump_detected, jump_detail,
                    vehicle_no, photo_path, status
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'CAPTURED')
                """,
                (
                    utc_now_iso(),
                    float(weight_kg),
                    raw_line,
                    1 if jump_detected else 0,
                    jump_detail,
                    normalize_vehicle_no(vehicle_no),
                    photo_path,
                ),
            )
            return int(cur.lastrowid)

    def link_scale_event(self, event_id: int, weighment_id: int, vehicle_no: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE scale_events SET weighment_id = ?, vehicle_no = ?, status = 'LINKED' WHERE id = ?",
                (weighment_id, normalize_vehicle_no(vehicle_no), event_id),
            )

    def get_open_weighment(self, vehicle_no: str) -> dict[str, Any] | None:
        vno = normalize_vehicle_no(vehicle_no)
        if not vno:
            return None
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT * FROM weighments
                WHERE vehicle_no = ? AND status = 'OPEN'
                ORDER BY id DESC LIMIT 1
                """,
                (vno,),
            ).fetchone()
        return dict(row) if row else None

    def get_by_id(self, weighment_id: int) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM weighments WHERE id = ?", (weighment_id,)).fetchone()
        return dict(row) if row else None

    def get_by_ticket(self, ticket_no: str) -> dict[str, Any] | None:
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM weighments WHERE ticket_no = ?", (ticket_no,)).fetchone()
        return dict(row) if row else None

    def list_open_weighments(self) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                "SELECT * FROM weighments WHERE status = 'OPEN' ORDER BY weight_1_time DESC"
            ).fetchall()
        return [dict(r) for r in rows]

    def list_flagged_weighments(self, review_status: str | None = None) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            if review_status:
                rows = conn.execute(
                    """
                    SELECT * FROM weighments
                    WHERE is_flagged = 1 AND flag_review_status = ?
                    ORDER BY created_at DESC
                    """,
                    (review_status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM weighments WHERE is_flagged = 1 ORDER BY created_at DESC"
                ).fetchall()
        return [dict(r) for r in rows]

    def query_weighments(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        vehicle_no: str | None = None,
        party_name: str | None = None,
        material_name: str | None = None,
        status: str | None = "COMPLETED",
        flagged_only: bool = False,
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []

        if status and status != "ALL":
            clauses.append("status = ?")
            params.append(status)
        if flagged_only:
            clauses.append("is_flagged = 1")
        if start_date:
            clauses.append("substr(created_at, 1, 10) >= ?")
            params.append(start_date)
        if end_date:
            clauses.append("substr(created_at, 1, 10) <= ?")
            params.append(end_date)
        if vehicle_no:
            clauses.append("vehicle_no LIKE ?")
            params.append(f"%{normalize_vehicle_no(vehicle_no)}%")
        if party_name:
            clauses.append("party_name LIKE ?")
            params.append(f"%{party_name.strip()}%")
        if material_name:
            clauses.append("material_name LIKE ?")
            params.append(f"%{material_name.strip()}%")

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"SELECT * FROM weighments {where_sql} ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self.db.transaction() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def list_pending_excel_sync(self) -> list[dict[str, Any]]:
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT * FROM weighments
                WHERE status = 'COMPLETED' AND excel_sync_status = 'PENDING'
                ORDER BY id ASC
                """
            ).fetchall()
        return [dict(r) for r in rows]

    def mark_excel_synced(self, weighment_id: int) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE weighments
                SET excel_sync_status = 'SYNCED', excel_sync_error = '',
                    excel_last_attempt = ?, updated_at = ?
                WHERE id = ?
                """,
                (utc_now_iso(), utc_now_iso(), weighment_id),
            )

    def mark_excel_sync_error(self, weighment_id: int, error_msg: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE weighments
                SET excel_sync_status = 'PENDING', excel_sync_error = ?,
                    excel_last_attempt = ?, updated_at = ?
                WHERE id = ?
                """,
                (error_msg, utc_now_iso(), utc_now_iso(), weighment_id),
            )

    def update_slip_path(self, weighment_id: int, pdf_path: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE weighments SET slip_pdf_path = ?, updated_at = ? WHERE id = ?",
                (pdf_path, utc_now_iso(), weighment_id),
            )

    def update_printed_weight(self, weighment_id: int, printed_weight_kg: float) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE weighments SET printed_weight_kg = ?, updated_at = ? WHERE id = ?",
                (printed_weight_kg, utc_now_iso(), weighment_id),
            )

    def get_historical_tares(self, vehicle_no: str, limit: int = 10) -> list[float]:
        vno = normalize_vehicle_no(vehicle_no)
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT tare_weight_kg FROM weighments
                WHERE vehicle_no = ? AND status = 'COMPLETED'
                  AND tare_weight_kg > 0 AND is_flagged = 0
                ORDER BY id DESC LIMIT ?
                """,
                (vno, limit),
            ).fetchall()
        return [float(r["tare_weight_kg"]) for r in rows]

    def get_last_completed_for_vehicle(self, vehicle_no: str) -> dict[str, Any] | None:
        vno = normalize_vehicle_no(vehicle_no)
        with self.db.transaction() as conn:
            row = conn.execute(
                """
                SELECT * FROM weighments
                WHERE vehicle_no = ? AND status = 'COMPLETED'
                ORDER BY id DESC LIMIT 1
                """,
                (vno,),
            ).fetchone()
        return dict(row) if row else None

    def find_duplicate_weights_other_vehicles(
        self,
        vehicle_no: str,
        gross_kg: float,
        tare_kg: float,
        net_kg: float,
        since_iso: str,
        exclude_weighment_id: int | None = None,
    ) -> list[dict[str, Any]]:
        vno = normalize_vehicle_no(vehicle_no)
        with self.db.transaction() as conn:
            rows = conn.execute(
                """
                SELECT id, ticket_no, vehicle_no, gross_weight_kg, tare_weight_kg, net_weight_kg, created_at
                FROM weighments
                WHERE status = 'COMPLETED'
                  AND vehicle_no != ?
                  AND created_at >= ?
                  AND id != ?
                  AND (
                    (gross_weight_kg = ? AND ? > 0)
                    OR (tare_weight_kg = ? AND ? > 0)
                    OR (net_weight_kg = ? AND ? > 0)
                  )
                ORDER BY id DESC LIMIT 5
                """,
                (
                    vno,
                    since_iso,
                    exclude_weighment_id or -1,
                    gross_kg,
                    gross_kg,
                    tare_kg,
                    tare_kg,
                    net_kg,
                    net_kg,
                ),
            ).fetchall()
        return [dict(r) for r in rows]

    def review_flagged_record(
        self,
        weighment_id: int,
        decision: str,  # "APPROVED" or "REJECTED"
        note: str,
        actor: UserSession,
    ) -> dict[str, Any]:
        if decision not in ("APPROVED", "REJECTED"):
            raise ValueError("Decision must be APPROVED or REJECTED.")
        if not note.strip():
            raise ValueError("Review note is required.")

        now = utc_now_iso()
        with self.db.transaction() as conn:
            existing = conn.execute("SELECT * FROM weighments WHERE id = ?", (weighment_id,)).fetchone()
            if not existing:
                raise ValueError(f"Weighment #{weighment_id} not found.")
            old_snapshot = {
                "flag_review_status": existing["flag_review_status"],
                "flag_reviewed_by": existing["flag_reviewed_by"],
                "flag_review_note": existing["flag_review_note"],
            }
            conn.execute(
                """
                UPDATE weighments
                SET flag_review_status = ?, flag_reviewed_by = ?,
                    flag_reviewed_at = ?, flag_review_note = ?, updated_at = ?
                WHERE id = ?
                """,
                (decision, actor.username, now, note.strip(), now, weighment_id),
            )
            self.audit.log(
                actor.username,
                actor.role.value,
                f"FLAG_{decision}",
                "weighment",
                existing["ticket_no"],
                old_value=old_snapshot,
                new_value={
                    "flag_review_status": decision,
                    "flag_reviewed_by": actor.username,
                    "flag_review_note": note.strip(),
                },
                reason=note.strip(),
                conn=conn,
            )
            updated = conn.execute("SELECT * FROM weighments WHERE id = ?", (weighment_id,)).fetchone()
        return dict(updated)

"""Two-weighment workflow engine: Gross/Tare/Net, Inbound/Outbound, Stored Tare, and Edits."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
from typing import Any

from weighbridge.auth.security import Permission, UserSession
from weighbridge.config import AppConfig
from weighbridge.db.repositories import (
    AuditRepository,
    MasterDataRepository,
    WeighmentRepository,
    normalize_vehicle_no,
    utc_now_iso,
)
from weighbridge.fraud.detector import FraudCheckResult, FraudDetector

logger = logging.getLogger("weighbridge.workflow")


@dataclass(frozen=True)
class WeighmentOutcome:
    """Result of processing a weighment capture."""

    stage: str  # "FIRST_WEIGHMENT_OPEN" or "COMPLETED"
    weighment: dict[str, Any]
    fraud_result: FraudCheckResult | None = None


def compute_gross_tare_net(
    weight_1_kg: float,
    weight_2_kg: float,
    direction: str = "AUTO",
    used_stored_tare: bool = False,
) -> tuple[float, float, float, str]:
    """Compute (gross_kg, tare_kg, net_kg, resolved_direction) from two weights or stored tare."""
    w1 = round(float(weight_1_kg), 2)
    w2 = round(float(weight_2_kg), 2)
    dir_norm = direction.strip().upper() or "AUTO"

    if used_stored_tare:
        # Single weighment against stored empty weight (tare)
        gross = w1
        tare = w2
        net = round(gross - tare, 2)
        resolved = "INBOUND" if dir_norm == "INBOUND" else "OUTBOUND"
        if dir_norm == "AUTO":
            resolved = "OUTBOUND"
        return gross, tare, net, resolved

    if dir_norm == "INBOUND":
        # Inbound: enters loaded (W1 = Gross), exits empty (W2 = Tare)
        gross = w1
        tare = w2
        net = round(gross - tare, 2)
        return gross, tare, net, "INBOUND"

    if dir_norm == "OUTBOUND":
        # Outbound: enters empty (W1 = Tare), exits loaded (W2 = Gross)
        tare = w1
        gross = w2
        net = round(gross - tare, 2)
        return gross, tare, net, "OUTBOUND"

    # AUTO: higher weight is Gross, lower is Tare
    gross = max(w1, w2)
    tare = min(w1, w2)
    net = round(gross - tare, 2)
    resolved = "INBOUND" if w1 >= w2 else "OUTBOUND"
    return gross, tare, net, resolved


class WeighmentEngine:
    """Orchestrates 1st/2nd weighments, stored tare, fraud evaluation, and audited edits."""

    def __init__(
        self,
        config: AppConfig,
        weighment_repo: WeighmentRepository,
        master_repo: MasterDataRepository,
        audit_repo: AuditRepository,
        fraud_detector: FraudDetector,
    ) -> None:
        self.config = config
        self.repo = weighment_repo
        self.master_repo = master_repo
        self.audit = audit_repo
        self.fraud = fraud_detector

    def process_capture(
        self,
        vehicle_no: str,
        weight_kg: float,
        actor: UserSession,
        party_name: str = "",
        material_name: str = "",
        direction: str | None = None,
        use_stored_tare_override: bool | None = None,
        source: str = "AUTO",
        manual_reason: str = "",
        photo_path: str = "",
        raw_line: str = "",
        stable_locked_kg: float | None = None,
        jump_detected: bool = False,
        jump_detail: str = "",
        extra_drift_kg: float = 0.0,
        captured_at_iso: str | None = None,
    ) -> WeighmentOutcome:
        """Process a captured stable (or manual) scale weight for a vehicle."""
        vno = normalize_vehicle_no(vehicle_no)
        if not vno:
            raise ValueError("Vehicle number is required to record a weighment.")

        source_norm = source.strip().upper()
        if source_norm == "MANUAL":
            if not actor.has_permission(Permission.MANUAL_WEIGHMENT):
                raise PermissionError(f"Role {actor.role.value} is not allowed to enter manual weighments.")
            if not manual_reason.strip():
                raise ValueError("A reason is required whenever entering a weight manually.")

        now_iso = captured_at_iso or utc_now_iso()
        vehicle = self.master_repo.get_vehicle(vno)
        effective_party = party_name.strip() or (vehicle["default_party"] if vehicle else "")
        effective_material = material_name.strip() or (vehicle["default_material"] if vehicle else "")
        requested_dir = (direction or self.config.default_trip_direction or "AUTO").strip().upper()
        locked_val = float(weight_kg) if stable_locked_kg is None else float(stable_locked_kg)

        open_trip = self.repo.get_open_weighment(vno)
        if open_trip is None:
            # Check whether stored tare single-weighment applies
            stored_tare = float(vehicle["stored_tare_kg"]) if vehicle else 0.0
            use_stored = (
                bool(use_stored_tare_override)
                if use_stored_tare_override is not None
                else bool(vehicle and vehicle.get("use_stored_tare") and stored_tare > 0.0)
            )
            if use_stored and stored_tare > 0.0:
                return self._complete_with_stored_tare(
                    vno=vno,
                    weight_kg=float(weight_kg),
                    stored_tare_kg=stored_tare,
                    vehicle=vehicle,
                    actor=actor,
                    party_name=effective_party,
                    material_name=effective_material,
                    direction=requested_dir,
                    source=source_norm,
                    manual_reason=manual_reason.strip(),
                    photo_path=photo_path,
                    raw_line=raw_line,
                    stable_locked_kg=locked_val,
                    jump_detected=jump_detected,
                    jump_detail=jump_detail,
                    extra_drift_kg=extra_drift_kg,
                    now_iso=now_iso,
                )
            return self._open_first_weighment(
                vno=vno,
                weight_kg=float(weight_kg),
                actor=actor,
                party_name=effective_party,
                material_name=effective_material,
                direction=requested_dir,
                source=source_norm,
                manual_reason=manual_reason.strip(),
                photo_path=photo_path,
                raw_line=raw_line,
                stable_locked_kg=locked_val,
                jump_detected=jump_detected,
                jump_detail=jump_detail,
                now_iso=now_iso,
            )

        return self._complete_second_weighment(
            open_trip=open_trip,
            weight_2_kg=float(weight_kg),
            vehicle=vehicle,
            actor=actor,
            party_name=effective_party,
            material_name=effective_material,
            direction_override=direction,
            source=source_norm,
            manual_reason=manual_reason.strip(),
            photo_path=photo_path,
            raw_line=raw_line,
            stable_locked_kg=locked_val,
            jump_detected=jump_detected,
            jump_detail=jump_detail,
            extra_drift_kg=extra_drift_kg,
            now_iso=now_iso,
        )

    def _open_first_weighment(
        self,
        vno: str,
        weight_kg: float,
        actor: UserSession,
        party_name: str,
        material_name: str,
        direction: str,
        source: str,
        manual_reason: str,
        photo_path: str,
        raw_line: str,
        stable_locked_kg: float,
        jump_detected: bool,
        jump_detail: str,
        now_iso: str,
    ) -> WeighmentOutcome:
        with self.repo.db.transaction() as conn:
            ticket_no = self.repo.next_ticket_number(conn)
            cur = conn.execute(
                """
                INSERT INTO weighments (
                    ticket_no, vehicle_no, party_name, material_name, direction,
                    resolved_direction, status, weight_1_kg, weight_1_time, weight_1_source,
                    weight_1_photo, weight_1_raw, weight_1_stable_locked_kg,
                    weight_1_jump_detected, weight_1_jump_detail,
                    unit, manual_reason, operator_username, excel_sync_status,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'NOT_READY', ?, ?)
                """,
                (
                    ticket_no,
                    vno,
                    party_name,
                    material_name,
                    direction,
                    direction if direction in ("INBOUND", "OUTBOUND") else "INBOUND",
                    round(weight_kg, 2),
                    now_iso,
                    source,
                    photo_path,
                    raw_line,
                    round(stable_locked_kg, 2),
                    1 if jump_detected else 0,
                    jump_detail,
                    self.config.default_unit,
                    manual_reason,
                    actor.username,
                    now_iso,
                    now_iso,
                ),
            )
            wid = int(cur.lastrowid)
            self.audit.log(
                actor.username,
                actor.role.value,
                "WEIGHMENT_1_OPEN",
                "weighment",
                ticket_no,
                old_value=None,
                new_value={
                    "vehicle_no": vno,
                    "weight_1_kg": round(weight_kg, 2),
                    "source": source,
                    "direction": direction,
                },
                reason=manual_reason or "First weighment recorded",
                conn=conn,
            )
            row = conn.execute("SELECT * FROM weighments WHERE id = ?", (wid,)).fetchone()
        return WeighmentOutcome(stage="FIRST_WEIGHMENT_OPEN", weighment=dict(row))

    def _complete_second_weighment(
        self,
        open_trip: dict[str, Any],
        weight_2_kg: float,
        vehicle: dict[str, Any] | None,
        actor: UserSession,
        party_name: str,
        material_name: str,
        direction_override: str | None,
        source: str,
        manual_reason: str,
        photo_path: str,
        raw_line: str,
        stable_locked_kg: float,
        jump_detected: bool,
        jump_detail: str,
        extra_drift_kg: float,
        now_iso: str,
    ) -> WeighmentOutcome:
        effective_dir = (direction_override or open_trip["direction"] or "AUTO").strip().upper()
        gross, tare, net, resolved_dir = compute_gross_tare_net(
            weight_1_kg=float(open_trip["weight_1_kg"]),
            weight_2_kg=weight_2_kg,
            direction=effective_dir,
            used_stored_tare=False,
        )

        final_party = party_name or open_trip["party_name"]
        final_material = material_name or open_trip["material_name"]
        combined_reason = " | ".join(r for r in (open_trip.get("manual_reason", ""), manual_reason) if r)

        candidate = dict(open_trip)
        candidate.update(
            {
                "party_name": final_party,
                "material_name": final_material,
                "direction": effective_dir,
                "resolved_direction": resolved_dir,
                "weight_2_kg": round(weight_2_kg, 2),
                "weight_2_time": now_iso,
                "weight_2_source": source,
                "weight_2_photo": photo_path,
                "weight_2_raw": raw_line,
                "weight_2_stable_locked_kg": round(stable_locked_kg, 2),
                "weight_2_jump_detected": 1 if jump_detected else 0,
                "weight_2_jump_detail": jump_detail,
                "gross_weight_kg": gross,
                "tare_weight_kg": tare,
                "net_weight_kg": net,
                "manual_reason": combined_reason,
            }
        )

        fraud_result = self.fraud.evaluate(
            candidate,
            vehicle_record=vehicle,
            extra_drift_kg=extra_drift_kg,
        )
        flag_review = "PENDING" if fraud_result.is_flagged else "NONE"
        reasons_json = json.dumps(fraud_result.reasons)

        with self.repo.db.transaction() as conn:
            conn.execute(
                """
                UPDATE weighments SET
                    party_name = ?, material_name = ?, direction = ?, resolved_direction = ?,
                    status = 'COMPLETED',
                    weight_2_kg = ?, weight_2_time = ?, weight_2_source = ?,
                    weight_2_photo = ?, weight_2_raw = ?, weight_2_stable_locked_kg = ?,
                    weight_2_jump_detected = ?, weight_2_jump_detail = ?,
                    gross_weight_kg = ?, tare_weight_kg = ?, net_weight_kg = ?,
                    is_flagged = ?, flag_reasons_json = ?, flag_review_status = ?,
                    manual_reason = ?, excel_sync_status = 'PENDING', updated_at = ?
                WHERE id = ?
                """,
                (
                    final_party,
                    final_material,
                    effective_dir,
                    resolved_dir,
                    round(weight_2_kg, 2),
                    now_iso,
                    source,
                    photo_path,
                    raw_line,
                    round(stable_locked_kg, 2),
                    1 if jump_detected else 0,
                    jump_detail,
                    gross,
                    tare,
                    net,
                    1 if fraud_result.is_flagged else 0,
                    reasons_json,
                    flag_review,
                    combined_reason,
                    now_iso,
                    open_trip["id"],
                ),
            )
            self.audit.log(
                actor.username,
                actor.role.value,
                "WEIGHMENT_COMPLETED",
                "weighment",
                open_trip["ticket_no"],
                old_value={"status": "OPEN", "weight_1_kg": open_trip["weight_1_kg"]},
                new_value={
                    "status": "COMPLETED",
                    "weight_2_kg": round(weight_2_kg, 2),
                    "gross_weight_kg": gross,
                    "tare_weight_kg": tare,
                    "net_weight_kg": net,
                    "is_flagged": fraud_result.is_flagged,
                    "flag_reasons": fraud_result.reasons,
                },
                reason=combined_reason or "Second weighment completed",
                conn=conn,
            )
            updated = conn.execute("SELECT * FROM weighments WHERE id = ?", (open_trip["id"],)).fetchone()

        return WeighmentOutcome(stage="COMPLETED", weighment=dict(updated), fraud_result=fraud_result)

    def _complete_with_stored_tare(
        self,
        vno: str,
        weight_kg: float,
        stored_tare_kg: float,
        vehicle: dict[str, Any] | None,
        actor: UserSession,
        party_name: str,
        material_name: str,
        direction: str,
        source: str,
        manual_reason: str,
        photo_path: str,
        raw_line: str,
        stable_locked_kg: float,
        jump_detected: bool,
        jump_detail: str,
        extra_drift_kg: float,
        now_iso: str,
    ) -> WeighmentOutcome:
        gross, tare, net, resolved_dir = compute_gross_tare_net(
            weight_1_kg=weight_kg,
            weight_2_kg=stored_tare_kg,
            direction=direction,
            used_stored_tare=True,
        )

        with self.repo.db.transaction() as conn:
            ticket_no = self.repo.next_ticket_number(conn)
            candidate = {
                "id": None,
                "ticket_no": ticket_no,
                "vehicle_no": vno,
                "party_name": party_name,
                "material_name": material_name,
                "direction": direction,
                "resolved_direction": resolved_dir,
                "weight_1_kg": round(weight_kg, 2),
                "weight_1_time": now_iso,
                "weight_1_source": source,
                "weight_1_stable_locked_kg": round(stable_locked_kg, 2),
                "weight_1_jump_detected": 1 if jump_detected else 0,
                "weight_1_jump_detail": jump_detail,
                "weight_2_kg": round(stored_tare_kg, 2),
                "weight_2_time": now_iso,
                "weight_2_source": "STORED_TARE",
                "used_stored_tare": 1,
                "gross_weight_kg": gross,
                "tare_weight_kg": tare,
                "net_weight_kg": net,
            }
            fraud_result = self.fraud.evaluate(
                candidate,
                vehicle_record=vehicle,
                extra_drift_kg=extra_drift_kg,
            )
            flag_review = "PENDING" if fraud_result.is_flagged else "NONE"
            reasons_json = json.dumps(fraud_result.reasons)

            cur = conn.execute(
                """
                INSERT INTO weighments (
                    ticket_no, vehicle_no, party_name, material_name, direction,
                    resolved_direction, status, weight_1_kg, weight_1_time, weight_1_source,
                    weight_1_photo, weight_1_raw, weight_1_stable_locked_kg,
                    weight_1_jump_detected, weight_1_jump_detail,
                    weight_2_kg, weight_2_time, weight_2_source, used_stored_tare,
                    gross_weight_kg, tare_weight_kg, net_weight_kg, unit,
                    is_flagged, flag_reasons_json, flag_review_status,
                    manual_reason, operator_username, excel_sync_status,
                    created_at, updated_at
                )
                VALUES (
                    ?, ?, ?, ?, ?, ?, 'COMPLETED', ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, 'STORED_TARE', 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?, ?
                )
                """,
                (
                    ticket_no,
                    vno,
                    party_name,
                    material_name,
                    direction,
                    resolved_dir,
                    round(weight_kg, 2),
                    now_iso,
                    source,
                    photo_path,
                    raw_line,
                    round(stable_locked_kg, 2),
                    1 if jump_detected else 0,
                    jump_detail,
                    round(stored_tare_kg, 2),
                    now_iso,
                    gross,
                    tare,
                    net,
                    self.config.default_unit,
                    1 if fraud_result.is_flagged else 0,
                    reasons_json,
                    flag_review,
                    manual_reason,
                    actor.username,
                    now_iso,
                    now_iso,
                ),
            )
            wid = int(cur.lastrowid)
            self.audit.log(
                actor.username,
                actor.role.value,
                "WEIGHMENT_STORED_TARE_COMPLETED",
                "weighment",
                ticket_no,
                old_value=None,
                new_value={
                    "vehicle_no": vno,
                    "gross_weight_kg": gross,
                    "tare_weight_kg": tare,
                    "net_weight_kg": net,
                    "used_stored_tare": True,
                    "is_flagged": fraud_result.is_flagged,
                    "flag_reasons": fraud_result.reasons,
                },
                reason=manual_reason or "Single weighment completed using stored tare",
                conn=conn,
            )
            row = conn.execute("SELECT * FROM weighments WHERE id = ?", (wid,)).fetchone()

        return WeighmentOutcome(stage="COMPLETED", weighment=dict(row), fraud_result=fraud_result)

    def admin_edit_weighment(
        self,
        weighment_id: int,
        updates: dict[str, Any],
        reason: str,
        actor: UserSession,
    ) -> WeighmentOutcome:
        """Admin-only edit of a finalized weighment; requires reason and triggers Rule #8 + audit log."""
        if not actor.has_permission(Permission.EDIT_FINALIZED_RECORD):
            raise PermissionError(f"Role {actor.role.value} cannot edit finalized weighments.")
        if not reason.strip():
            raise ValueError("A mandatory reason is required to edit a weighment record.")

        existing = self.repo.get_by_id(weighment_id)
        if not existing:
            raise ValueError(f"Weighment #{weighment_id} not found.")

        old_snapshot = {
            "vehicle_no": existing["vehicle_no"],
            "party_name": existing["party_name"],
            "material_name": existing["material_name"],
            "direction": existing["direction"],
            "gross_weight_kg": existing["gross_weight_kg"],
            "tare_weight_kg": existing["tare_weight_kg"],
            "net_weight_kg": existing["net_weight_kg"],
        }

        vno = normalize_vehicle_no(str(updates.get("vehicle_no", existing["vehicle_no"])))
        party = str(updates.get("party_name", existing["party_name"])).strip()
        material = str(updates.get("material_name", existing["material_name"])).strip()
        direction = str(updates.get("direction", existing["direction"])).strip().upper()
        gross = float(updates.get("gross_weight_kg", existing["gross_weight_kg"] or 0.0))
        tare = float(updates.get("tare_weight_kg", existing["tare_weight_kg"] or 0.0))
        net = round(gross - tare, 2)
        resolved_dir = direction if direction in ("INBOUND", "OUTBOUND") else existing["resolved_direction"]

        candidate = dict(existing)
        candidate.update(
            {
                "vehicle_no": vno,
                "party_name": party,
                "material_name": material,
                "direction": direction,
                "resolved_direction": resolved_dir,
                "gross_weight_kg": gross,
                "tare_weight_kg": tare,
                "net_weight_kg": net,
            }
        )
        vehicle = self.master_repo.get_vehicle(vno)
        fraud_result = self.fraud.evaluate(
            candidate,
            vehicle_record=vehicle,
            is_manual_edit=True,
            manual_edit_reason=reason.strip(),
        )
        now_iso = utc_now_iso()
        combined_reason = " | ".join(r for r in (existing.get("manual_reason", ""), f"Edit: {reason.strip()}") if r)

        with self.repo.db.transaction() as conn:
            conn.execute(
                """
                UPDATE weighments SET
                    vehicle_no = ?, party_name = ?, material_name = ?,
                    direction = ?, resolved_direction = ?,
                    gross_weight_kg = ?, tare_weight_kg = ?, net_weight_kg = ?,
                    is_flagged = 1, flag_reasons_json = ?, flag_review_status = 'PENDING',
                    manual_reason = ?, excel_sync_status = 'PENDING', updated_at = ?
                WHERE id = ?
                """,
                (
                    vno,
                    party,
                    material,
                    direction,
                    resolved_dir,
                    gross,
                    tare,
                    net,
                    json.dumps(fraud_result.reasons),
                    combined_reason,
                    now_iso,
                    weighment_id,
                ),
            )
            self.audit.log(
                actor.username,
                actor.role.value,
                "ADMIN_EDIT_WEIGHMENT",
                "weighment",
                existing["ticket_no"],
                old_value=old_snapshot,
                new_value={
                    "vehicle_no": vno,
                    "party_name": party,
                    "material_name": material,
                    "gross_weight_kg": gross,
                    "tare_weight_kg": tare,
                    "net_weight_kg": net,
                    "flag_reasons": fraud_result.reasons,
                },
                reason=reason.strip(),
                conn=conn,
            )
            updated = conn.execute("SELECT * FROM weighments WHERE id = ?", (weighment_id,)).fetchone()
        return WeighmentOutcome(stage="COMPLETED", weighment=dict(updated), fraud_result=fraud_result)

    def cancel_open_weighment(self, weighment_id: int, reason: str, actor: UserSession) -> None:
        if not actor.has_permission(Permission.DELETE_RECORD):
            raise PermissionError(f"Role {actor.role.value} cannot cancel/delete weighment records.")
        if not reason.strip():
            raise ValueError("Reason is required to cancel a pending weighment.")
        now_iso = utc_now_iso()
        with self.repo.db.transaction() as conn:
            row = conn.execute("SELECT * FROM weighments WHERE id = ?", (weighment_id,)).fetchone()
            if not row:
                raise ValueError(f"Weighment #{weighment_id} not found.")
            if row["status"] != "OPEN":
                raise ValueError("Only OPEN pending weighments can be cancelled.")
            conn.execute(
                "UPDATE weighments SET status = 'CANCELLED', manual_reason = ?, updated_at = ? WHERE id = ?",
                (reason.strip(), now_iso, weighment_id),
            )
            self.audit.log(
                actor.username,
                actor.role.value,
                "CANCEL_OPEN_WEIGHMENT",
                "weighment",
                row["ticket_no"],
                old_value={"status": "OPEN", "vehicle_no": row["vehicle_no"], "weight_1_kg": row["weight_1_kg"]},
                new_value={"status": "CANCELLED"},
                reason=reason.strip(),
                conn=conn,
            )

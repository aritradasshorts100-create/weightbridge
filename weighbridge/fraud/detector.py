"""Fraud and anomaly detection engine implementing all 9 weighment integrity rules."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time as dt_time, timedelta, timezone
import statistics
from typing import Any

from weighbridge.config import AppConfig
from weighbridge.db.repositories import WeighmentRepository, normalize_vehicle_no


@dataclass(frozen=True)
class FraudCheckResult:
    """Aggregated outcome of all 9 fraud/anomaly checks on a weighment."""

    is_flagged: bool
    reasons: list[str]
    triggered_rules: list[int]

    @property
    def reason_text(self) -> str:
        return " | ".join(self.reasons)


def _parse_iso_local(ts_str: str | None) -> datetime | None:
    if not ts_str:
        return None
    try:
        dt = datetime.fromisoformat(ts_str)
        if dt.tzinfo is None:
            return dt
        return dt.astimezone()
    except ValueError:
        return None


def _parse_hhmm(value: str, fallback: dt_time) -> dt_time:
    try:
        parts = value.strip().split(":")
        return dt_time(hour=int(parts[0]), minute=int(parts[1]))
    except Exception:
        return fallback


def is_within_operating_hours(local_dt: datetime, start_str: str, end_str: str) -> bool:
    start_t = _parse_hhmm(start_str, dt_time(6, 0))
    end_t = _parse_hhmm(end_str, dt_time(22, 0))
    current_t = local_dt.time()
    if start_t <= end_t:
        return start_t <= current_t <= end_t
    # Overnight operating window (e.g. 20:00 to 06:00)
    return current_t >= start_t or current_t <= end_t


class FraudDetector:
    """Evaluates all 9 weighment anomaly and fraud rules."""

    def __init__(self, config: AppConfig, repo: WeighmentRepository) -> None:
        self.config = config
        self.repo = repo

    def evaluate(
        self,
        weighment: dict[str, Any],
        vehicle_record: dict[str, Any] | None = None,
        is_manual_edit: bool = False,
        manual_edit_reason: str = "",
        extra_drift_kg: float = 0.0,
    ) -> FraudCheckResult:
        reasons: list[str] = []
        rules: list[int] = []

        vno = normalize_vehicle_no(str(weighment.get("vehicle_no", "")))
        gross = float(weighment.get("gross_weight_kg") or 0.0)
        tare = float(weighment.get("tare_weight_kg") or 0.0)
        net = float(weighment.get("net_weight_kg") or 0.0)
        wid = weighment.get("id")

        # Rule 1: Net weight is negative or zero
        if net <= 0.0:
            rules.append(1)
            reasons.append(f"[R1] Net weight is zero or negative ({net:,.1f} kg)")

        # Rule 2: Tare weight differs from stored or historical average tare by > X kg or X%
        if tare > 0.0:
            ref_tares: list[tuple[str, float]] = []
            if vehicle_record and float(vehicle_record.get("stored_tare_kg") or 0.0) > 0.0:
                ref_tares.append(("stored tare", float(vehicle_record["stored_tare_kg"])))
            hist_tares = self.repo.get_historical_tares(vno, limit=10)
            if hist_tares:
                avg_hist = statistics.mean(hist_tares)
                if avg_hist > 0.0:
                    ref_tares.append(("historical avg tare", avg_hist))

            for label, ref_val in ref_tares:
                diff_kg = abs(tare - ref_val)
                diff_pct = (diff_kg / ref_val) * 100.0 if ref_val > 0 else 0.0
                if diff_kg > self.config.tare_deviation_kg or diff_pct > self.config.tare_deviation_pct:
                    rules.append(2)
                    reasons.append(
                        f"[R2] Tare {tare:,.1f} kg differs from {label} {ref_val:,.1f} kg "
                        f"by {diff_kg:,.1f} kg ({diff_pct:.1f}%)"
                    )
                    break

        # Rule 3: Gross weight exceeds legal or registered capacity
        capacity = (
            float(vehicle_record["max_capacity_kg"])
            if vehicle_record and float(vehicle_record.get("max_capacity_kg") or 0.0) > 0.0
            else float(self.config.default_max_capacity_kg)
        )
        if capacity > 0.0 and gross > capacity:
            rules.append(3)
            reasons.append(
                f"[R3] Gross weight {gross:,.1f} kg exceeds capacity {capacity:,.1f} kg (+{gross - capacity:,.1f} kg)"
            )

        # Rule 4: Rapid repeat weighment within M minutes OR pending 1st weighment older than N hours
        w1_dt = _parse_iso_local(weighment.get("weight_1_time"))
        w2_dt = _parse_iso_local(weighment.get("weight_2_time"))
        if w1_dt and w2_dt and not weighment.get("used_stored_tare"):
            pending_age_hours = (w2_dt - w1_dt).total_seconds() / 3600.0
            if pending_age_hours > float(self.config.stale_pending_hours):
                rules.append(4)
                reasons.append(
                    f"[R4] Pending 1st weighment was {pending_age_hours:.1f} hrs old "
                    f"(limit {self.config.stale_pending_hours:.1f} hrs)"
                )

        last_done = self.repo.get_last_completed_for_vehicle(vno)
        if last_done and last_done.get("id") != wid:
            prev_ts = _parse_iso_local(last_done.get("weight_2_time") or last_done.get("weight_1_time"))
            cur_ts = w2_dt or w1_dt
            if prev_ts and cur_ts:
                minutes_since = abs((cur_ts - prev_ts).total_seconds()) / 60.0
                if minutes_since < float(self.config.repeat_weighment_minutes):
                    rules.append(4)
                    reasons.append(
                        f"[R4] Vehicle {vno} weighed again within {minutes_since:.1f} min "
                        f"(ticket {last_done['ticket_no']}, limit {self.config.repeat_weighment_minutes} min)"
                    )

        # Rule 5: Exactly identical weights repeated across different trucks
        lookback_since = (
            datetime.now(timezone.utc) - timedelta(days=int(self.config.duplicate_weight_lookback_days))
        ).isoformat()
        dupes = self.repo.find_duplicate_weights_other_vehicles(
            vehicle_no=vno,
            gross_kg=gross,
            tare_kg=tare,
            net_kg=net,
            since_iso=lookback_since,
            exclude_weighment_id=int(wid) if wid is not None else None,
        )
        if dupes:
            other = dupes[0]
            matched_fields = []
            if gross > 0 and float(other.get("gross_weight_kg") or 0) == gross:
                matched_fields.append(f"Gross={gross:,.1f}kg")
            if tare > 0 and float(other.get("tare_weight_kg") or 0) == tare:
                matched_fields.append(f"Tare={tare:,.1f}kg")
            if net > 0 and float(other.get("net_weight_kg") or 0) == net:
                matched_fields.append(f"Net={net:,.1f}kg")
            rules.append(5)
            reasons.append(
                f"[R5] Identical {', '.join(matched_fields)} repeated from {other['vehicle_no']} ({other['ticket_no']})"
            )

        # Rule 6: Weight changed significantly between stable reading and printed/finalized value
        drift_limit = float(self.config.drift_threshold_kg)
        drift_msgs: list[str] = []
        if extra_drift_kg > drift_limit:
            drift_msgs.append(f"post-stable drift {extra_drift_kg:,.1f} kg")
        w1_locked = weighment.get("weight_1_stable_locked_kg")
        w1_val = weighment.get("weight_1_kg")
        if w1_locked is not None and w1_val is not None:
            d1 = abs(float(w1_val) - float(w1_locked))
            if d1 > drift_limit:
                drift_msgs.append(f"W1 changed {d1:,.1f} kg after stable lock")
        w2_locked = weighment.get("weight_2_stable_locked_kg")
        w2_val = weighment.get("weight_2_kg")
        printed_val = weighment.get("printed_weight_kg")
        if w2_locked is not None and w2_val is not None:
            d2 = abs(float(w2_val) - float(w2_locked))
            if d2 > drift_limit:
                drift_msgs.append(f"W2 changed {d2:,.1f} kg after stable lock")
        if printed_val is not None:
            ref_final = float(w2_locked if w2_locked is not None else (w1_locked if w1_locked is not None else gross))
            dp = abs(float(printed_val) - ref_final)
            if dp > drift_limit:
                drift_msgs.append(f"printed value differs from stable reading by {dp:,.1f} kg")
        if drift_msgs:
            rules.append(6)
            reasons.append(f"[R6] Weight changed after stable lock ({'; '.join(drift_msgs)})")

        # Rule 7: Weights recorded outside operating hours
        if self.config.operating_hours_enabled:
            outside_parts: list[str] = []
            if w1_dt and not is_within_operating_hours(w1_dt, self.config.operating_start_hour, self.config.operating_end_hour):
                outside_parts.append(f"W1 at {w1_dt.strftime('%H:%M')}")
            if w2_dt and not weighment.get("used_stored_tare") and not is_within_operating_hours(
                w2_dt, self.config.operating_start_hour, self.config.operating_end_hour
            ):
                outside_parts.append(f"W2 at {w2_dt.strftime('%H:%M')}")
            if outside_parts:
                rules.append(7)
                reasons.append(
                    f"[R7] Recorded outside operating hours ({self.config.operating_start_hour}-{self.config.operating_end_hour}): "
                    + ", ".join(outside_parts)
                )

        # Rule 8: Manual weight entry or manual edit
        manual_sources: list[str] = []
        if str(weighment.get("weight_1_source", "AUTO")).upper() == "MANUAL":
            manual_sources.append("W1 manual")
        if str(weighment.get("weight_2_source", "AUTO")).upper() == "MANUAL" and not weighment.get("used_stored_tare"):
            manual_sources.append("W2 manual")
        if is_manual_edit:
            manual_sources.append(f"Admin edit ({manual_edit_reason.strip()})" if manual_edit_reason else "Admin edit")
        if manual_sources:
            rules.append(8)
            reasons.append(f"[R8] Manual weight entry/edit ({', '.join(manual_sources)})")

        # Rule 9: Abnormal sudden drop or jump during weighing
        jump_details: list[str] = []
        if weighment.get("weight_1_jump_detected"):
            jump_details.append(weighment.get("weight_1_jump_detail") or "W1 sudden platform jump/drop")
        if weighment.get("weight_2_jump_detected"):
            jump_details.append(weighment.get("weight_2_jump_detail") or "W2 sudden platform jump/drop")
        if jump_details:
            rules.append(9)
            reasons.append(f"[R9] Abnormal sudden jump/drop during weighing ({'; '.join(jump_details)})")

        return FraudCheckResult(
            is_flagged=bool(reasons),
            reasons=reasons,
            triggered_rules=sorted(set(rules)),
        )

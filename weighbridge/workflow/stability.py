"""Scale reading stability detection and sudden jump/drift monitoring."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import time

from weighbridge.parsers.base import ParsedReading


@dataclass(frozen=True)
class StabilityStatus:
    """Snapshot produced on each incoming scale reading."""

    weight_kg: float
    is_stable: bool
    stable_duration_sec: float
    sample_count: int
    spread_kg: float
    jump_detected: bool
    jump_detail: str
    drift_from_locked_kg: float


class StabilityDetector:
    """Detects stable weight plateaus, mid-weighing step jumps, and post-lock drift."""

    def __init__(
        self,
        duration_sec: float = 3.0,
        tolerance_kg: float = 10.0,
        min_readings: int = 5,
        use_indicator_flag: bool = True,
        min_trigger_weight_kg: float = 500.0,
        jump_threshold_kg: float = 80.0,
    ) -> None:
        self.duration_sec = float(duration_sec)
        self.tolerance_kg = float(tolerance_kg)
        self.min_readings = int(min_readings)
        self.use_indicator_flag = bool(use_indicator_flag)
        self.min_trigger_weight_kg = float(min_trigger_weight_kg)
        self.jump_threshold_kg = float(jump_threshold_kg)

        self._window: deque[tuple[float, float, bool | None]] = deque()
        self._plateau_samples: list[float] = []
        self._plateau_baseline: float | None = None
        self._trip_jump_detected = False
        self._trip_jump_detail = ""
        self._locked_weight_kg: float | None = None
        self._max_post_lock_drift_kg: float = 0.0
        self._last_weight_kg: float | None = None
        self._had_reversal_anchor: float | None = None

    def reset_trip_monitors(self) -> None:
        """Reset per-truck-event jump and drift monitors when truck exits scale."""
        self._plateau_samples.clear()
        self._plateau_baseline = None
        self._trip_jump_detected = False
        self._trip_jump_detail = ""
        self._locked_weight_kg = None
        self._max_post_lock_drift_kg = 0.0
        self._had_reversal_anchor = None

    def lock_stable_weight(self, weight_kg: float) -> None:
        self._locked_weight_kg = float(weight_kg)
        self._max_post_lock_drift_kg = 0.0

    @property
    def trip_jump_detected(self) -> bool:
        return self._trip_jump_detected

    @property
    def trip_jump_detail(self) -> str:
        return self._trip_jump_detail

    @property
    def max_post_lock_drift_kg(self) -> float:
        return self._max_post_lock_drift_kg

    def update(self, reading: ParsedReading, now_monotonic: float | None = None) -> StabilityStatus:
        ts = time.monotonic() if now_monotonic is None else float(now_monotonic)
        w = float(reading.weight_kg)

        # Reset window if new reading jumped out of tolerance band or dropped below trigger
        if self._window and abs(w - self._window[-1][1]) > max(self.tolerance_kg * 2.0, 25.0):
            # Keep window trimming naturally, but track jump anomalies if truck is on platform
            pass

        self._window.append((ts, w, reading.is_stable_flag))
        # Prune samples older than duration_sec while preserving at least min_readings samples
        while len(self._window) > self.min_readings and (ts - self._window[1][0]) >= self.duration_sec:
            self._window.popleft()

        self._detect_mid_weighing_jump(w)
        self._last_weight_kg = w

        # Post-stable drift tracking while still above trigger
        drift_now = 0.0
        if self._locked_weight_kg is not None and w >= self.min_trigger_weight_kg:
            drift_now = abs(w - self._locked_weight_kg)
            if drift_now > self._max_post_lock_drift_kg:
                self._max_post_lock_drift_kg = drift_now

        span = (self._window[-1][0] - self._window[0][0]) if len(self._window) >= 2 else 0.0
        weights = [item[1] for item in self._window]
        spread = (max(weights) - min(weights)) if weights else 0.0

        flag_allows = True
        if self.use_indicator_flag and reading.is_stable_flag is False:
            flag_allows = False

        is_stable = (
            reading.valid
            and len(self._window) >= self.min_readings
            and span >= self.duration_sec
            and spread <= self.tolerance_kg
            and flag_allows
        )

        return StabilityStatus(
            weight_kg=w,
            is_stable=is_stable,
            stable_duration_sec=round(span, 2),
            sample_count=len(self._window),
            spread_kg=round(spread, 2),
            jump_detected=self._trip_jump_detected,
            jump_detail=self._trip_jump_detail,
            drift_from_locked_kg=round(self._max_post_lock_drift_kg, 2),
        )

    def _detect_mid_weighing_jump(self, w: float) -> None:
        """Detect abnormal sudden step jumps/drops once truck has settled near a load plateau."""
        if w < self.min_trigger_weight_kg:
            return

        if self._last_weight_kg is None or self._last_weight_kg < self.min_trigger_weight_kg:
            # Truck just entered scale; wait for a brief plateau before monitoring jumps
            self._plateau_samples = [w]
            self._plateau_baseline = None
            return

        delta = w - self._last_weight_kg
        if self._plateau_baseline is None:
            self._plateau_samples.append(w)
            if len(self._plateau_samples) >= 3:
                recent = self._plateau_samples[-3:]
                if (max(recent) - min(recent)) <= max(self.tolerance_kg * 3.0, 40.0):
                    self._plateau_baseline = sum(recent) / len(recent)
            return

        # We have a plateau baseline; watch for sudden jumps >= jump_threshold_kg
        if abs(delta) >= self.jump_threshold_kg and w >= self.min_trigger_weight_kg:
            # Distinguish normal departure drop only if it keeps dropping toward 0;
            # any upward spike or spike+reversal is always suspicious, and any step jump after lock is suspicious.
            if delta > 0:
                self._had_reversal_anchor = self._last_weight_kg
                self._trip_jump_detected = True
                self._trip_jump_detail = (
                    f"Sudden +{delta:.1f} kg jump from {self._last_weight_kg:.1f} kg to {w:.1f} kg while weighing"
                )
            elif self._had_reversal_anchor is not None and abs(w - self._had_reversal_anchor) <= 40.0:
                self._trip_jump_detected = True
                self._trip_jump_detail = (
                    f"Sudden {delta:.1f} kg drop back to {w:.1f} kg (suspected person/object leaving platform)"
                )
            elif self._locked_weight_kg is not None and w >= self.min_trigger_weight_kg:
                # Sudden drop while truck remains well above trigger weight
                self._trip_jump_detected = True
                self._trip_jump_detail = (
                    f"Sudden {delta:.1f} kg drop after weight lock ({self._last_weight_kg:.1f} -> {w:.1f} kg)"
                )

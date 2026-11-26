"""Scale event state machine guaranteeing one auto-capture per truck visit."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import time

from weighbridge.parsers.base import ParsedReading
from weighbridge.workflow.stability import StabilityDetector, StabilityStatus


class ScaleState(StrEnum):
    IDLE = "IDLE"
    WEIGHING = "WEIGHING"
    STABLE_CAPTURED = "STABLE_CAPTURED"
    WAIT_DEPARTURE = "WAIT_DEPARTURE"


@dataclass(frozen=True)
class ScaleStateTransition:
    """Output of feeding one reading into the scale state machine."""

    state: ScaleState
    stability: StabilityStatus
    capture_triggered: bool
    captured_weight_kg: float | None
    truck_departed: bool
    raw_line: str


class WeighmentStateMachine:
    """Tracks truck presence on the weighbridge platform and emits single capture events."""

    def __init__(
        self,
        stability_detector: StabilityDetector,
        min_trigger_weight_kg: float = 500.0,
        zero_return_threshold_kg: float = 100.0,
        zero_return_duration_sec: float = 1.5,
        auto_capture_enabled: bool = True,
    ) -> None:
        self.stability_detector = stability_detector
        self.min_trigger_weight_kg = float(min_trigger_weight_kg)
        self.zero_return_threshold_kg = float(zero_return_threshold_kg)
        self.zero_return_duration_sec = float(zero_return_duration_sec)
        self.auto_capture_enabled = bool(auto_capture_enabled)

        self.state: ScaleState = ScaleState.IDLE
        self.last_captured_weight_kg: float | None = None
        self._zero_since: float | None = None

    def process_reading(
        self,
        reading: ParsedReading,
        now_monotonic: float | None = None,
    ) -> ScaleStateTransition:
        ts = time.monotonic() if now_monotonic is None else float(now_monotonic)
        stability = self.stability_detector.update(reading, now_monotonic=ts)
        w = stability.weight_kg

        capture_triggered = False
        captured_weight: float | None = None
        truck_departed = False

        if self.state == ScaleState.IDLE:
            if w >= self.min_trigger_weight_kg:
                self.state = ScaleState.WEIGHING
                self._zero_since = None

        elif self.state == ScaleState.WEIGHING:
            if w < self.zero_return_threshold_kg:
                if self._zero_since is None:
                    self._zero_since = ts
                elif (ts - self._zero_since) >= self.zero_return_duration_sec:
                    self.state = ScaleState.IDLE
                    self.stability_detector.reset_trip_monitors()
                    self._zero_since = None
            else:
                self._zero_since = None
                if stability.is_stable and self.auto_capture_enabled:
                    self.state = ScaleState.STABLE_CAPTURED
                    self.last_captured_weight_kg = w
                    self.stability_detector.lock_stable_weight(w)
                    capture_triggered = True
                    captured_weight = w

        elif self.state == ScaleState.STABLE_CAPTURED:
            # Transition immediately to WAIT_DEPARTURE on next readings while truck remains on scale
            if w < self.zero_return_threshold_kg:
                self._zero_since = ts
                self.state = ScaleState.WAIT_DEPARTURE
            else:
                self.state = ScaleState.WAIT_DEPARTURE

        elif self.state == ScaleState.WAIT_DEPARTURE:
            if w < self.zero_return_threshold_kg:
                if self._zero_since is None:
                    self._zero_since = ts
                elif (ts - self._zero_since) >= self.zero_return_duration_sec:
                    self.state = ScaleState.IDLE
                    self.stability_detector.reset_trip_monitors()
                    self.last_captured_weight_kg = None
                    self._zero_since = None
                    truck_departed = True
            else:
                self._zero_since = None

        return ScaleStateTransition(
            state=self.state,
            stability=stability,
            capture_triggered=capture_triggered,
            captured_weight_kg=captured_weight,
            truck_departed=truck_departed,
            raw_line=reading.raw_line,
        )

    def mark_manual_capture(self, weight_kg: float) -> None:
        """Mark current scale presence as captured manually to prevent duplicate auto-capture."""
        if self.state in (ScaleState.IDLE, ScaleState.WEIGHING) and weight_kg >= self.min_trigger_weight_kg:
            self.state = ScaleState.WAIT_DEPARTURE
            self.last_captured_weight_kg = weight_kg
            self.stability_detector.lock_stable_weight(weight_kg)

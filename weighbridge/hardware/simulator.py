"""Realistic built-in Weighbridge Simulator transport for offline testing and demos."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math
import random
import threading
import time

from weighbridge.hardware.transport import BaseTransport


@dataclass
class _DemoStep:
    target_kg: float
    hold_seconds: float
    label: str


class SimulatorTransport(BaseTransport):
    """Generates realistic weighbridge raw lines with ramp, oscillation, stability, and anomalies."""

    def __init__(self, parser_style: str = "st_gs", emit_interval_sec: float = 0.25) -> None:
        self.parser_style = parser_style
        self.emit_interval_sec = emit_interval_sec
        self._open = False
        self._lock = threading.Lock()
        self._current_kg: float = 0.0
        self._target_kg: float = 0.0
        self._settle_ticks: int = 0
        self._spike_ticks_remaining: int = 0
        self._spike_delta_kg: float = 0.0
        self._demo_queue: deque[_DemoStep] = deque()
        self._demo_step_elapsed: float = 0.0
        self._demo_active_label: str = ""
        self._rng = random.Random(42)

    def set_parser_style(self, parser_style: str) -> None:
        with self._lock:
            self.parser_style = parser_style

    def open(self) -> None:
        with self._lock:
            self._open = True

    def close(self) -> None:
        with self._lock:
            self._open = False

    def is_open(self) -> bool:
        return self._open

    def describe(self) -> str:
        return f"Simulator ({self.parser_style})"

    def set_target_weight(self, target_kg: float, immediate: bool = False) -> None:
        with self._lock:
            self._demo_queue.clear()
            self._demo_active_label = ""
            self._target_kg = max(0.0, float(target_kg))
            if immediate:
                self._current_kg = self._target_kg
                self._settle_ticks = 10
            else:
                self._settle_ticks = 0

    def trigger_jump_anomaly(self, spike_kg: float = 190.0, ticks: int = 4) -> None:
        """Simulate someone stepping on/off the platform mid-weighment."""
        with self._lock:
            self._spike_delta_kg = float(spike_kg)
            self._spike_ticks_remaining = max(2, int(ticks))

    def trigger_post_stable_drift(self, delta_kg: float = 95.0) -> None:
        """Simulate weight shifting after initial stable lock."""
        with self._lock:
            self._target_kg = max(0.0, self._target_kg + float(delta_kg))
            self._current_kg = self._target_kg
            self._settle_ticks = 10

    def start_auto_demo_cycle(self, gross_kg: float = 28450.0, tare_kg: float = 10200.0) -> None:
        """Queue a full 2-weighment cycle: Weight 1 -> Exit -> Weight 2 -> Exit."""
        with self._lock:
            self._demo_queue.clear()
            self._demo_queue.append(_DemoStep(gross_kg, 6.0, f"Truck entering loaded ({gross_kg:,.0f} kg)"))
            self._demo_queue.append(_DemoStep(0.0, 3.5, "Truck leaving scale (Weight 1 done)"))
            self._demo_queue.append(_DemoStep(tare_kg, 6.0, f"Truck returning empty ({tare_kg:,.0f} kg)"))
            self._demo_queue.append(_DemoStep(0.0, 3.0, "Truck leaving scale (Trip completed)"))
            first = self._demo_queue.popleft()
            self._target_kg = first.target_kg
            self._demo_active_label = first.label
            self._demo_step_elapsed = 0.0
            self._settle_ticks = 0

    def get_state_snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "current_kg": round(self._current_kg, 1),
                "target_kg": round(self._target_kg, 1),
                "demo_label": self._demo_active_label,
                "demo_remaining_steps": len(self._demo_queue),
            }

    def read_line(self) -> str | None:
        if not self._open:
            return None
        time.sleep(self.emit_interval_sec)

        with self._lock:
            if not self._open:
                return None

            # Advance scripted demo steps if active
            if self._demo_active_label:
                self._demo_step_elapsed += self.emit_interval_sec
                # Check if current demo phase duration completed
                step_hold = 6.0 if self._target_kg > 0 else 3.2
                if self._demo_step_elapsed >= step_hold:
                    if self._demo_queue:
                        nxt = self._demo_queue.popleft()
                        self._target_kg = nxt.target_kg
                        self._demo_active_label = nxt.label
                        self._demo_step_elapsed = 0.0
                        self._settle_ticks = 0
                    else:
                        self._demo_active_label = ""

            diff = self._target_kg - self._current_kg
            if abs(diff) > 25.0:
                # Smooth realistic ramp with mechanical bounce
                step = diff * 0.45
                jitter = self._rng.uniform(-35.0, 35.0)
                self._current_kg = max(0.0, self._current_kg + step + jitter)
                self._settle_ticks = 0
                is_stable = False
            elif self._settle_ticks < 3:
                # Minor platform settling oscillation before locking stable
                damped = math.sin(self._settle_ticks * 1.8) * 8.0
                self._current_kg = max(0.0, self._target_kg + damped)
                self._settle_ticks += 1
                is_stable = False
            else:
                self._current_kg = self._target_kg
                self._settle_ticks += 1
                is_stable = True

            emitted_kg = self._current_kg
            if self._spike_ticks_remaining > 0:
                emitted_kg = max(0.0, emitted_kg + self._spike_delta_kg)
                self._spike_ticks_remaining -= 1
                is_stable = False

            return self.format_line(emitted_kg, is_stable, self.parser_style)

    @staticmethod
    def format_line(weight_kg: float, is_stable: bool, parser_style: str) -> str:
        rounded = int(round(weight_kg))
        status = "ST" if is_stable else "US"
        if parser_style == "plain_numeric":
            return f"  {rounded:6d} kg"
        if parser_style == "continuous_stream":
            return f"\x02W:{rounded:+07d}kg {status}\x03"
        if parser_style == "custom_regex":
            return f"{status},GS,{rounded:+07d}kg"
        return f"{status},GS,{rounded:+07d}kg"

"""Unit tests for StabilityDetector and WeighmentStateMachine."""

from weighbridge.parsers.base import ParsedReading
from weighbridge.workflow import ScaleState, StabilityDetector, WeighmentStateMachine


def _reading(w: float, stable: bool | None = True) -> ParsedReading:
    return ParsedReading(
        weight_kg=w,
        raw_value=w,
        unit="kg",
        is_stable_flag=stable,
        weight_mode="GROSS",
        is_overload=False,
        raw_line=f"ST,GS,{w:+.0f}kg",
        parser_name="st_gs",
        valid=True,
    )


def test_stability_ignores_fluctuations_and_locks_after_duration() -> None:
    det = StabilityDetector(duration_sec=3.0, tolerance_kg=10.0, min_readings=4)
    # Oscillating readings should not stabilize
    assert det.update(_reading(12000, False), now_monotonic=0.0).is_stable is False
    assert det.update(_reading(12150, False), now_monotonic=1.0).is_stable is False
    assert det.update(_reading(12340, True), now_monotonic=2.0).is_stable is False

    # Stable plateau starts at t=2.0 -> 3.0s later (t=5.0) should stabilize
    assert det.update(_reading(12340, True), now_monotonic=3.0).is_stable is False
    assert det.update(_reading(12342, True), now_monotonic=4.0).is_stable is False
    status = det.update(_reading(12340, True), now_monotonic=5.0)
    assert status.is_stable is True
    assert status.spread_kg <= 10.0


def test_state_machine_single_capture_per_truck_visit() -> None:
    det = StabilityDetector(duration_sec=2.0, tolerance_kg=5.0, min_readings=3)
    sm = WeighmentStateMachine(
        stability_detector=det,
        min_trigger_weight_kg=500.0,
        zero_return_threshold_kg=100.0,
        zero_return_duration_sec=1.0,
    )

    # Idle at 0
    tr = sm.process_reading(_reading(0.0, True), now_monotonic=0.0)
    assert tr.state == ScaleState.IDLE
    assert tr.capture_triggered is False

    # Truck drives onto scale and settles at 28450 kg
    sm.process_reading(_reading(15000.0, False), now_monotonic=1.0)
    sm.process_reading(_reading(28450.0, True), now_monotonic=2.0)
    sm.process_reading(_reading(28450.0, True), now_monotonic=3.0)
    tr_cap = sm.process_reading(_reading(28450.0, True), now_monotonic=4.2)
    assert tr_cap.capture_triggered is True
    assert tr_cap.captured_weight_kg == 28450.0
    assert tr_cap.state == ScaleState.STABLE_CAPTURED

    # Continued readings while truck sits on scale must NOT trigger a second capture
    for t in (5.0, 6.0, 7.0):
        tr_hold = sm.process_reading(_reading(28450.0, True), now_monotonic=t)
        assert tr_hold.capture_triggered is False
        assert tr_hold.state == ScaleState.WAIT_DEPARTURE

    # Truck exits to zero for >= 1.0s -> resets to IDLE
    sm.process_reading(_reading(20.0, True), now_monotonic=8.0)
    tr_exit = sm.process_reading(_reading(0.0, True), now_monotonic=9.2)
    assert tr_exit.state == ScaleState.IDLE
    assert tr_exit.truck_departed is True


def test_mid_weighing_jump_detection_without_false_positive_on_entry() -> None:
    det = StabilityDetector(duration_sec=2.0, tolerance_kg=10.0, min_readings=3, jump_threshold_kg=80.0)
    # Normal arrival ramp should NOT trigger jump anomaly
    det.update(_reading(0.0, True), now_monotonic=0.0)
    det.update(_reading(14000.0, False), now_monotonic=0.5)
    det.update(_reading(28450.0, True), now_monotonic=1.0)
    det.update(_reading(28450.0, True), now_monotonic=1.5)
    s1 = det.update(_reading(28450.0, True), now_monotonic=2.0)
    assert s1.jump_detected is False

    # Now someone steps onto platform (+180 kg) then steps off (-180 kg)
    s2 = det.update(_reading(28630.0, False), now_monotonic=2.5)
    assert s2.jump_detected is True
    assert "+180.0 kg" in s2.jump_detail

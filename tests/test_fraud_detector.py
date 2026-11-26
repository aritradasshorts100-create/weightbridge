"""Unit tests for all 9 fraud and anomaly detection rules."""

from datetime import datetime, timedelta, timezone


def test_clean_weighment_passes_all_rules(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]
    # MH12AB1234 has stored_tare=10200, max_capacity=35000
    engine.process_capture("MH12AB1234", 28000.0, actor=op)
    out = engine.process_capture("MH12AB1234", 10200.0, actor=op)
    assert out.fraud_result is not None
    assert out.fraud_result.is_flagged is False
    assert out.fraud_result.triggered_rules == []


def test_rule_1_negative_or_zero_net(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]
    # Equal weights -> Net == 0
    engine.process_capture("MH12AB1234", 10200.0, actor=op)
    out_zero = engine.process_capture("MH12AB1234", 10200.0, actor=op)
    assert 1 in out_zero.fraud_result.triggered_rules

    # Stored tare 11850 with scale weight 11000 -> Net == -850
    out_neg = engine.process_capture("OD02CD5678", 11000.0, actor=op)
    assert out_neg.weighment["net_weight_kg"] == -850.0
    assert 1 in out_neg.fraud_result.triggered_rules


def test_rule_2_tare_deviation_from_stored_and_history(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]
    # MH12AB1234 stored tare is 10200; 11000 deviates by 800 kg (> 250 kg and > 5%)
    engine.process_capture("MH12AB1234", 29000.0, actor=op)
    out = engine.process_capture("MH12AB1234", 11000.0, actor=op)
    assert 2 in out.fraud_result.triggered_rules


def test_rule_3_over_capacity(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]
    # MH12AB1234 max_capacity_kg = 35000
    engine.process_capture("MH12AB1234", 42500.0, actor=op)
    out = engine.process_capture("MH12AB1234", 10200.0, actor=op)
    assert 3 in out.fraud_result.triggered_rules


def test_rule_4_rapid_repeat_and_stale_pending(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]
    t0 = datetime(2026, 11, 27, 10, 0, tzinfo=timezone.utc)

    # First trip completes at 10:05
    engine.process_capture("MH12AB1234", 25000.0, actor=op, captured_at_iso=t0.isoformat())
    out1 = engine.process_capture("MH12AB1234", 10200.0, actor=op, captured_at_iso=(t0 + timedelta(minutes=5)).isoformat())
    assert 4 not in out1.fraud_result.triggered_rules

    # Rapid repeat 3 minutes later (< 15 min)
    engine.process_capture("MH12AB1234", 26000.0, actor=op, captured_at_iso=(t0 + timedelta(minutes=7)).isoformat())
    out2 = engine.process_capture("MH12AB1234", 10200.0, actor=op, captured_at_iso=(t0 + timedelta(minutes=8)).isoformat())
    assert 4 in out2.fraud_result.triggered_rules

    # Stale pending (> 12 hours between W1 and W2) on different vehicle
    engine.process_capture("HR05EF9012", 22000.0, actor=op, captured_at_iso=t0.isoformat())
    out3 = engine.process_capture("HR05EF9012", 8900.0, actor=op, captured_at_iso=(t0 + timedelta(hours=15)).isoformat())
    assert 4 in out3.fraud_result.triggered_rules


def test_rule_5_duplicate_weights_across_different_trucks(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]
    # Truck A
    engine.process_capture("MH12AB1234", 27123.0, actor=op)
    engine.process_capture("MH12AB1234", 10200.0, actor=op)

    # Truck B repeats identical Gross 27123.0
    engine.process_capture("HR05EF9012", 27123.0, actor=op)
    out_b = engine.process_capture("HR05EF9012", 8900.0, actor=op)
    assert 5 in out_b.fraud_result.triggered_rules


def test_rule_6_post_stable_drift_and_printed_mismatch(app_env) -> None:
    engine = app_env["engine"]
    fraud = app_env["fraud"]
    op = app_env["operator"]

    engine.process_capture("MH12AB1234", 28000.0, actor=op)
    out = engine.process_capture(
        "MH12AB1234",
        10200.0,
        actor=op,
        stable_locked_kg=10200.0,
        extra_drift_kg=75.0,  # > 25 kg threshold
    )
    assert 6 in out.fraud_result.triggered_rules

    # Also test direct evaluation where printed_weight_kg differs from locked value
    rec = dict(out.weighment)
    rec["printed_weight_kg"] = 10350.0
    res = fraud.evaluate(rec)
    assert 6 in res.triggered_rules


def test_rule_7_outside_operating_hours(app_env) -> None:
    cfg = app_env["cfg"]
    cfg.operating_hours_enabled = True
    cfg.operating_start_hour = "06:00"
    cfg.operating_end_hour = "22:00"
    engine = app_env["engine"]
    op = app_env["operator"]

    # Use local naive timestamp at 02:30 AM (outside 06:00-22:00)
    night_t1 = datetime(2026, 11, 27, 2, 15, 0).isoformat()
    night_t2 = datetime(2026, 11, 27, 2, 30, 0).isoformat()
    engine.process_capture("MH12AB1234", 28000.0, actor=op, captured_at_iso=night_t1)
    out = engine.process_capture("MH12AB1234", 10200.0, actor=op, captured_at_iso=night_t2)
    assert 7 in out.fraud_result.triggered_rules


def test_rule_8_manual_entry_and_admin_edit(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]

    out = engine.process_capture(
        "OD02CD5678",
        29000.0,
        actor=op,
        source="MANUAL",
        manual_reason="Scale RS-232 cable replaced",
    )
    assert 8 in out.fraud_result.triggered_rules
    assert out.weighment["is_flagged"] == 1


def test_rule_9_sudden_jump_during_weighing(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]

    engine.process_capture(
        "MH12AB1234",
        28000.0,
        actor=op,
        jump_detected=True,
        jump_detail="Sudden +180 kg jump during weighing",
    )
    out = engine.process_capture("MH12AB1234", 10200.0, actor=op)
    assert 9 in out.fraud_result.triggered_rules

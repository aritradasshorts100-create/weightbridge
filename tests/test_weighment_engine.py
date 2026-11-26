"""Unit tests for Gross/Tare/Net logic, two-weighment workflow, stored tare, and RBAC edits."""

import pytest

from weighbridge.workflow import compute_gross_tare_net


def test_compute_gross_tare_net_modes() -> None:
    # AUTO Inbound (enters loaded, leaves empty)
    g, t, n, d = compute_gross_tare_net(28450.0, 10200.0, direction="AUTO")
    assert (g, t, n, d) == (28450.0, 10200.0, 18250.0, "INBOUND")

    # AUTO Outbound (enters empty, leaves loaded)
    g, t, n, d = compute_gross_tare_net(9800.0, 26300.0, direction="AUTO")
    assert (g, t, n, d) == (26300.0, 9800.0, 16500.0, "OUTBOUND")

    # Explicit INBOUND where exit > entry -> negative net (caught by Fraud Rule 1!)
    g, t, n, d = compute_gross_tare_net(10000.0, 12000.0, direction="INBOUND")
    assert (g, t, n, d) == (10000.0, 12000.0, -2000.0, "INBOUND")

    # Explicit OUTBOUND
    g, t, n, d = compute_gross_tare_net(10000.0, 24500.0, direction="OUTBOUND")
    assert (g, t, n, d) == (24500.0, 10000.0, 14500.0, "OUTBOUND")

    # Stored tare single weighment
    g, t, n, d = compute_gross_tare_net(29500.0, 11850.0, direction="OUTBOUND", used_stored_tare=True)
    assert (g, t, n, d) == (29500.0, 11850.0, 17650.0, "OUTBOUND")


def test_two_weighment_workflow_and_stored_tare(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]

    # 1st weighment opens pending trip for MH12AB1234 (use_stored_tare=0)
    out1 = engine.process_capture("MH12AB1234", 28450.0, actor=op, party_name="Shree Balaji Minerals", material_name="Iron Ore Fines")
    assert out1.stage == "FIRST_WEIGHMENT_OPEN"
    assert out1.weighment["status"] == "OPEN"

    # 2nd weighment matches open trip and computes Gross/Tare/Net
    out2 = engine.process_capture("MH12AB1234", 10200.0, actor=op)
    assert out2.stage == "COMPLETED"
    w = out2.weighment
    assert w["ticket_no"] == out1.weighment["ticket_no"]
    assert w["gross_weight_kg"] == 28450.0
    assert w["tare_weight_kg"] == 10200.0
    assert w["net_weight_kg"] == 18250.0
    assert w["resolved_direction"] == "INBOUND"
    assert w["is_flagged"] == 0

    # OD02CD5678 has use_stored_tare=1 and stored_tare_kg=11850.0 -> completes in 1 weighment
    out_st = engine.process_capture("OD02CD5678", 29850.0, actor=op)
    assert out_st.stage == "COMPLETED"
    assert out_st.weighment["used_stored_tare"] == 1
    assert out_st.weighment["tare_weight_kg"] == 11850.0
    assert out_st.weighment["net_weight_kg"] == 18000.0
    assert out_st.weighment["ticket_no"] != w["ticket_no"]


def test_rbac_blocks_operator_edit_and_allows_audited_admin_edit(app_env) -> None:
    engine = app_env["engine"]
    op = app_env["operator"]
    admin = app_env["admin"]

    out = engine.process_capture("OD02CD5678", 25000.0, actor=op)
    wid = int(out.weighment["id"])

    with pytest.raises(PermissionError):
        engine.admin_edit_weighment(wid, {"gross_weight_kg": 26000.0}, reason="Attempt", actor=op)

    with pytest.raises(ValueError):
        engine.admin_edit_weighment(wid, {"gross_weight_kg": 26000.0}, reason="   ", actor=admin)

    edited = engine.admin_edit_weighment(
        wid,
        {"gross_weight_kg": 26000.0, "tare_weight_kg": 11850.0},
        reason="Verified slip correction",
        actor=admin,
    )
    assert edited.weighment["net_weight_kg"] == 14150.0
    assert edited.weighment["is_flagged"] == 1
    assert 8 in edited.fraud_result.triggered_rules

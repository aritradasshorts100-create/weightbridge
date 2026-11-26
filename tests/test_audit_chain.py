"""Unit tests for scrypt passwords and SHA-256 tamper-proof audit log hash chain."""

import os
from weighbridge.auth import hash_password, verify_password


def test_scrypt_password_hashing_and_login(app_env) -> None:
    users = app_env["users"]
    admin = app_env["admin"]

    h = hash_password("unit-test-pass-1")
    assert h.startswith("scrypt$")
    assert verify_password("unit-test-pass-1", h) is True
    assert verify_password("WrongPass", h) is False

    # Seeded accounts authenticate using configured environment passwords
    assert users.authenticate("admin", os.environ["WEIGHBRIDGE_ADMIN_PASSWORD"]) is not None
    assert users.authenticate("operator", os.environ["WEIGHBRIDGE_OPERATOR_PASSWORD"]) is not None
    assert users.authenticate("viewer", os.environ["WEIGHBRIDGE_VIEWER_PASSWORD"]) is not None
    assert users.authenticate("admin", "bad") is None

    users.create_user("shift2", "Shift 2 Operator", "OPERATOR", "pass999", admin)
    sess = users.authenticate("shift2", "pass999")
    assert sess is not None and sess.role.value == "OPERATOR"


def test_audit_hash_chain_detects_edits_and_deletions(app_env) -> None:
    db = app_env["db"]
    audit = app_env["audit"]
    engine = app_env["engine"]
    op = app_env["operator"]

    engine.process_capture("MH12AB1234", 28000.0, actor=op)
    engine.process_capture("MH12AB1234", 10200.0, actor=op)
    engine.process_capture("OD02CD5678", 29000.0, actor=op)

    res_ok = audit.verify_chain()
    assert res_ok.valid is True
    assert res_ok.total_entries >= 3

    # Tamper entry #2 payload directly in SQLite
    with db.transaction() as conn:
        conn.execute("UPDATE audit_logs SET reason = 'FORGED_REASON' WHERE id = 2")
    res_tamper = audit.verify_chain()
    assert res_tamper.valid is False
    assert res_tamper.broken_at_id == 2

    # Restore by testing deletion detection in fresh chain check: delete row 2
    with db.transaction() as conn:
        conn.execute("DELETE FROM audit_logs WHERE id = 2")
    res_del = audit.verify_chain()
    assert res_del.valid is False

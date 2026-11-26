"""Shared pytest fixtures for WeighBridge Auto Logger tests."""

from __future__ import annotations

from pathlib import Path
import pytest

from weighbridge.auth.security import Role, UserSession
from weighbridge.config import AppConfig, AppPaths
from weighbridge.db import AuditRepository, Database, MasterDataRepository, UserRepository, WeighmentRepository
from weighbridge.excel import ExcelExporter
from weighbridge.fraud import FraudDetector
from weighbridge.workflow import WeighmentEngine


@pytest.fixture()
def app_env(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("WEIGHBRIDGE_ADMIN_PASSWORD", "test-admin-pw")
    monkeypatch.setenv("WEIGHBRIDGE_OPERATOR_PASSWORD", "test-oper-pw")
    monkeypatch.setenv("WEIGHBRIDGE_VIEWER_PASSWORD", "test-view-pw")
    cfg = AppConfig(
        operating_hours_enabled=False,  # Avoid flakiness based on wall-clock hour unless specifically testing Rule 7
        excel_output_dir=str(tmp_path / "excel"),
        backup_dir=str(tmp_path / "backups"),
    )
    paths = AppPaths.from_root(tmp_path, cfg)
    db = Database(paths.db_file)
    audit = AuditRepository(db)
    users = UserRepository(db, audit)
    master = MasterDataRepository(db, audit)
    weighments = WeighmentRepository(db, audit)
    fraud = FraudDetector(cfg, weighments)
    engine = WeighmentEngine(cfg, weighments, master, audit, fraud)
    excel = ExcelExporter(cfg, paths.excel_dir, weighments)

    return {
        "cfg": cfg,
        "paths": paths,
        "db": db,
        "audit": audit,
        "users": users,
        "master": master,
        "weighments": weighments,
        "fraud": fraud,
        "engine": engine,
        "excel": excel,
        "admin": UserSession(1, "admin", "System Administrator", Role.ADMIN),
        "operator": UserSession(2, "operator", "Weighbridge Operator", Role.OPERATOR),
        "viewer": UserSession(3, "viewer", "Audit Viewer", Role.VIEWER),
    }

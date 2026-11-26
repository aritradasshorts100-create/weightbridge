"""End-to-end integration test from Simulator -> Parser -> StateMachine -> ANPR -> DB -> Excel -> PDF -> Backup."""

from pathlib import Path
from PySide6.QtWidgets import QApplication

from weighbridge.auth import Role, UserSession
from weighbridge.hardware.simulator import SimulatorTransport
from weighbridge.parsers import STGSParser
from weighbridge.reports import generate_weighment_slip_pdf
from weighbridge.services import AppController, BackupService
from weighbridge.vision import AnprService
from weighbridge.workflow import StabilityDetector, WeighmentStateMachine


def test_full_end_to_end_simulator_flow(app_env) -> None:
    cfg = app_env["cfg"]
    paths = app_env["paths"]
    db = app_env["db"]
    engine = app_env["engine"]
    excel = app_env["excel"]
    audit = app_env["audit"]
    op = app_env["operator"]

    parser = STGSParser()
    det = StabilityDetector(duration_sec=1.0, tolerance_kg=10.0, min_readings=3)
    sm = WeighmentStateMachine(det, min_trigger_weight_kg=500.0, zero_return_threshold_kg=100.0, zero_return_duration_sec=0.5)
    anpr = AnprService(paths.photos_dir, camera_source="simulator", backend="simulated")

    # Simulate Weight 1 (truck loaded 28450 kg)
    sim_lines_w1 = [
        SimulatorTransport.format_line(0, True, "st_gs"),
        SimulatorTransport.format_line(14000, False, "st_gs"),
        SimulatorTransport.format_line(28450, True, "st_gs"),
        SimulatorTransport.format_line(28450, True, "st_gs"),
        SimulatorTransport.format_line(28450, True, "st_gs"),
    ]
    captured_w1 = None
    for idx, line in enumerate(sim_lines_w1):
        tr = sm.process_reading(parser.parse(line), now_monotonic=float(idx))
        if tr.capture_triggered:
            captured_w1 = tr.captured_weight_kg
    assert captured_w1 == 28450.0

    anpr_1 = anpr.capture_and_recognize("W1", weight_kg=captured_w1, simulated_plate="MH12AB1234")
    assert anpr_1.success and Path(anpr_1.photo_path).exists()
    assert anpr_1.vehicle_no == "MH12AB1234"

    out1 = engine.process_capture(
        vehicle_no=anpr_1.vehicle_no,
        weight_kg=captured_w1,
        actor=op,
        photo_path=anpr_1.photo_path,
        raw_line=sim_lines_w1[-1],
    )
    assert out1.stage == "FIRST_WEIGHMENT_OPEN"

    # Truck exits to zero
    sm.process_reading(parser.parse(SimulatorTransport.format_line(0, True, "st_gs")), now_monotonic=6.0)
    tr_exit = sm.process_reading(parser.parse(SimulatorTransport.format_line(0, True, "st_gs")), now_monotonic=6.8)
    assert tr_exit.truck_departed is True

    # Truck returns empty (10200 kg)
    sim_lines_w2 = [
        SimulatorTransport.format_line(10200, True, "st_gs"),
        SimulatorTransport.format_line(10200, True, "st_gs"),
        SimulatorTransport.format_line(10200, True, "st_gs"),
    ]
    captured_w2 = None
    for idx, line in enumerate(sim_lines_w2):
        tr = sm.process_reading(parser.parse(line), now_monotonic=10.0 + idx)
        if tr.capture_triggered:
            captured_w2 = tr.captured_weight_kg
    assert captured_w2 == 10200.0

    out2 = engine.process_capture(
        vehicle_no="MH12AB1234",
        weight_kg=captured_w2,
        actor=op,
        photo_path=anpr_1.photo_path,
    )
    assert out2.stage == "COMPLETED"
    assert out2.weighment["net_weight_kg"] == 18250.0

    # Excel + PDF Slip + Online Backup + Audit Chain Verification
    sync_res = excel.sync_pending()
    assert sync_res.synced_count == 1
    slip_path = paths.slips_dir / f"{out2.weighment['ticket_no']}.pdf"
    generate_weighment_slip_pdf(out2.weighment, cfg, slip_path)
    assert slip_path.exists() and slip_path.stat().st_size > 1000

    backup_svc = BackupService(db, paths, cfg)
    backup_dir = backup_svc.run_backup_now()
    assert (backup_dir / "weighbridge.db").exists()
    assert list((backup_dir / "excel").glob("*.xlsx"))

    assert audit.verify_chain().valid is True


def test_ui_mainwindow_offscreen_smoke(app_env, monkeypatch) -> None:
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    from weighbridge.ui import MainWindow

    controller = AppController(
        config=app_env["cfg"],
        paths=app_env["paths"],
        db=app_env["db"],
        current_user=UserSession(1, "admin", "System Administrator", Role.ADMIN),
    )
    win = MainWindow(controller)
    for page in ("dashboard", "pending", "flagged", "reports", "master", "audit", "settings"):
        win.navigate_to(page)
    win.quit_application()
    app.processEvents()


def test_live_controller_threaded_simulator_cycle(app_env) -> None:
    """Exercises real background ScaleReaderService + SimulatorTransport + AppController + ExcelSyncWorker."""
    import time

    app = QApplication.instance() or QApplication([])
    cfg = app_env["cfg"]
    cfg.stability_duration_sec = 0.6
    cfg.min_consecutive_readings = 3
    cfg.zero_return_duration_sec = 0.4
    cfg.excel_sync_interval_sec = 0.5
    cfg.camera_enabled = True
    cfg.camera_source = "simulator"

    controller = AppController(
        config=cfg,
        paths=app_env["paths"],
        db=app_env["db"],
        current_user=UserSession(1, "admin", "System Administrator", Role.ADMIN),
    )
    controller.scale_service.simulator.emit_interval_sec = 0.1
    controller.set_active_trip_context("MH12AB1234", "Shree Balaji Minerals", "Iron Ore Fines", "AUTO")
    controller.start_services()
    try:
        # 1. Truck arrives loaded (28,450 kg)
        controller.scale_service.simulator.set_target_weight(28450.0, immediate=True)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            app.processEvents()
            if controller.weighment_repo.get_open_weighment("MH12AB1234") is not None:
                break
            time.sleep(0.05)
        open_trip = controller.weighment_repo.get_open_weighment("MH12AB1234")
        assert open_trip is not None
        assert open_trip["weight_1_kg"] == 28450.0

        # 2. Truck exits to 0 kg
        controller.scale_service.simulator.set_target_weight(0.0, immediate=True)
        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            app.processEvents()
            if controller.state_machine.state.value == "IDLE":
                break
            time.sleep(0.05)
        assert controller.state_machine.state.value == "IDLE"

        # 3. Truck returns empty (10,200 kg) -> completes trip + generates PDF + syncs Excel
        controller.scale_service.simulator.set_target_weight(10200.0, immediate=True)
        deadline = time.monotonic() + 5.0
        completed = []
        while time.monotonic() < deadline:
            app.processEvents()
            completed = controller.weighment_repo.query_weighments(vehicle_no="MH12AB1234", status="COMPLETED")
            if completed and completed[0]["excel_sync_status"] == "SYNCED":
                break
            time.sleep(0.05)

        assert len(completed) == 1
        rec = completed[0]
        assert rec["gross_weight_kg"] == 28450.0
        assert rec["tare_weight_kg"] == 10200.0
        assert rec["net_weight_kg"] == 18250.0
        assert rec["excel_sync_status"] == "SYNCED"
        assert Path(rec["slip_pdf_path"]).exists()
    finally:
        controller.stop_services()


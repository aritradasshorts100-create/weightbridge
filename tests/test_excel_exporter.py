"""Tests for Excel automation: columns, monthly/daily rotation, red flags, and lock buffering."""

import os
from pathlib import Path
import openpyxl

from weighbridge.excel import EXCEL_COLUMNS, ExcelFileLockedError


def test_excel_monthly_sheet_and_red_flag_highlight(app_env) -> None:
    engine = app_env["engine"]
    excel = app_env["excel"]
    op = app_env["operator"]

    # Record 1: Clean OK weighment
    engine.process_capture("MH12AB1234", 28000.0, actor=op)
    ok_out = engine.process_capture("MH12AB1234", 10200.0, actor=op)

    # Record 2: Flagged overweight manual weighment
    flag_out = engine.process_capture(
        "OD02CD5678",
        52000.0,
        actor=op,
        source="MANUAL",
        manual_reason="Emergency manual entry",
    )

    sync_res = excel.sync_pending()
    assert sync_res.synced_count == 2
    assert sync_res.pending_count == 0

    wb_path = Path(sync_res.last_file)
    assert wb_path.exists()
    wb = openpyxl.load_workbook(wb_path)
    assert "Summary" in wb.sheetnames

    data_sheets = [s for s in wb.sheetnames if s != "Summary"]
    assert len(data_sheets) == 1
    ws = wb[data_sheets[0]]
    headers = [ws.cell(1, c).value for c in range(1, len(EXCEL_COLUMNS) + 1)]
    assert headers == EXCEL_COLUMNS

    assert ws.cell(2, 1).value == ok_out.weighment["ticket_no"]
    assert ws.cell(2, 13).value == "OK"
    assert ws.cell(3, 1).value == flag_out.weighment["ticket_no"]
    assert ws.cell(3, 13).value == "Flagged"
    # Verify red highlight fill on flagged row
    assert ws.cell(3, 1).fill.start_color.rgb.endswith("FEE2E2")


def test_excel_daily_file_rotation_and_lock_recovery(app_env, monkeypatch) -> None:
    cfg = app_env["cfg"]
    cfg.excel_rotation_mode = "daily_file"
    engine = app_env["engine"]
    excel = app_env["excel"]
    op = app_env["operator"]

    out = engine.process_capture("OD02CD5678", 29000.0, actor=op)
    target_path, sheet_name = excel.target_path_for(out.weighment)
    assert sheet_name == "Weighments"

    # Simulate file open/locked in Excel during sync
    def _raise_locked(*_args, **_kwargs):
        raise ExcelFileLockedError("Excel file is currently open/locked. Buffered in SQLite.")

    monkeypatch.setattr("weighbridge.excel.exporter._save_workbook_atomic", _raise_locked)
    res_locked = excel.sync_pending()
    assert res_locked.synced_count == 0
    assert res_locked.pending_count == 1
    assert "open/locked" in res_locked.error_message

    # Restore normal save and verify buffered SQLite record syncs automatically
    monkeypatch.undo()
    res_recovered = excel.sync_pending()
    assert res_recovered.synced_count == 1
    assert res_recovered.pending_count == 0
    assert target_path.exists()
    assert excel.master_summary_path().exists()

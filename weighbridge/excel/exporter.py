"""Thread-safe, lock-resilient Excel automation with monthly/daily rotation and Summary sheets."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import queue
import threading
import time
from typing import Any, Callable

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from weighbridge.config import AppConfig
from weighbridge.db.repositories import WeighmentRepository
from weighbridge.parsers.base import from_kg

logger = logging.getLogger("weighbridge.excel")


EXCEL_COLUMNS = [
    "Ticket No",
    "Date",
    "Time In",
    "Time Out",
    "Vehicle No",
    "Party/Supplier",
    "Material",
    "Direction (In/Out)",
    "Gross Weight",
    "Tare Weight",
    "Net Weight",
    "Unit",
    "Status (OK / Flagged)",
    "Flag Reason",
    "Photo path",
]

HEADER_FILL = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
HEADER_FONT = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
SUBHEADER_FILL = PatternFill(start_color="334155", end_color="334155", fill_type="solid")
OK_FILL = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
OK_FONT = Font(name="Calibri", size=10, bold=True, color="166534")
FLAG_ROW_FILL = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
FLAG_FONT = Font(name="Calibri", size=10, bold=True, color="991B1B")
NORMAL_FONT = Font(name="Calibri", size=10, color="0F172A")
BOLD_FONT = Font(name="Calibri", size=10, bold=True, color="0F172A")
THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)


class ExcelFileLockedError(PermissionError):
    """Raised when the target Excel file is open in Excel or locked by another process."""


@dataclass(frozen=True)
class ExcelSyncResult:
    synced_count: int
    pending_count: int
    last_file: str
    error_message: str = ""


def _parse_local_dt(iso_str: str | None) -> datetime:
    if not iso_str:
        return datetime.now()
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.astimezone() if dt.tzinfo else dt
    except ValueError:
        return datetime.now()


def _is_file_locked_oserror(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    if isinstance(exc, OSError) and getattr(exc, "winerror", None) in (32, 33, 5):
        return True
    return False


def _save_workbook_atomic(wb: openpyxl.Workbook, target_path: Path) -> None:
    """Safely save workbook to a temp file and atomically replace target; detects Excel locks."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    # Pre-check write lock on existing target so we fail cleanly before writing temp file
    if target_path.exists():
        try:
            with target_path.open("r+b"):
                pass
        except OSError as exc:
            if _is_file_locked_oserror(exc):
                raise ExcelFileLockedError(
                    f"Excel file '{target_path.name}' is currently open/locked. Buffered in SQLite."
                ) from exc

    tmp_path = target_path.with_name(f".{target_path.stem}.tmp{target_path.suffix}")
    try:
        wb.save(tmp_path)
        os.replace(tmp_path, target_path)
    except OSError as exc:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        if _is_file_locked_oserror(exc):
            raise ExcelFileLockedError(
                f"Excel file '{target_path.name}' is currently open/locked. Buffered in SQLite."
            ) from exc
        raise


def _load_or_create_workbook(target_path: Path) -> openpyxl.Workbook:
    if target_path.exists():
        try:
            return openpyxl.load_workbook(target_path)
        except OSError as exc:
            if _is_file_locked_oserror(exc):
                raise ExcelFileLockedError(
                    f"Excel file '{target_path.name}' is locked for reading."
                ) from exc
            raise
    wb = openpyxl.Workbook()
    # Keep default sheet for reuse; caller renames/organizes sheets
    return wb


class ExcelExporter:
    """Writes completed weighments and Summary sheets safely to .xlsx workbooks."""

    def __init__(self, config: AppConfig, excel_dir: Path, repo: WeighmentRepository) -> None:
        self.config = config
        self.excel_dir = excel_dir
        self.repo = repo
        self._io_lock = threading.Lock()

    def target_path_for(self, weighment: dict[str, Any]) -> tuple[Path, str]:
        """Return (workbook_path, data_sheet_name) based on rotation setting."""
        dt = _parse_local_dt(weighment.get("weight_2_time") or weighment.get("created_at"))
        prefix = (self.config.excel_filename_prefix or "WeighBridge_Log").strip()
        if self.config.excel_rotation_mode == "daily_file":
            filename = f"{prefix}_{dt.strftime('%Y-%m-%d')}.xlsx"
            return self.excel_dir / filename, "Weighments"
        filename = f"{prefix}.xlsx"
        return self.excel_dir / filename, dt.strftime("%Y-%m")

    def master_summary_path(self) -> Path:
        prefix = (self.config.excel_filename_prefix or "WeighBridge_Log").strip()
        if self.config.excel_rotation_mode == "daily_file":
            return self.excel_dir / f"{prefix}_Master_Summary.xlsx"
        return self.excel_dir / f"{prefix}.xlsx"

    def export_weighment(self, weighment: dict[str, Any]) -> Path:
        """Append or update one completed weighment row and refresh the Summary sheet."""
        with self._io_lock:
            wb_path, sheet_name = self.target_path_for(weighment)
            wb = _load_or_create_workbook(wb_path)
            if wb.sheetnames == ["Sheet"] and wb["Sheet"].max_row == 1 and wb["Sheet"]["A1"].value is None:
                ws = wb["Sheet"]
                ws.title = sheet_name
            elif sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
            else:
                ws = wb.create_sheet(title=sheet_name)

            self._ensure_data_headers(ws)
            self._upsert_row(ws, weighment)
            self._autofit_columns(ws, min_width=12, max_width=44)

            # Refresh Summary sheet inside this workbook
            dt = _parse_local_dt(weighment.get("weight_2_time") or weighment.get("created_at"))
            if self.config.excel_rotation_mode == "daily_file":
                day_str = dt.strftime("%Y-%m-%d")
                records = self.repo.query_weighments(
                    start_date=day_str, end_date=day_str, status="COMPLETED", limit=10000
                )
            else:
                records = self.repo.query_weighments(status="COMPLETED", limit=50000)

            self._rebuild_summary_sheet(wb, records, title_suffix="Master Summary")
            _save_workbook_atomic(wb, wb_path)

            # In daily_file mode, also maintain the consolidated Master Summary workbook
            if self.config.excel_rotation_mode == "daily_file":
                master_path = self.master_summary_path()
                all_records = self.repo.query_weighments(status="COMPLETED", limit=50000)
                m_wb = _load_or_create_workbook(master_path)
                if m_wb.sheetnames == ["Sheet"] and m_wb["Sheet"]["A1"].value is None:
                    m_wb["Sheet"].title = "Summary"
                self._rebuild_summary_sheet(m_wb, all_records, title_suffix="All-Days Master Summary")
                _save_workbook_atomic(m_wb, master_path)

            return wb_path

    def sync_pending(self) -> ExcelSyncResult:
        """Flush all SQLite-buffered completed weighments with excel_sync_status == 'PENDING'."""
        pending = self.repo.list_pending_excel_sync()
        if not pending:
            return ExcelSyncResult(synced_count=0, pending_count=0, last_file="")

        synced = 0
        last_file = ""
        last_err = ""
        for idx, row in enumerate(pending):
            try:
                path = self.export_weighment(row)
                self.repo.mark_excel_synced(int(row["id"]))
                synced += 1
                last_file = str(path)
            except ExcelFileLockedError as exc:
                last_err = str(exc)
                for rem in pending[idx:]:
                    self.repo.mark_excel_sync_error(int(rem["id"]), last_err)
                break
            except Exception as exc:
                last_err = f"Excel export error: {exc}"
                logger.exception("Failed exporting ticket %s to Excel", row.get("ticket_no"))
                self.repo.mark_excel_sync_error(int(row["id"]), last_err)

        remaining = len(self.repo.list_pending_excel_sync())
        return ExcelSyncResult(
            synced_count=synced,
            pending_count=remaining,
            last_file=last_file,
            error_message=last_err,
        )

    def _ensure_data_headers(self, ws: openpyxl.worksheet.worksheet.Worksheet) -> None:
        if ws.cell(1, 1).value == EXCEL_COLUMNS[0]:
            return
        for col_idx, header in enumerate(EXCEL_COLUMNS, start=1):
            cell = ws.cell(1, col_idx, header)
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            cell.border = THIN_BORDER
        ws.row_dimensions[1].height = 26
        ws.freeze_panes = "A2"

    def _upsert_row(self, ws: openpyxl.worksheet.worksheet.Worksheet, w: dict[str, Any]) -> None:
        ticket_no = w["ticket_no"]
        target_row: int | None = None
        for r in range(2, ws.max_row + 1):
            if ws.cell(r, 1).value == ticket_no:
                target_row = r
                break
        if target_row is None:
            target_row = ws.max_row + 1 if ws.cell(1, 1).value else 2

        t1 = _parse_local_dt(w.get("weight_1_time"))
        t2 = _parse_local_dt(w.get("weight_2_time") or w.get("weight_1_time"))
        unit = w.get("unit") or self.config.default_unit or "kg"
        gross_val = from_kg(float(w.get("gross_weight_kg") or 0.0), unit)
        tare_val = from_kg(float(w.get("tare_weight_kg") or 0.0), unit)
        net_val = from_kg(float(w.get("net_weight_kg") or 0.0), unit)

        is_flagged = bool(w.get("is_flagged"))
        status_label = "Flagged" if is_flagged else "OK"
        reasons_list = json.loads(w.get("flag_reasons_json") or "[]")
        reason_text = " | ".join(reasons_list)
        photo_path = w.get("weight_2_photo") or w.get("weight_1_photo") or ""

        values = [
            ticket_no,
            t2.strftime("%Y-%m-%d"),
            t1.strftime("%H:%M:%S"),
            t2.strftime("%H:%M:%S"),
            w.get("vehicle_no", ""),
            w.get("party_name", "") or "-",
            w.get("material_name", "") or "-",
            w.get("resolved_direction") or w.get("direction") or "INBOUND",
            gross_val,
            tare_val,
            net_val,
            unit,
            status_label,
            reason_text,
            photo_path,
        ]

        for col_idx, val in enumerate(values, start=1):
            cell = ws.cell(target_row, col_idx, val)
            cell.border = THIN_BORDER
            if col_idx in (9, 10, 11):
                cell.number_format = "#,##0.0" if unit != "kg" else "#,##0"
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif col_idx in (1, 2, 3, 4, 8, 12, 13):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")

            if is_flagged:
                cell.fill = FLAG_ROW_FILL
                cell.font = FLAG_FONT
            else:
                cell.fill = PatternFill(fill_type=None)
                cell.font = NORMAL_FONT
                if col_idx == 13:
                    cell.fill = OK_FILL
                    cell.font = OK_FONT

        ws.row_dimensions[target_row].height = 20

    def _rebuild_summary_sheet(
        self,
        wb: openpyxl.Workbook,
        records: list[dict[str, Any]],
        title_suffix: str = "Summary",
    ) -> None:
        if "Summary" in wb.sheetnames:
            del wb["Summary"]
        ws = wb.create_sheet(title="Summary", index=0)

        unit = self.config.default_unit or "kg"
        ws["A1"] = f"{self.config.company_name} — {title_suffix}"
        ws["A1"].font = Font(name="Calibri", size=14, bold=True, color="0F172A")
        ws["A2"] = f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Unit: {unit}"
        ws["A2"].font = Font(name="Calibri", size=10, italic=True, color="475569")

        total_trips = len(records)
        flagged_trips = sum(1 for r in records if r.get("is_flagged"))
        ok_trips = total_trips - flagged_trips
        total_gross = from_kg(sum(float(r.get("gross_weight_kg") or 0.0) for r in records), unit)
        total_tare = from_kg(sum(float(r.get("tare_weight_kg") or 0.0) for r in records), unit)
        total_net = from_kg(sum(float(r.get("net_weight_kg") or 0.0) for r in records), unit)

        kpi_headers = ["Total Trips", "OK Trips", "Flagged Trips", f"Total Gross ({unit})", f"Total Tare ({unit})", f"Total Net ({unit})"]
        kpi_values = [total_trips, ok_trips, flagged_trips, total_gross, total_tare, total_net]
        for idx, (h, v) in enumerate(zip(kpi_headers, kpi_values), start=1):
            hc = ws.cell(4, idx, h)
            hc.fill = HEADER_FILL
            hc.font = HEADER_FONT
            hc.alignment = Alignment(horizontal="center")
            hc.border = THIN_BORDER
            vc = ws.cell(5, idx, v)
            vc.font = BOLD_FONT
            vc.alignment = Alignment(horizontal="center" if idx <= 3 else "right")
            if idx > 3:
                vc.number_format = "#,##0.0" if unit != "kg" else "#,##0"
            vc.border = THIN_BORDER

        # Aggregate Daily Totals per Material and per Party
        mat_agg: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0, 0, 0, 0.0, 0.0, 0.0])
        party_agg: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0, 0, 0, 0.0, 0.0, 0.0])

        for r in records:
            dt = _parse_local_dt(r.get("weight_2_time") or r.get("created_at"))
            day = dt.strftime("%Y-%m-%d")
            mat = (r.get("material_name") or "Unspecified").strip() or "Unspecified"
            party = (r.get("party_name") or "Unspecified").strip() or "Unspecified"
            is_flag = 1 if r.get("is_flagged") else 0
            g = from_kg(float(r.get("gross_weight_kg") or 0.0), unit)
            t = from_kg(float(r.get("tare_weight_kg") or 0.0), unit)
            n = from_kg(float(r.get("net_weight_kg") or 0.0), unit)

            for bucket in (mat_agg[(day, mat)], party_agg[(day, party)]):
                bucket[0] += 1
                bucket[1] += 0 if is_flag else 1
                bucket[2] += is_flag
                bucket[3] += g
                bucket[4] += t
                bucket[5] += n

        row_ptr = 7
        row_ptr = self._write_agg_table(
            ws, row_ptr, "Daily Totals by Material", "Material", mat_agg, unit
        )
        row_ptr += 2
        self._write_agg_table(
            ws, row_ptr, "Daily Totals by Party / Supplier", "Party / Supplier", party_agg, unit
        )
        self._autofit_columns(ws, min_width=14, max_width=36)

    def _write_agg_table(
        self,
        ws: openpyxl.worksheet.worksheet.Worksheet,
        start_row: int,
        section_title: str,
        key_header: str,
        agg: dict[tuple[str, str], list[float]],
        unit: str,
    ) -> int:
        ws.cell(start_row, 1, section_title).font = Font(name="Calibri", size=12, bold=True, color="1E293B")
        hdr_row = start_row + 1
        headers = ["Date", key_header, "Trips", "OK", "Flagged", f"Gross ({unit})", f"Tare ({unit})", f"Net ({unit})"]
        for c_idx, h in enumerate(headers, start=1):
            cell = ws.cell(hdr_row, c_idx, h)
            cell.fill = SUBHEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(horizontal="center")
            cell.border = THIN_BORDER

        r_idx = hdr_row + 1
        if not agg:
            ws.cell(r_idx, 1, "No completed weighments yet.").font = NORMAL_FONT
            return r_idx + 1

        for (day, key), stats in sorted(agg.items(), key=lambda kv: (kv[0][0], kv[0][1]), reverse=True):
            row_vals = [day, key, int(stats[0]), int(stats[1]), int(stats[2]), round(stats[3], 2), round(stats[4], 2), round(stats[5], 2)]
            for c_idx, val in enumerate(row_vals, start=1):
                cell = ws.cell(r_idx, c_idx, val)
                cell.font = NORMAL_FONT
                cell.border = THIN_BORDER
                if c_idx >= 6:
                    cell.number_format = "#,##0.0" if unit != "kg" else "#,##0"
                    cell.alignment = Alignment(horizontal="right")
                elif c_idx in (1, 3, 4, 5):
                    cell.alignment = Alignment(horizontal="center")
            r_idx += 1
        return r_idx

    @staticmethod
    def _autofit_columns(ws: openpyxl.worksheet.worksheet.Worksheet, min_width: int = 12, max_width: int = 42) -> None:
        for col_cells in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col_cells[0].column)
            for cell in col_cells:
                val = str(cell.value or "")
                if len(val) > max_len:
                    max_len = len(val)
            ws.column_dimensions[col_letter].width = max(min_width, min(max_width, max_len + 4))


class ExcelSyncWorker:
    """Background queue worker that flushes completed weighments to Excel without blocking UI."""

    def __init__(
        self,
        exporter: ExcelExporter,
        interval_sec: float = 5.0,
        on_sync_result: Callable[[ExcelSyncResult], None] | None = None,
    ) -> None:
        self.exporter = exporter
        self.interval_sec = max(2.0, float(interval_sec))
        self.on_sync_result = on_sync_result
        self._trigger_queue: queue.Queue[str] = queue.Queue()
        self._running = False
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, name="ExcelSyncThread", daemon=True)
        self._thread.start()
        self.trigger_sync()

    def stop(self) -> None:
        self._running = False
        self._trigger_queue.put("STOP")
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)

    def trigger_sync(self) -> None:
        self._trigger_queue.put("SYNC")

    def _run(self) -> None:
        while self._running:
            try:
                msg = self._trigger_queue.get(timeout=self.interval_sec)
                if msg == "STOP":
                    break
            except queue.Empty:
                pass

            if not self._running:
                break

            try:
                result = self.exporter.sync_pending()
                if (result.synced_count > 0 or result.pending_count > 0 or result.error_message) and self.on_sync_result:
                    self.on_sync_result(result)
            except Exception:
                logger.exception("Unhandled error in ExcelSyncWorker")

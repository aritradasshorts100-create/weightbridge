"""Filtered weighment report exporter for Excel and PDF summaries."""

from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet

from weighbridge.config import AppConfig
from weighbridge.excel.exporter import (
    EXCEL_COLUMNS,
    FLAG_FONT,
    FLAG_ROW_FILL,
    HEADER_FILL,
    HEADER_FONT,
    NORMAL_FONT,
    OK_FILL,
    OK_FONT,
    THIN_BORDER,
    _parse_local_dt,
)
from weighbridge.parsers.base import from_kg


def export_filtered_to_excel(
    records: list[dict[str, Any]],
    config: AppConfig,
    output_path: Path,
) -> Path:
    """Export any filtered list of weighments into a clean standalone Excel report."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".xlsx.tmp")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Filtered Report"
    for col_idx, header in enumerate(EXCEL_COLUMNS, start=1):
        cell = ws.cell(1, col_idx, header)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = THIN_BORDER
    ws.freeze_panes = "A2"

    for row_idx, w in enumerate(records, start=2):
        unit = w.get("unit") or config.default_unit or "kg"
        t1 = _parse_local_dt(w.get("weight_1_time"))
        t2 = _parse_local_dt(w.get("weight_2_time") or w.get("weight_1_time"))
        is_flagged = bool(w.get("is_flagged"))
        reasons = " | ".join(json.loads(w.get("flag_reasons_json") or "[]"))
        vals = [
            w.get("ticket_no", ""),
            t2.strftime("%Y-%m-%d"),
            t1.strftime("%H:%M:%S"),
            t2.strftime("%H:%M:%S"),
            w.get("vehicle_no", ""),
            w.get("party_name", "") or "-",
            w.get("material_name", "") or "-",
            w.get("resolved_direction") or w.get("direction") or "-",
            from_kg(float(w.get("gross_weight_kg") or 0.0), unit),
            from_kg(float(w.get("tare_weight_kg") or 0.0), unit),
            from_kg(float(w.get("net_weight_kg") or 0.0), unit),
            unit,
            "Flagged" if is_flagged else "OK",
            reasons,
            w.get("weight_2_photo") or w.get("weight_1_photo") or "",
        ]
        for col_idx, val in enumerate(vals, start=1):
            c = ws.cell(row_idx, col_idx, val)
            c.border = THIN_BORDER
            if is_flagged:
                c.fill = FLAG_ROW_FILL
                c.font = FLAG_FONT
            else:
                c.font = NORMAL_FONT
                if col_idx == 13:
                    c.fill = OK_FILL
                    c.font = OK_FONT

    for col in ws.columns:
        col_letter = openpyxl.utils.get_column_letter(col[0].column)
        max_len = max((len(str(cell.value or "")) for cell in col), default=10)
        ws.column_dimensions[col_letter].width = max(12, min(42, max_len + 4))

    wb.save(tmp_path)
    os.replace(tmp_path, output_path)
    return output_path


def export_filtered_to_pdf(
    records: list[dict[str, Any]],
    config: AppConfig,
    output_path: Path,
    title: str = "Weighment Summary Report",
) -> Path:
    """Export filtered weighment records into a landscape A4 PDF summary table."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".pdf.tmp")

    doc = SimpleDocTemplate(
        str(tmp_path),
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=12 * mm,
        bottomMargin=12 * mm,
    )
    styles = getSampleStyleSheet()
    elements = [
        Paragraph(f"<b>{config.company_name}</b> — {title}", styles["Title"]),
        Paragraph(
            f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Records: {len(records)}",
            styles["Normal"],
        ),
        Spacer(1, 6 * mm),
    ]

    unit = config.default_unit or "kg"
    data = [[
        "Ticket No", "Date", "Vehicle", "Party/Supplier", "Material",
        "Dir", f"Gross ({unit})", f"Tare ({unit})", f"Net ({unit})", "Status",
    ]]
    row_styles: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("ALIGN", (6, 1), (8, -1), "RIGHT"),
    ]

    for idx, w in enumerate(records, start=1):
        t2 = _parse_local_dt(w.get("weight_2_time") or w.get("created_at"))
        is_flagged = bool(w.get("is_flagged"))
        data.append([
            w.get("ticket_no", ""),
            t2.strftime("%Y-%m-%d %H:%M"),
            w.get("vehicle_no", ""),
            (w.get("party_name") or "-")[:22],
            (w.get("material_name") or "-")[:20],
            (w.get("resolved_direction") or w.get("direction") or "-")[:8],
            f"{from_kg(float(w.get('gross_weight_kg') or 0.0), unit):,.1f}",
            f"{from_kg(float(w.get('tare_weight_kg') or 0.0), unit):,.1f}",
            f"{from_kg(float(w.get('net_weight_kg') or 0.0), unit):,.1f}",
            "FLAGGED" if is_flagged else "OK",
        ])
        if is_flagged:
            row_styles.append(("BACKGROUND", (0, idx), (-1, idx), colors.HexColor("#FEE2E2")))
            row_styles.append(("TEXTCOLOR", (0, idx), (-1, idx), colors.HexColor("#991B1B")))

    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle(row_styles))
    elements.append(table)
    doc.build(elements)
    os.replace(tmp_path, output_path)
    return output_path

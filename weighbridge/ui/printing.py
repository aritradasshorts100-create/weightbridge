"""One-click Qt printer and PDF viewer helper for weighment slips."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QMessageBox, QWidget

from weighbridge.config import AppConfig
from weighbridge.parsers.base import from_kg
from weighbridge.reports.slip_pdf import _fmt_dt

logger = logging.getLogger("weighbridge.ui.printing")


def build_slip_html(weighment: dict[str, Any], config: AppConfig) -> str:
    unit = weighment.get("unit") or config.default_unit or "kg"
    gross = from_kg(float(weighment.get("gross_weight_kg") or 0.0), unit)
    tare = from_kg(float(weighment.get("tare_weight_kg") or 0.0), unit)
    net = from_kg(float(weighment.get("net_weight_kg") or 0.0), unit)
    is_flagged = bool(weighment.get("is_flagged"))
    reasons = json.loads(weighment.get("flag_reasons_json") or "[]")
    status_color = "#DC2626" if is_flagged else "#16A34A"
    status_text = "FLAGGED" if is_flagged else "OK"
    reasons_html = (
        f"<div style='margin-top:10px;padding:8px;border:1px solid #DC2626;background:#FEF2F2;color:#991B1B;'>"
        f"<b>ANOMALIES:</b> {' | '.join(reasons)}</div>"
        if is_flagged and reasons
        else ""
    )

    return f"""
    <html><body style="font-family:Segoe UI,Arial,sans-serif;color:#0F172A;">
      <div style="border:2px solid #1E293B;padding:16px;">
        <div style="background:#0F172A;color:#FFFFFF;padding:12px;">
          <h2 style="margin:0;">{config.company_name}</h2>
          <div style="font-size:11px;">{config.company_address} | Tel: {config.company_phone}</div>
          <div style="font-size:11px;">{config.weighbridge_name}</div>
        </div>
        <h3 style="margin-top:14px;">WEIGHMENT SLIP #{weighment.get('ticket_no', '')}
          <span style="float:right;color:{status_color};">[{status_text}]</span>
        </h3>
        <table width="100%" cellspacing="6" style="font-size:12px;border-top:1px solid #CBD5E1;padding-top:8px;">
          <tr><td><b>Vehicle No:</b> {weighment.get('vehicle_no', '-')}</td><td><b>Direction:</b> {weighment.get('resolved_direction', '-')}</td></tr>
          <tr><td><b>Party/Supplier:</b> {weighment.get('party_name') or '-'}</td><td><b>Time In:</b> {_fmt_dt(weighment.get('weight_1_time'))}</td></tr>
          <tr><td><b>Material:</b> {weighment.get('material_name') or '-'}</td><td><b>Time Out:</b> {_fmt_dt(weighment.get('weight_2_time'))}</td></tr>
          <tr><td><b>Operator:</b> {weighment.get('operator_username') or 'system'}</td><td><b>Source:</b> {weighment.get('weight_1_source','AUTO')} / {weighment.get('weight_2_source','AUTO')}</td></tr>
        </table>
        <table width="100%" cellspacing="0" cellpadding="10" style="margin-top:12px;border:1px solid #94A3B8;background:#F8FAFC;text-align:center;">
          <tr>
            <td style="border-right:1px solid #CBD5E1;"><div><b>GROSS</b></div><div style="font-size:20px;font-weight:bold;">{gross:,.1f} {unit}</div></td>
            <td style="border-right:1px solid #CBD5E1;"><div><b>TARE</b></div><div style="font-size:20px;font-weight:bold;">{tare:,.1f} {unit}</div></td>
            <td><div><b>NET WEIGHT</b></div><div style="font-size:22px;font-weight:bold;color:#0F766E;">{net:,.1f} {unit}</div></td>
          </tr>
        </table>
        {reasons_html}
        <table width="100%" style="margin-top:36px;font-size:11px;">
          <tr><td>______________________<br/>Driver Signature</td><td align="right">______________________<br/>Authorized Signatory</td></tr>
        </table>
      </div>
    </body></html>
    """


def print_weighment_slip_dialog(parent: QWidget, weighment: dict[str, Any], config: AppConfig) -> bool:
    """Open native Windows/Qt print dialog and print the slip directly without needing Acrobat."""
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    dialog = QPrintDialog(printer, parent)
    dialog.setWindowTitle(f"Print Weighment Slip - {weighment.get('ticket_no', '')}")
    if dialog.exec() != QPrintDialog.DialogCode.Accepted:
        return False
    doc = QTextDocument()
    doc.setHtml(build_slip_html(weighment, config))
    doc.print_(printer)
    return True


def open_file_externally(parent: QWidget, path: Path) -> None:
    if not path.exists():
        QMessageBox.warning(parent, "File Missing", f"File not found:\n{path}")
        return
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

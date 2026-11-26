"""Printable PDF weighment slip generation and one-click Windows printing."""

from __future__ import annotations

from datetime import datetime
import json
import logging
import os
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from weighbridge.config import AppConfig
from weighbridge.parsers.base import from_kg

logger = logging.getLogger("weighbridge.reports")


def _fmt_dt(iso_str: str | None) -> str:
    if not iso_str:
        return "-"
    try:
        dt = datetime.fromisoformat(iso_str)
        local_dt = dt.astimezone() if dt.tzinfo else dt
        return local_dt.strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        return iso_str


def generate_weighment_slip_pdf(
    weighment: dict[str, Any],
    config: AppConfig,
    output_path: Path,
) -> Path:
    """Create a clean, industrial, printable PDF weighment slip."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = output_path.with_suffix(".pdf.tmp")

    width, height = A4
    c = canvas.Canvas(str(tmp_path), pagesize=A4)
    c.setTitle(f"Weighment Slip - {weighment.get('ticket_no', '')}")

    margin = 16 * mm
    card_w = width - 2 * margin
    top = height - margin

    # Outer slip frame
    c.setStrokeColor(colors.HexColor("#1E293B"))
    c.setLineWidth(1.5)
    c.rect(margin, height - 215 * mm, card_w, 200 * mm)

    # Header band
    header_h = 26 * mm
    c.setFillColor(colors.HexColor("#0F172A"))
    c.rect(margin, top - header_h, card_w, header_h, fill=1, stroke=0)

    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(margin + 8 * mm, top - 9.5 * mm, config.company_name)
    c.setFont("Helvetica", 9.5)
    c.drawString(margin + 8 * mm, top - 15 * mm, f"{config.company_address} | Tel: {config.company_phone}")
    gst_line = f"Weighbridge: {config.weighbridge_name}" + (f" | GSTIN: {config.company_gstin}" if config.company_gstin else "")
    c.drawString(margin + 8 * mm, top - 20.5 * mm, gst_line)

    # Slip Title & Status Pill
    y = top - header_h - 10 * mm
    is_flagged = bool(weighment.get("is_flagged"))
    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 14)
    c.drawString(margin + 8 * mm, y, f"WEIGHMENT SLIP   #{weighment.get('ticket_no', '')}")

    badge_w = 42 * mm
    badge_h = 8 * mm
    badge_x = margin + card_w - badge_w - 8 * mm
    c.setFillColor(colors.HexColor("#DC2626" if is_flagged else "#16A34A"))
    c.roundRect(badge_x, y - 2 * mm, badge_w, badge_h, 2 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 10)
    c.drawCentredString(badge_x + badge_w / 2, y + 0.7 * mm, "STATUS: FLAGGED" if is_flagged else "STATUS: OK")

    # Metadata Grid
    y -= 10 * mm
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.setLineWidth(0.75)
    c.line(margin + 6 * mm, y + 4 * mm, margin + card_w - 6 * mm, y + 4 * mm)

    left_x = margin + 8 * mm
    right_x = margin + card_w / 2 + 4 * mm
    rows = [
        ("Vehicle Number:", str(weighment.get("vehicle_no", "-")), "Direction:", str(weighment.get("resolved_direction") or weighment.get("direction") or "-")),
        ("Party / Supplier:", str(weighment.get("party_name") or "-"), "Time In (W1):", _fmt_dt(weighment.get("weight_1_time"))),
        ("Material:", str(weighment.get("material_name") or "-"), "Time Out (W2):", _fmt_dt(weighment.get("weight_2_time"))),
        ("Operator:", str(weighment.get("operator_username") or "system"), "Capture Mode:", f"{weighment.get('weight_1_source', 'AUTO')} / {weighment.get('weight_2_source', 'AUTO')}"),
    ]

    for lbl1, val1, lbl2, val2 in rows:
        c.setFillColor(colors.HexColor("#475569"))
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(left_x, y, lbl1)
        c.drawString(right_x, y, lbl2)
        c.setFillColor(colors.HexColor("#0F172A"))
        c.setFont("Helvetica-Bold" if lbl1.startswith("Vehicle") else "Helvetica", 10.5 if lbl1.startswith("Vehicle") else 9.5)
        c.drawString(left_x + 34 * mm, y, val1[:32])
        c.setFont("Helvetica", 9.5)
        c.drawString(right_x + 30 * mm, y, val2[:32])
        y -= 7.5 * mm

    # Weight Summary Box
    y -= 4 * mm
    box_h = 34 * mm
    box_w = card_w - 16 * mm
    c.setFillColor(colors.HexColor("#F8FAFC"))
    c.setStrokeColor(colors.HexColor("#94A3B8"))
    c.rect(left_x, y - box_h + 6 * mm, box_w, box_h, fill=1, stroke=1)

    unit = weighment.get("unit") or config.default_unit or "kg"
    gross = from_kg(float(weighment.get("gross_weight_kg") or 0.0), unit)
    tare = from_kg(float(weighment.get("tare_weight_kg") or 0.0), unit)
    net = from_kg(float(weighment.get("net_weight_kg") or 0.0), unit)
    fmt = "{:,.1f} {}" if unit != "kg" else "{:,.0f} {}"

    col_w = box_w / 3.0
    cards = [
        ("GROSS WEIGHT", fmt.format(gross, unit), "#1E293B"),
        ("TARE WEIGHT" + (" (Stored)" if weighment.get("used_stored_tare") else ""), fmt.format(tare, unit), "#334155"),
        ("NET WEIGHT", fmt.format(net, unit), "#0F766E" if not is_flagged else "#B91C1C"),
    ]
    for i, (title, val_str, col_hex) in enumerate(cards):
        cx = left_x + i * col_w
        if i > 0:
            c.setStrokeColor(colors.HexColor("#CBD5E1"))
            c.line(cx, y - box_h + 8 * mm, cx, y + 4 * mm)
        c.setFillColor(colors.HexColor("#64748B"))
        c.setFont("Helvetica-Bold", 9)
        c.drawCentredString(cx + col_w / 2, y - 2 * mm, title)
        c.setFillColor(colors.HexColor(col_hex))
        c.setFont("Helvetica-Bold", 18)
        c.drawCentredString(cx + col_w / 2, y - 15 * mm, val_str)
        if unit != "kg":
            kg_map = [weighment.get("gross_weight_kg") or 0, weighment.get("tare_weight_kg") or 0, weighment.get("net_weight_kg") or 0]
            c.setFillColor(colors.HexColor("#64748B"))
            c.setFont("Helvetica", 8)
            c.drawCentredString(cx + col_w / 2, y - 22 * mm, f"({float(kg_map[i]):,.0f} kg)")

    y = y - box_h - 2 * mm

    # Flag Warning Box (if flagged)
    if is_flagged:
        reasons = json.loads(weighment.get("flag_reasons_json") or "[]")
        warn_h = min(30 * mm, (8 + 5 * max(1, len(reasons))) * mm)
        c.setFillColor(colors.HexColor("#FEF2F2"))
        c.setStrokeColor(colors.HexColor("#DC2626"))
        c.rect(left_x, y - warn_h + 6 * mm, box_w, warn_h, fill=1, stroke=1)
        c.setFillColor(colors.HexColor("#991B1B"))
        c.setFont("Helvetica-Bold", 9.5)
        c.drawString(left_x + 4 * mm, y, "ANOMALY / FRAUD FLAGS DETECTED:")
        c.setFont("Helvetica", 8.5)
        ry = y - 5 * mm
        for reason in reasons[:4]:
            c.drawString(left_x + 4 * mm, ry, f"- {reason[:95]}")
            ry -= 4.5 * mm
        y = y - warn_h - 2 * mm

    # Optional Gate Camera Photo Thumbnail
    photo = weighment.get("weight_2_photo") or weighment.get("weight_1_photo") or ""
    if photo and Path(photo).exists():
        try:
            img_h = 34 * mm
            img_w = 60 * mm
            c.drawImage(str(photo), left_x, y - img_h + 4 * mm, width=img_w, height=img_h, preserveAspectRatio=True)
            c.setFillColor(colors.HexColor("#475569"))
            c.setFont("Helvetica", 8)
            c.drawString(left_x + img_w + 5 * mm, y - 4 * mm, f"Gate Photo: {Path(photo).name}")
            if weighment.get("manual_reason"):
                c.drawString(left_x + img_w + 5 * mm, y - 10 * mm, f"Note: {str(weighment['manual_reason'])[:60]}")
        except Exception as exc:
            logger.warning("Could not embed slip photo %s: %s", photo, exc)

    # Signature Footer
    sig_y = height - 205 * mm
    c.setStrokeColor(colors.HexColor("#64748B"))
    c.line(left_x, sig_y + 6 * mm, left_x + 50 * mm, sig_y + 6 * mm)
    c.line(margin + card_w - 58 * mm, sig_y + 6 * mm, margin + card_w - 8 * mm, sig_y + 6 * mm)
    c.setFillColor(colors.HexColor("#334155"))
    c.setFont("Helvetica", 8.5)
    c.drawString(left_x, sig_y + 1.5 * mm, "Driver Signature")
    c.drawString(margin + card_w - 58 * mm, sig_y + 1.5 * mm, "Authorized Weighbridge Signatory")
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica", 7.5)
    c.drawCentredString(
        width / 2,
        sig_y - 4 * mm,
        f"Printed: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | WeighBridge Auto Logger",
    )

    c.showPage()
    c.save()
    os.replace(tmp_path, output_path)
    return output_path


def print_pdf_file_windows(pdf_path: Path) -> tuple[bool, str]:
    """Attempt one-click OS print of a PDF file on Windows."""
    if not pdf_path.exists():
        return False, f"PDF not found: {pdf_path}"
    if hasattr(os, "startfile"):
        try:
            os.startfile(str(pdf_path), "print")  # type: ignore[attr-defined]
            return True, f"Sent {pdf_path.name} to default Windows printer."
        except OSError as exc:
            return False, str(exc)
    return False, "OS direct PDF print is only available on Windows."

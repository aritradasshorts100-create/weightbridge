"""Flagged Records anomaly review page."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from weighbridge.auth.security import Permission
from weighbridge.parsers.base import from_kg
from weighbridge.services.app_controller import AppController


class FlaggedPage(QWidget):
    """Review queue for inspecting, approving, or rejecting flagged anomalies."""

    def __init__(self, controller: AppController, parent=None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._selected_record: dict[str, Any] | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        hdr = QHBoxLayout()
        title = QLabel("Flagged Records & Anomaly Review")
        title.setObjectName("PageTitle")
        self.filter_combo = QComboBox()
        self.filter_combo.addItems(["PENDING", "APPROVED", "REJECTED", "ALL"])
        self.filter_combo.currentTextChanged.connect(self.refresh)
        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh)
        hdr.addWidget(title)
        hdr.addStretch(1)
        hdr.addWidget(QLabel("Review Status:"))
        hdr.addWidget(self.filter_combo)
        hdr.addWidget(refresh_btn)
        layout.addLayout(hdr)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter, 1)

        # Table card
        t_card = QFrame()
        t_card.setObjectName("Card")
        t_lay = QVBoxLayout(t_card)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Ticket No", "Vehicle No", "Gross", "Tare", "Net", "Review", "Flag Reasons"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.currentCellChanged.connect(self._on_row_selected)
        t_lay.addWidget(self.table)
        splitter.addWidget(t_card)

        # Detail & Decision pane
        d_card = QFrame()
        d_card.setObjectName("Card")
        d_lay = QVBoxLayout(d_card)
        d_lay.setContentsMargins(16, 14, 16, 14)
        d_lay.setSpacing(10)

        d_title = QLabel("ANOMALY DETAILS & AUDIT DECISION")
        d_title.setObjectName("SectionTitle")
        d_lay.addWidget(d_title)

        self.detail_box = QTextEdit()
        self.detail_box.setReadOnly(True)
        d_lay.addWidget(self.detail_box, 1)

        self.photo_lbl = QLabel("No photo attached")
        self.photo_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.photo_lbl.setMinimumHeight(140)
        self.photo_lbl.setStyleSheet("background:#0F172A;color:#94A3B8;border-radius:6px;")
        d_lay.addWidget(self.photo_lbl)

        d_lay.addWidget(QLabel("Review Note (Required for Approve / Reject):"))
        self.note_edit = QLineEdit()
        self.note_edit.setPlaceholderText("e.g. Verified physical load sheet & driver gate pass")
        d_lay.addWidget(self.note_edit)

        btn_row = QHBoxLayout()
        self.approve_btn = QPushButton("Approve Anomaly")
        self.approve_btn.setObjectName("SuccessBtn")
        self.approve_btn.clicked.connect(lambda: self._decide("APPROVED"))
        self.reject_btn = QPushButton("Reject / Escalate")
        self.reject_btn.setObjectName("DangerBtn")
        self.reject_btn.clicked.connect(lambda: self._decide("REJECTED"))
        btn_row.addWidget(self.approve_btn)
        btn_row.addWidget(self.reject_btn)
        d_lay.addLayout(btn_row)

        splitter.addWidget(d_card)
        splitter.setSizes([760, 400])

    def update_permissions(self) -> None:
        user = self.controller.current_user
        can_review = bool(user and user.has_permission(Permission.REVIEW_FLAGGED))
        self.approve_btn.setEnabled(can_review)
        self.reject_btn.setEnabled(can_review)
        self.note_edit.setEnabled(can_review)

    def refresh(self) -> None:
        flt = self.filter_combo.currentText()
        rows = self.controller.weighment_repo.list_flagged_weighments(
            None if flt == "ALL" else flt
        )
        unit = self.controller.config.default_unit
        fmt = "{:,.1f}" if unit != "kg" else "{:,.0f}"
        self.table.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            reasons = " | ".join(json.loads(row.get("flag_reasons_json") or "[]"))
            g = from_kg(float(row.get("gross_weight_kg") or 0), unit)
            t = from_kg(float(row.get("tare_weight_kg") or 0), unit)
            n = from_kg(float(row.get("net_weight_kg") or 0), unit)
            vals = [
                row["ticket_no"],
                row["vehicle_no"],
                f"{fmt.format(g)} {unit}",
                f"{fmt.format(t)} {unit}",
                f"{fmt.format(n)} {unit}",
                row.get("flag_review_status", "PENDING"),
                reasons,
            ]
            for c_idx, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setData(Qt.ItemDataRole.UserRole, row)
                if row.get("flag_review_status") == "PENDING":
                    item.setBackground(QColor("#FEE2E2"))
                    item.setForeground(QColor("#991B1B"))
                elif row.get("flag_review_status") == "APPROVED":
                    item.setBackground(QColor("#DCFCE7"))
                    item.setForeground(QColor("#166534"))
                self.table.setItem(r_idx, c_idx, item)
        if rows:
            self.table.selectRow(0)
            self._show_record(rows[0])
        else:
            self._selected_record = None
            self.detail_box.setPlainText("No flagged records match the selected filter.")
            self.photo_lbl.setPixmap(QPixmap())
            self.photo_lbl.setText("No photo attached")

    def _on_row_selected(self, row_idx: int, *_args) -> None:
        if row_idx < 0:
            return
        item = self.table.item(row_idx, 0)
        if item:
            self._show_record(item.data(Qt.ItemDataRole.UserRole))

    def _show_record(self, rec: dict[str, Any]) -> None:
        self._selected_record = rec
        reasons = json.loads(rec.get("flag_reasons_json") or "[]")
        lines = [
            f"Ticket No: {rec['ticket_no']}",
            f"Vehicle No: {rec['vehicle_no']}",
            f"Party: {rec.get('party_name') or '-'} | Material: {rec.get('material_name') or '-'}",
            f"Direction: {rec.get('resolved_direction', '-')}",
            f"Gross: {rec.get('gross_weight_kg', 0):,.1f} kg | Tare: {rec.get('tare_weight_kg', 0):,.1f} kg | Net: {rec.get('net_weight_kg', 0):,.1f} kg",
            f"Time In: {rec.get('weight_1_time')} ({rec.get('weight_1_source')})",
            f"Time Out: {rec.get('weight_2_time')} ({rec.get('weight_2_source')})",
            f"Review Status: {rec.get('flag_review_status')} ({rec.get('flag_reviewed_by') or '-'})",
            f"Review Note: {rec.get('flag_review_note') or '-'}",
            "",
            "Flagged Reasons:",
        ] + [f"  - {r}" for r in reasons]
        self.detail_box.setPlainText("\n".join(lines))

        photo = rec.get("weight_2_photo") or rec.get("weight_1_photo") or ""
        if photo and Path(photo).exists():
            pix = QPixmap(photo)
            if not pix.isNull():
                self.photo_lbl.setPixmap(
                    pix.scaled(360, 140, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                )
                return
        self.photo_lbl.setPixmap(QPixmap())
        self.photo_lbl.setText("No gate photo on disk")

    def _decide(self, decision: str) -> None:
        if not self._selected_record:
            return
        if not self.controller.current_user:
            return
        note = self.note_edit.text().strip()
        if not note:
            QMessageBox.warning(self, "Review Note Required", "Please enter a review note before submitting.")
            return
        try:
            self.controller.weighment_repo.review_flagged_record(
                weighment_id=int(self._selected_record["id"]),
                decision=decision,
                note=note,
                actor=self.controller.current_user,
            )
            self.note_edit.clear()
            self.refresh()
        except Exception as exc:
            QMessageBox.critical(self, "Review Error", str(exc))

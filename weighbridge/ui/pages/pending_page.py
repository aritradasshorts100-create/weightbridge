"""Pending Trucks (waiting for 2nd weighment) page."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from weighbridge.auth.security import Permission
from weighbridge.parsers.base import from_kg
from weighbridge.services.app_controller import AppController


class PendingPage(QWidget):
    """Displays open first-weighment trips with stale-age highlighting."""

    select_for_second_weighment = Signal(str)

    def __init__(self, controller: AppController, parent=None) -> None:
        super().__init__(parent)
        self.controller = controller

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        hdr = QHBoxLayout()
        title = QLabel("Pending Trucks (Waiting for 2nd Weighment)")
        title.setObjectName("PageTitle")
        self.refresh_btn = QPushButton("Refresh")
        self.refresh_btn.clicked.connect(self.refresh)
        self.load_btn = QPushButton("Load Selected on Live Scale")
        self.load_btn.setObjectName("PrimaryBtn")
        self.load_btn.clicked.connect(self._load_selected)
        self.cancel_btn = QPushButton("Cancel Open Trip (Admin)")
        self.cancel_btn.setObjectName("DangerBtn")
        self.cancel_btn.clicked.connect(self._cancel_selected)

        hdr.addWidget(title)
        hdr.addStretch(1)
        hdr.addWidget(self.refresh_btn)
        hdr.addWidget(self.load_btn)
        hdr.addWidget(self.cancel_btn)
        layout.addLayout(hdr)

        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["Ticket No", "Vehicle No", "Weight 1", "Time In", "Age (hrs)", "Direction", "Party", "Material"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        c_lay.addWidget(self.table)
        layout.addWidget(card, 1)

    def update_permissions(self) -> None:
        user = self.controller.current_user
        can_del = bool(user and user.has_permission(Permission.DELETE_RECORD))
        self.cancel_btn.setEnabled(can_del)

    def refresh(self) -> None:
        rows = self.controller.weighment_repo.list_open_weighments()
        unit = self.controller.config.default_unit
        stale_hrs = float(self.controller.config.stale_pending_hours)
        now = datetime.now().astimezone()

        self.table.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            w1 = from_kg(float(row["weight_1_kg"]), unit)
            try:
                t1 = datetime.fromisoformat(row["weight_1_time"])
                t1_local = t1.astimezone() if t1.tzinfo else t1
                age_hrs = max(0.0, (now - t1_local).total_seconds() / 3600.0)
                t1_str = t1_local.strftime("%Y-%m-%d %H:%M:%S")
            except Exception:
                age_hrs = 0.0
                t1_str = str(row["weight_1_time"])

            is_stale = age_hrs > stale_hrs
            vals = [
                row["ticket_no"],
                row["vehicle_no"],
                f"{w1:,.1f} {unit}" if unit != "kg" else f"{w1:,.0f} kg",
                t1_str,
                f"{age_hrs:.1f} hrs" + (" (STALE)" if is_stale else ""),
                row.get("direction") or "AUTO",
                row.get("party_name") or "-",
                row.get("material_name") or "-",
            ]
            for c_idx, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setData(Qt.ItemDataRole.UserRole, row)
                if is_stale:
                    item.setBackground(QColor("#FEE2E2"))
                    item.setForeground(QColor("#991B1B"))
                self.table.setItem(r_idx, c_idx, item)

    def _selected_row(self) -> dict[str, Any] | None:
        idx = self.table.currentRow()
        if idx < 0:
            return None
        item = self.table.item(idx, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _load_selected(self) -> None:
        row = self._selected_row()
        if not row:
            QMessageBox.information(self, "Select Trip", "Please select a pending truck first.")
            return
        self.select_for_second_weighment.emit(row["vehicle_no"])

    def _cancel_selected(self) -> None:
        row = self._selected_row()
        if not row:
            QMessageBox.information(self, "Select Trip", "Please select a pending trip to cancel.")
            return
        if not self.controller.current_user:
            return
        reason, ok = QInputDialog.getText(
            self,
            "Cancel Pending Weighment",
            f"Enter mandatory reason to cancel {row['ticket_no']} ({row['vehicle_no']}):",
        )
        if not ok or not reason.strip():
            return
        try:
            self.controller.engine.cancel_open_weighment(int(row["id"]), reason.strip(), self.controller.current_user)
            self.refresh()
        except Exception as exc:
            QMessageBox.critical(self, "Cancel Failed", str(exc))

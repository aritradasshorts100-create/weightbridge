"""Reports & History page with filters, Excel/PDF exports, slip printing, and Admin edits."""

from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from weighbridge.auth.security import Permission
from weighbridge.parsers.base import from_kg
from weighbridge.reports import export_filtered_to_excel, export_filtered_to_pdf
from weighbridge.services.app_controller import AppController
from weighbridge.ui.printing import open_file_externally, print_weighment_slip_dialog


class AdminEditDialog(QDialog):
    """Admin-only finalized weighment edit dialog requiring an audit reason (Rule #8)."""

    def __init__(self, rec: dict[str, Any], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Admin Edit Weighment — {rec['ticket_no']}")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        warn = QLabel(
            "Editing a finalized record creates a tamper-proof audit entry, "
            "flags the record under Rule #8, and re-syncs Excel."
        )
        warn.setWordWrap(True)
        warn.setStyleSheet("background:#FEE2E2;color:#991B1B;padding:10px;border-radius:6px;font-weight:600;")
        layout.addWidget(warn)

        form = QFormLayout()
        self.vehicle_edit = QLineEdit(str(rec.get("vehicle_no", "")))
        self.party_edit = QLineEdit(str(rec.get("party_name", "")))
        self.material_edit = QLineEdit(str(rec.get("material_name", "")))
        self.dir_combo = QComboBox()
        self.dir_combo.addItems(["INBOUND", "OUTBOUND", "AUTO"])
        self.dir_combo.setCurrentText(str(rec.get("resolved_direction") or rec.get("direction") or "AUTO"))

        self.gross_spin = QDoubleSpinBox()
        self.gross_spin.setRange(0.0, 200000.0)
        self.gross_spin.setSuffix(" kg")
        self.gross_spin.setValue(float(rec.get("gross_weight_kg") or 0.0))

        self.tare_spin = QDoubleSpinBox()
        self.tare_spin.setRange(0.0, 200000.0)
        self.tare_spin.setSuffix(" kg")
        self.tare_spin.setValue(float(rec.get("tare_weight_kg") or 0.0))

        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("Mandatory edit reason (required for audit log)")

        form.addRow("Vehicle No:", self.vehicle_edit)
        form.addRow("Party / Supplier:", self.party_edit)
        form.addRow("Material:", self.material_edit)
        form.addRow("Direction:", self.dir_combo)
        form.addRow("Gross Weight (kg):", self.gross_spin)
        form.addRow("Tare Weight (kg):", self.tare_spin)
        form.addRow("Audit Reason *:", self.reason_edit)
        layout.addLayout(form)

        btns = QHBoxLayout()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Save Audited Edit")
        save_btn.setObjectName("DangerBtn")
        save_btn.clicked.connect(self._validate)
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn, 1)
        layout.addLayout(btns)

    def _validate(self) -> None:
        if not self.reason_edit.text().strip():
            QMessageBox.warning(self, "Reason Required", "You must provide a reason for editing this record.")
            return
        self.accept()


class ReportsPage(QWidget):
    """Filterable history, daily/monthly/entity reports, Excel/PDF exports, and Admin edits."""

    def __init__(self, controller: AppController, parent=None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._records: list[dict[str, Any]] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)

        hdr = QHBoxLayout()
        title = QLabel("Reports, History & Exports")
        title.setObjectName("PageTitle")
        hdr.addWidget(title)
        hdr.addStretch(1)

        self.today_btn = QPushButton("Today")
        self.today_btn.clicked.connect(self._set_today)
        self.month_btn = QPushButton("This Month")
        self.month_btn.clicked.connect(self._set_month)
        self.export_xlsx_btn = QPushButton("Export Excel")
        self.export_xlsx_btn.setObjectName("SuccessBtn")
        self.export_xlsx_btn.clicked.connect(self._export_excel)
        self.export_pdf_btn = QPushButton("Export PDF Report")
        self.export_pdf_btn.setObjectName("DarkBtn")
        self.export_pdf_btn.clicked.connect(self._export_pdf)

        hdr.addWidget(self.today_btn)
        hdr.addWidget(self.month_btn)
        hdr.addWidget(self.export_xlsx_btn)
        hdr.addWidget(self.export_pdf_btn)
        layout.addLayout(hdr)

        # Filter bar
        flt_card = QFrame()
        flt_card.setObjectName("Card")
        flt_lay = QHBoxLayout(flt_card)
        flt_lay.setContentsMargins(12, 10, 12, 10)
        flt_lay.setSpacing(8)

        today = date.today()
        self.start_date = QDateEdit(QDate(today.year, today.month, 1))
        self.start_date.setCalendarPopup(True)
        self.start_date.setDisplayFormat("yyyy-MM-dd")
        self.end_date = QDateEdit(QDate(today.year, today.month, today.day))
        self.end_date.setCalendarPopup(True)
        self.end_date.setDisplayFormat("yyyy-MM-dd")

        self.vehicle_flt = QLineEdit()
        self.vehicle_flt.setPlaceholderText("Vehicle No")
        self.party_flt = QLineEdit()
        self.party_flt.setPlaceholderText("Party/Supplier")
        self.material_flt = QLineEdit()
        self.material_flt.setPlaceholderText("Material")

        self.status_flt = QComboBox()
        self.status_flt.addItems(["COMPLETED", "ALL", "OPEN", "CANCELLED"])
        self.flagged_only = QCheckBox("Flagged Only")

        apply_btn = QPushButton("Apply Filter")
        apply_btn.setObjectName("PrimaryBtn")
        apply_btn.clicked.connect(self.refresh)

        flt_lay.addWidget(QLabel("From:"))
        flt_lay.addWidget(self.start_date)
        flt_lay.addWidget(QLabel("To:"))
        flt_lay.addWidget(self.end_date)
        flt_lay.addWidget(self.vehicle_flt, 1)
        flt_lay.addWidget(self.party_flt, 1)
        flt_lay.addWidget(self.material_flt, 1)
        flt_lay.addWidget(self.status_flt)
        flt_lay.addWidget(self.flagged_only)
        flt_lay.addWidget(apply_btn)
        layout.addWidget(flt_card)

        # KPI Strip
        kpi_row = QHBoxLayout()
        self.kpi_lbl = QLabel("Trips: 0 | OK: 0 | Flagged: 0 | Total Net: 0 kg")
        self.kpi_lbl.setStyleSheet(
            "background:#FFFFFF;border:1px solid #CBD5E1;border-radius:8px;padding:10px 14px;font-weight:700;font-size:14px;"
        )
        self.print_btn = QPushButton("Print Slip")
        self.print_btn.setObjectName("PrimaryBtn")
        self.print_btn.clicked.connect(self._print_selected)
        self.open_pdf_btn = QPushButton("Open Slip PDF")
        self.open_pdf_btn.clicked.connect(self._open_selected_pdf)
        self.edit_btn = QPushButton("Admin Edit...")
        self.edit_btn.setObjectName("WarningBtn")
        self.edit_btn.clicked.connect(self._edit_selected)

        kpi_row.addWidget(self.kpi_lbl, 1)
        kpi_row.addWidget(self.open_pdf_btn)
        kpi_row.addWidget(self.print_btn)
        kpi_row.addWidget(self.edit_btn)
        layout.addLayout(kpi_row)

        # Results table
        t_card = QFrame()
        t_card.setObjectName("Card")
        t_lay = QVBoxLayout(t_card)
        self.table = QTableWidget(0, 12)
        self.table.setHorizontalHeaderLabels(
            [
                "Ticket No", "Date", "Vehicle No", "Party/Supplier", "Material",
                "Dir", "Gross", "Tare", "Net", "Status", "Excel Sync", "Flag Reasons",
            ]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        t_lay.addWidget(self.table)
        layout.addWidget(t_card, 1)

    def update_permissions(self) -> None:
        user = self.controller.current_user
        can_edit = bool(user and user.has_permission(Permission.EDIT_FINALIZED_RECORD))
        self.edit_btn.setEnabled(can_edit)

    def _set_today(self) -> None:
        t = QDate.currentDate()
        self.start_date.setDate(t)
        self.end_date.setDate(t)
        self.refresh()

    def _set_month(self) -> None:
        t = QDate.currentDate()
        self.start_date.setDate(QDate(t.year(), t.month(), 1))
        self.end_date.setDate(t)
        self.refresh()

    def refresh(self) -> None:
        s_date = self.start_date.date().toString("yyyy-MM-dd")
        e_date = self.end_date.date().toString("yyyy-MM-dd")
        rows = self.controller.weighment_repo.query_weighments(
            start_date=s_date,
            end_date=e_date,
            vehicle_no=self.vehicle_flt.text().strip() or None,
            party_name=self.party_flt.text().strip() or None,
            material_name=self.material_flt.text().strip() or None,
            status=self.status_flt.currentText(),
            flagged_only=self.flagged_only.isChecked(),
            limit=2000,
        )
        self._records = rows
        unit = self.controller.config.default_unit
        fmt = "{:,.1f}" if unit != "kg" else "{:,.0f}"

        total_net_kg = sum(float(r.get("net_weight_kg") or 0.0) for r in rows)
        flagged_cnt = sum(1 for r in rows if r.get("is_flagged"))
        ok_cnt = len(rows) - flagged_cnt
        self.kpi_lbl.setText(
            f"Records: {len(rows)}  |  OK: {ok_cnt}  |  Flagged: {flagged_cnt}  |  "
            f"Total Net: {fmt.format(from_kg(total_net_kg, unit))} {unit}"
        )

        self.table.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            is_flagged = bool(row.get("is_flagged"))
            reasons = " | ".join(json.loads(row.get("flag_reasons_json") or "[]"))
            g = from_kg(float(row.get("gross_weight_kg") or 0), unit)
            t = from_kg(float(row.get("tare_weight_kg") or 0), unit)
            n = from_kg(float(row.get("net_weight_kg") or 0), unit)
            vals = [
                row["ticket_no"],
                str(row.get("weight_2_time") or row.get("created_at"))[:16].replace("T", " "),
                row["vehicle_no"],
                row.get("party_name") or "-",
                row.get("material_name") or "-",
                row.get("resolved_direction") or "-",
                f"{fmt.format(g)} {unit}",
                f"{fmt.format(t)} {unit}",
                f"{fmt.format(n)} {unit}",
                "FLAGGED" if is_flagged else row.get("status", "OK"),
                row.get("excel_sync_status", "-"),
                reasons or "-",
            ]
            for c_idx, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setData(Qt.ItemDataRole.UserRole, row)
                if is_flagged:
                    item.setBackground(QColor("#FEE2E2"))
                    item.setForeground(QColor("#991B1B"))
                elif c_idx == 9 and row.get("status") == "COMPLETED":
                    item.setBackground(QColor("#DCFCE7"))
                    item.setForeground(QColor("#166534"))
                self.table.setItem(r_idx, c_idx, item)

    def _selected_record(self) -> dict[str, Any] | None:
        idx = self.table.currentRow()
        if idx < 0:
            return None
        item = self.table.item(idx, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _print_selected(self) -> None:
        rec = self._selected_record()
        if not rec:
            QMessageBox.information(self, "Select Record", "Select a weighment record first.")
            return
        self.controller.ensure_slip_pdf(rec)
        print_weighment_slip_dialog(self, rec, self.controller.config)

    def _open_selected_pdf(self) -> None:
        rec = self._selected_record()
        if not rec:
            QMessageBox.information(self, "Select Record", "Select a weighment record first.")
            return
        path = self.controller.ensure_slip_pdf(rec)
        open_file_externally(self, path)

    def _edit_selected(self) -> None:
        rec = self._selected_record()
        if not rec:
            QMessageBox.information(self, "Select Record", "Select a record to edit.")
            return
        if not self.controller.current_user:
            return
        dlg = AdminEditDialog(rec, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            outcome = self.controller.engine.admin_edit_weighment(
                weighment_id=int(rec["id"]),
                updates={
                    "vehicle_no": dlg.vehicle_edit.text(),
                    "party_name": dlg.party_edit.text(),
                    "material_name": dlg.material_edit.text(),
                    "direction": dlg.dir_combo.currentText(),
                    "gross_weight_kg": dlg.gross_spin.value(),
                    "tare_weight_kg": dlg.tare_spin.value(),
                },
                reason=dlg.reason_edit.text(),
                actor=self.controller.current_user,
            )
            self.controller.ensure_slip_pdf(outcome.weighment)
            self.controller.excel_worker.trigger_sync()
            self.refresh()
        except Exception as exc:
            QMessageBox.critical(self, "Edit Failed", str(exc))

    def _export_excel(self) -> None:
        if not self._records:
            QMessageBox.information(self, "No Data", "No records in current filter to export.")
            return
        default_path = str(self.controller.paths.excel_dir / "WeighBridge_Filtered_Report.xlsx")
        path, _ = QFileDialog.getSaveFileName(self, "Export Excel Report", default_path, "Excel (*.xlsx)")
        if not path:
            return
        out = export_filtered_to_excel(self._records, self.controller.config, Path(path))
        QMessageBox.information(self, "Exported", f"Excel report saved to:\n{out}")

    def _export_pdf(self) -> None:
        if not self._records:
            QMessageBox.information(self, "No Data", "No records in current filter to export.")
            return
        default_path = str(self.controller.paths.slips_dir / "WeighBridge_Summary_Report.pdf")
        path, _ = QFileDialog.getSaveFileName(self, "Export PDF Report", default_path, "PDF (*.pdf)")
        if not path:
            return
        out = export_filtered_to_pdf(self._records, self.controller.config, Path(path))
        QMessageBox.information(self, "Exported", f"PDF report saved to:\n{out}")

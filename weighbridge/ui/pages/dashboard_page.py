"""Live Weighbridge Dashboard page."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from weighbridge.auth.security import Permission
from weighbridge.db.repositories import normalize_vehicle_no
from weighbridge.parsers.base import ParsedReading, from_kg
from weighbridge.services.app_controller import AppController
from weighbridge.ui.printing import open_file_externally, print_weighment_slip_dialog
from weighbridge.ui.widgets import SimulatorPanel, WeightDisplayWidget
from weighbridge.vision.anpr import AnprResult
from weighbridge.workflow import ScaleStateTransition, WeighmentOutcome


class ManualWeighmentDialog(QDialog):
    """Modal requiring weight and mandatory audit reason for manual weighments (Rule #8)."""

    def __init__(
        self,
        vehicle_no: str,
        party: str,
        material: str,
        direction: str,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Manual Weighment Entry (Flagged & Audited)")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        warn = QLabel(
            "Manual weight entries bypass automatic scale capture, are permanently logged "
            "in the tamper-proof audit trail, and trigger Anomaly Rule #8."
        )
        warn.setWordWrap(True)
        warn.setStyleSheet("background:#FEF3C7;color:#92400E;padding:10px;border-radius:6px;font-weight:600;")
        layout.addWidget(warn)

        form = QFormLayout()
        self.vehicle_edit = QLineEdit(vehicle_no)
        self.weight_spin = QDoubleSpinBox()
        self.weight_spin.setRange(1.0, 200000.0)
        self.weight_spin.setDecimals(1)
        self.weight_spin.setSuffix(" kg")
        self.weight_spin.setValue(15000.0)
        self.party_edit = QLineEdit(party)
        self.material_edit = QLineEdit(material)
        self.dir_combo = QComboBox()
        self.dir_combo.addItems(["AUTO", "INBOUND", "OUTBOUND"])
        self.dir_combo.setCurrentText(direction or "AUTO")
        self.reason_edit = QLineEdit()
        self.reason_edit.setPlaceholderText("Mandatory reason (e.g. Indicator cable fault, backup floor scale)")

        form.addRow("Vehicle No *:", self.vehicle_edit)
        form.addRow("Weight (kg) *:", self.weight_spin)
        form.addRow("Party / Supplier:", self.party_edit)
        form.addRow("Material:", self.material_edit)
        form.addRow("Direction:", self.dir_combo)
        form.addRow("Reason *:", self.reason_edit)
        layout.addLayout(form)

        btns = QHBoxLayout()
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        save_btn = QPushButton("Record Manual Weight")
        save_btn.setObjectName("WarningBtn")
        save_btn.clicked.connect(self._validate_accept)
        btns.addWidget(cancel_btn)
        btns.addWidget(save_btn, 1)
        layout.addLayout(btns)

    def _validate_accept(self) -> None:
        if not normalize_vehicle_no(self.vehicle_edit.text()):
            QMessageBox.warning(self, "Validation", "Vehicle number is required.")
            return
        if not self.reason_edit.text().strip():
            QMessageBox.warning(self, "Validation", "A mandatory reason is required for manual entries.")
            return
        self.accept()


class DashboardPage(QWidget):
    """Main live operator & demo dashboard."""

    navigate_requested = Signal(str)

    def __init__(self, controller: AppController, parent=None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._unassigned_event: tuple[int, float, str] | None = None
        self._last_completed_row: dict[str, Any] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter, 1)

        # --- LEFT COLUMN: Live Scale + Simulator + Camera/ANPR ---
        left_scroll = QScrollArea()
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QFrame.Shape.NoFrame)
        left_wrap = QWidget()
        left_col = QVBoxLayout(left_wrap)
        left_col.setContentsMargins(0, 0, 8, 0)
        left_col.setSpacing(12)

        self.weight_display = WeightDisplayWidget(
            unit=controller.config.default_unit,
            target_duration_sec=controller.config.stability_duration_sec,
        )
        left_col.addWidget(self.weight_display)

        self.simulator_panel = SimulatorPanel(controller.scale_service.simulator)
        self.simulator_panel.setVisible(controller.config.transport_mode == "simulator")
        self.simulator_panel.demo_cycle_requested.connect(self._prepare_demo_vehicle)
        left_col.addWidget(self.simulator_panel)

        # Camera / ANPR Snapshot Card
        cam_card = QFrame()
        cam_card.setObjectName("Card")
        cam_lay = QVBoxLayout(cam_card)
        cam_lay.setContentsMargins(14, 12, 14, 12)
        cam_lay.setSpacing(8)
        cam_hdr = QHBoxLayout()
        cam_title = QLabel("GATE CAMERA & ANPR SNAPSHOT")
        cam_title.setObjectName("SectionTitle")
        self.anpr_btn = QPushButton("Capture Photo / ANPR")
        self.anpr_btn.setObjectName("DarkBtn")
        self.anpr_btn.setMinimumHeight(38)
        self.anpr_btn.clicked.connect(self._on_capture_camera)
        cam_hdr.addWidget(cam_title)
        cam_hdr.addStretch(1)
        cam_hdr.addWidget(self.anpr_btn)
        cam_lay.addLayout(cam_hdr)

        self.cam_preview = QLabel("No photo captured yet.\nCamera auto-captures on weighment when enabled.")
        self.cam_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cam_preview.setMinimumHeight(165)
        self.cam_preview.setStyleSheet(
            "background-color: #0F172A; color: #94A3B8; border-radius: 8px; padding: 8px;"
        )
        cam_lay.addWidget(self.cam_preview)

        self.cam_status_lbl = QLabel("ANPR: Ready")
        self.cam_status_lbl.setStyleSheet("color: #475569; font-size: 12px;")
        cam_lay.addWidget(self.cam_status_lbl)
        left_col.addWidget(cam_card)
        left_col.addStretch(1)
        left_scroll.setWidget(left_wrap)

        # --- RIGHT COLUMN: Active Vehicle / Pending / Recent Completed ---
        right_wrap = QWidget()
        right_col = QVBoxLayout(right_wrap)
        right_col.setContentsMargins(8, 0, 0, 0)
        right_col.setSpacing(12)

        # Unassigned captured scale event banner
        self.unassigned_banner = QFrame()
        self.unassigned_banner.setStyleSheet(
            "background-color: #FEF3C7; border: 2px solid #D97706; border-radius: 8px;"
        )
        self.unassigned_banner.setVisible(False)
        ub_lay = QHBoxLayout(self.unassigned_banner)
        self.unassigned_lbl = QLabel("")
        self.unassigned_lbl.setWordWrap(True)
        self.unassigned_lbl.setStyleSheet("color: #92400E; font-weight: 700;")
        bind_btn = QPushButton("Assign Selected Vehicle")
        bind_btn.setObjectName("WarningBtn")
        bind_btn.clicked.connect(self._bind_unassigned_event)
        ub_lay.addWidget(self.unassigned_lbl, 1)
        ub_lay.addWidget(bind_btn)
        right_col.addWidget(self.unassigned_banner)

        # Active Trip Card
        trip_card = QFrame()
        trip_card.setObjectName("Card")
        trip_lay = QVBoxLayout(trip_card)
        trip_lay.setContentsMargins(16, 14, 16, 14)
        trip_lay.setSpacing(10)

        t_hdr = QHBoxLayout()
        t_title = QLabel("ACTIVE TRUCK & TRIP IDENTIFICATION")
        t_title.setObjectName("SectionTitle")
        self.trip_mode_badge = QLabel("NEW WEIGHMENT (1ST)")
        self.trip_mode_badge.setStyleSheet(
            "background-color: #E0F2FE; color: #0369A1; padding: 4px 10px; border-radius: 10px; font-weight: 700; font-size: 12px;"
        )
        t_hdr.addWidget(t_title)
        t_hdr.addStretch(1)
        t_hdr.addWidget(self.trip_mode_badge)
        trip_lay.addLayout(t_hdr)

        form_row1 = QHBoxLayout()
        v_box = QVBoxLayout()
        v_box.addWidget(QLabel("Vehicle Number (Type or Select):"))
        self.vehicle_combo = QComboBox()
        self.vehicle_combo.setEditable(True)
        self.vehicle_combo.lineEdit().setPlaceholderText("e.g. MH12AB1234")
        self.vehicle_combo.currentTextChanged.connect(self._on_vehicle_changed)
        v_box.addWidget(self.vehicle_combo)
        form_row1.addLayout(v_box, 2)

        d_box = QVBoxLayout()
        d_box.addWidget(QLabel("Trip Direction:"))
        self.dir_combo = QComboBox()
        self.dir_combo.addItems(["AUTO", "INBOUND", "OUTBOUND"])
        self.dir_combo.setCurrentText(controller.config.default_trip_direction)
        self.dir_combo.currentTextChanged.connect(self._sync_context)
        d_box.addWidget(self.dir_combo)
        form_row1.addLayout(d_box, 1)
        trip_lay.addLayout(form_row1)

        # Quick-pick saved vehicle chips
        self.quick_vehicles_row = QHBoxLayout()
        self.quick_vehicles_row.setSpacing(6)
        trip_lay.addLayout(self.quick_vehicles_row)

        form_row2 = QHBoxLayout()
        p_box = QVBoxLayout()
        p_box.addWidget(QLabel("Party / Supplier:"))
        self.party_combo = QComboBox()
        self.party_combo.setEditable(True)
        self.party_combo.currentTextChanged.connect(self._sync_context)
        p_box.addWidget(self.party_combo)
        form_row2.addLayout(p_box, 1)

        m_box = QVBoxLayout()
        m_box.addWidget(QLabel("Material:"))
        self.material_combo = QComboBox()
        self.material_combo.setEditable(True)
        self.material_combo.currentTextChanged.connect(self._sync_context)
        m_box.addWidget(self.material_combo)
        form_row2.addLayout(m_box, 1)
        trip_lay.addLayout(form_row2)

        opts_row = QHBoxLayout()
        self.stored_tare_chk = QCheckBox("Use Stored Tare (Single Weighment)")
        self.stored_tare_chk.toggled.connect(self._sync_context)
        self.stored_tare_info = QLabel("Stored Tare: -")
        self.stored_tare_info.setStyleSheet("color: #475569; font-weight: 600;")

        self.manual_btn = QPushButton("Manual Weighment...")
        self.manual_btn.setObjectName("WarningBtn")
        self.manual_btn.clicked.connect(self._open_manual_dialog)

        self.clear_btn = QPushButton("Clear Vehicle")
        self.clear_btn.clicked.connect(self._clear_vehicle)

        opts_row.addWidget(self.stored_tare_chk)
        opts_row.addWidget(self.stored_tare_info)
        opts_row.addStretch(1)
        opts_row.addWidget(self.clear_btn)
        opts_row.addWidget(self.manual_btn)
        trip_lay.addLayout(opts_row)
        right_col.addWidget(trip_card)

        # Pending 2nd Weighment List
        pend_card = QFrame()
        pend_card.setObjectName("Card")
        pend_lay = QVBoxLayout(pend_card)
        pend_lay.setContentsMargins(14, 12, 14, 12)
        pend_hdr = QHBoxLayout()
        pend_title = QLabel("WAITING FOR 2ND WEIGHMENT (Click to Select)")
        pend_title.setObjectName("SectionTitle")
        self.pend_count_lbl = QLabel("0 open")
        self.pend_count_lbl.setStyleSheet("color: #0369A1; font-weight: 700;")
        pend_hdr.addWidget(pend_title)
        pend_hdr.addStretch(1)
        pend_hdr.addWidget(self.pend_count_lbl)
        pend_lay.addLayout(pend_hdr)

        self.pending_table = QTableWidget(0, 6)
        self.pending_table.setHorizontalHeaderLabels(["Ticket No", "Vehicle No", "Weight 1", "Time In", "Party", "Material"])
        self.pending_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.pending_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.pending_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.pending_table.setMaximumHeight(165)
        self.pending_table.cellClicked.connect(self._on_pending_clicked)
        pend_lay.addWidget(self.pending_table)
        right_col.addWidget(pend_card)

        # Recent Completed Weighments
        rec_card = QFrame()
        rec_card.setObjectName("Card")
        rec_lay = QVBoxLayout(rec_card)
        rec_lay.setContentsMargins(14, 12, 14, 12)
        rec_hdr = QHBoxLayout()
        rec_title = QLabel("RECENT COMPLETED WEIGHMENTS")
        rec_title.setObjectName("SectionTitle")
        self.print_last_btn = QPushButton("Print Selected Slip")
        self.print_last_btn.setObjectName("PrimaryBtn")
        self.print_last_btn.clicked.connect(self._print_selected_slip)
        self.open_pdf_btn = QPushButton("Open PDF Slip")
        self.open_pdf_btn.clicked.connect(self._open_selected_pdf)
        rec_hdr.addWidget(rec_title)
        rec_hdr.addStretch(1)
        rec_hdr.addWidget(self.open_pdf_btn)
        rec_hdr.addWidget(self.print_last_btn)
        rec_lay.addLayout(rec_hdr)

        self.recent_table = QTableWidget(0, 8)
        self.recent_table.setHorizontalHeaderLabels(
            ["Ticket No", "Vehicle No", "Dir", "Gross", "Tare", "Net", "Status", "Reason / Notes"]
        )
        self.recent_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.recent_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.recent_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rec_lay.addWidget(self.recent_table, 1)
        right_col.addWidget(rec_card, 1)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_wrap)
        splitter.setSizes([470, 730])

        self.refresh_master_lists()
        self.refresh_tables()

    def refresh_config(self) -> None:
        self.weight_display.set_config_params(
            unit=self.controller.config.default_unit,
            target_duration_sec=self.controller.config.stability_duration_sec,
        )
        self.simulator_panel.setVisible(self.controller.config.transport_mode == "simulator")
        self.refresh_tables()

    def update_permissions(self) -> None:
        user = self.controller.current_user
        can_manual = bool(user and user.has_permission(Permission.MANUAL_WEIGHMENT))
        self.manual_btn.setEnabled(can_manual)

    def refresh_master_lists(self) -> None:
        current_v = normalize_vehicle_no(self.vehicle_combo.currentText())
        current_p = self.party_combo.currentText().strip()
        current_m = self.material_combo.currentText().strip()

        vehicles = self.controller.master_repo.list_vehicles()
        parties = self.controller.master_repo.list_parties()
        materials = self.controller.master_repo.list_materials()

        self.vehicle_combo.blockSignals(True)
        self.vehicle_combo.clear()
        self.vehicle_combo.addItem("")
        for v in vehicles:
            self.vehicle_combo.addItem(v["vehicle_no"])
        if current_v:
            self.vehicle_combo.setCurrentText(current_v)
        self.vehicle_combo.blockSignals(False)

        # Rebuild quick-pick chips (top 4 saved vehicles)
        while self.quick_vehicles_row.count():
            item = self.quick_vehicles_row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        lbl = QLabel("Quick Select:")
        lbl.setStyleSheet("color: #64748B; font-size: 12px; font-weight: 600;")
        self.quick_vehicles_row.addWidget(lbl)
        for v in vehicles[:5]:
            chip = QPushButton(v["vehicle_no"])
            chip.setMinimumHeight(32)
            chip.setStyleSheet("font-size: 12px; padding: 4px 10px;")
            vno = v["vehicle_no"]
            chip.clicked.connect(lambda _=False, vn=vno: self.select_vehicle(vn))
            self.quick_vehicles_row.addWidget(chip)
        self.quick_vehicles_row.addStretch(1)

        self.party_combo.blockSignals(True)
        self.party_combo.clear()
        self.party_combo.addItem("")
        for p in parties:
            self.party_combo.addItem(p["name"])
        if current_p:
            self.party_combo.setCurrentText(current_p)
        self.party_combo.blockSignals(False)

        self.material_combo.blockSignals(True)
        self.material_combo.clear()
        self.material_combo.addItem("")
        for m in materials:
            self.material_combo.addItem(m["name"])
        if current_m:
            self.material_combo.setCurrentText(current_m)
        self.material_combo.blockSignals(False)

    def select_vehicle(self, vehicle_no: str) -> None:
        self.vehicle_combo.setCurrentText(normalize_vehicle_no(vehicle_no))

    def _clear_vehicle(self) -> None:
        self.vehicle_combo.setCurrentText("")
        self.party_combo.setCurrentText("")
        self.material_combo.setCurrentText("")
        self.stored_tare_chk.setChecked(False)
        self._sync_context()

    def _prepare_demo_vehicle(self) -> None:
        if not normalize_vehicle_no(self.vehicle_combo.currentText()):
            self.select_vehicle("MH12AB1234")

    def _on_vehicle_changed(self, text: str) -> None:
        vno = normalize_vehicle_no(text)
        if not vno:
            self.trip_mode_badge.setText("SELECT VEHICLE OR AUTO-ANPR")
            self.trip_mode_badge.setStyleSheet(
                "background-color: #E2E8F0; color: #334155; padding: 4px 10px; border-radius: 10px; font-weight: 700; font-size: 12px;"
            )
            self.stored_tare_info.setText("Stored Tare: -")
            self._sync_context()
            return

        veh = self.controller.master_repo.get_vehicle(vno)
        open_trip = self.controller.weighment_repo.get_open_weighment(vno)
        if open_trip:
            self.trip_mode_badge.setText(
                f"2ND WEIGHMENT READY ({open_trip['ticket_no']} | W1: {open_trip['weight_1_kg']:,.0f} kg)"
            )
            self.trip_mode_badge.setStyleSheet(
                "background-color: #FEF3C7; color: #92400E; padding: 4px 10px; border-radius: 10px; font-weight: 700; font-size: 12px;"
            )
            if open_trip.get("party_name"):
                self.party_combo.setCurrentText(open_trip["party_name"])
            if open_trip.get("material_name"):
                self.material_combo.setCurrentText(open_trip["material_name"])
        else:
            self.trip_mode_badge.setText("NEW WEIGHMENT (1ST)")
            self.trip_mode_badge.setStyleSheet(
                "background-color: #E0F2FE; color: #0369A1; padding: 4px 10px; border-radius: 10px; font-weight: 700; font-size: 12px;"
            )
            if veh:
                if veh.get("default_party") and not self.party_combo.currentText().strip():
                    self.party_combo.setCurrentText(veh["default_party"])
                if veh.get("default_material") and not self.material_combo.currentText().strip():
                    self.material_combo.setCurrentText(veh["default_material"])

        if veh and float(veh.get("stored_tare_kg") or 0.0) > 0.0:
            self.stored_tare_info.setText(f"Stored Tare: {veh['stored_tare_kg']:,.0f} kg")
            self.stored_tare_chk.setEnabled(True)
            self.stored_tare_chk.setChecked(bool(veh.get("use_stored_tare")) and open_trip is None)
        else:
            self.stored_tare_info.setText("Stored Tare: Not set")
            self.stored_tare_chk.setChecked(False)
            self.stored_tare_chk.setEnabled(False)

        self._sync_context()

    def _sync_context(self) -> None:
        self.controller.set_active_trip_context(
            vehicle_no=self.vehicle_combo.currentText(),
            party_name=self.party_combo.currentText(),
            material_name=self.material_combo.currentText(),
            direction=self.dir_combo.currentText(),
            use_stored_tare=self.stored_tare_chk.isChecked() if self.stored_tare_chk.isEnabled() else None,
        )

    def on_reading_updated(self, reading: ParsedReading, transition: ScaleStateTransition) -> None:
        self.weight_display.update_reading(reading, transition)

    def on_anpr_captured(self, result: AnprResult) -> None:
        if result.photo_path and Path(result.photo_path).exists():
            pix = QPixmap(result.photo_path)
            if not pix.isNull():
                self.cam_preview.setPixmap(
                    pix.scaled(
                        self.cam_preview.width() or 360,
                        160,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                )
        self.cam_status_lbl.setText(f"ANPR [{result.backend_used}]: {result.message}")
        if result.vehicle_no and not normalize_vehicle_no(self.vehicle_combo.currentText()):
            self.select_vehicle(result.vehicle_no)

    def on_vehicle_needed(self, event_id: int, weight_kg: float, photo_path: str) -> None:
        self._unassigned_event = (event_id, weight_kg, photo_path)
        self.unassigned_lbl.setText(
            f"Scale captured {weight_kg:,.0f} kg (Event #{event_id}), but no Vehicle No was set. "
            "Select/type a vehicle below and click 'Assign Selected Vehicle'."
        )
        self.unassigned_banner.setVisible(True)

    def _bind_unassigned_event(self) -> None:
        if not self._unassigned_event:
            return
        vno = normalize_vehicle_no(self.vehicle_combo.currentText())
        if not vno:
            QMessageBox.warning(self, "Vehicle Required", "Please type or select a Vehicle Number first.")
            return
        event_id, _, _ = self._unassigned_event
        try:
            self.controller.bind_pending_scale_event(
                event_id=event_id,
                vehicle_no=vno,
                party_name=self.party_combo.currentText(),
                material_name=self.material_combo.currentText(),
                direction=self.dir_combo.currentText(),
                use_stored_tare=self.stored_tare_chk.isChecked() if self.stored_tare_chk.isEnabled() else None,
            )
            self.unassigned_banner.setVisible(False)
            self._unassigned_event = None
        except Exception as exc:
            QMessageBox.critical(self, "Assign Failed", str(exc))

    def _on_capture_camera(self) -> None:
        hint = normalize_vehicle_no(self.vehicle_combo.currentText()) or "MH12AB1234"
        self.controller.capture_camera_now(plate_hint=hint)

    def _open_manual_dialog(self) -> None:
        dlg = ManualWeighmentDialog(
            vehicle_no=self.vehicle_combo.currentText(),
            party=self.party_combo.currentText(),
            material=self.material_combo.currentText(),
            direction=self.dir_combo.currentText(),
            parent=self,
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.controller.record_manual_weighment(
                vehicle_no=dlg.vehicle_edit.text(),
                weight_kg=dlg.weight_spin.value(),
                reason=dlg.reason_edit.text(),
                party_name=dlg.party_edit.text(),
                material_name=dlg.material_edit.text(),
                direction=dlg.dir_combo.currentText(),
                use_stored_tare=self.stored_tare_chk.isChecked() if self.stored_tare_chk.isEnabled() else None,
            )
        except Exception as exc:
            QMessageBox.critical(self, "Manual Weighment Error", str(exc))

    def on_weighment_recorded(self, outcome: WeighmentOutcome) -> None:
        self._on_vehicle_changed(self.vehicle_combo.currentText())
        self.refresh_tables()

    def refresh_tables(self) -> None:
        unit = self.controller.config.default_unit
        open_rows = self.controller.weighment_repo.list_open_weighments()
        self.pend_count_lbl.setText(f"{len(open_rows)} waiting")
        self.pending_table.setRowCount(len(open_rows))
        for r_idx, row in enumerate(open_rows):
            w1 = from_kg(float(row["weight_1_kg"]), unit)
            vals = [
                row["ticket_no"],
                row["vehicle_no"],
                f"{w1:,.1f} {unit}" if unit != "kg" else f"{w1:,.0f} kg",
                str(row["weight_1_time"])[11:19],
                row.get("party_name") or "-",
                row.get("material_name") or "-",
            ]
            for c_idx, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setData(Qt.ItemDataRole.UserRole, row["vehicle_no"])
                self.pending_table.setItem(r_idx, c_idx, item)

        recent = self.controller.weighment_repo.query_weighments(status="COMPLETED", limit=20)
        self.recent_table.setRowCount(len(recent))
        for r_idx, row in enumerate(recent):
            is_flagged = bool(row.get("is_flagged"))
            reasons = " | ".join(json.loads(row.get("flag_reasons_json") or "[]"))
            g = from_kg(float(row.get("gross_weight_kg") or 0), unit)
            t = from_kg(float(row.get("tare_weight_kg") or 0), unit)
            n = from_kg(float(row.get("net_weight_kg") or 0), unit)
            fmt = "{:,.1f}" if unit != "kg" else "{:,.0f}"
            vals = [
                row["ticket_no"],
                row["vehicle_no"],
                row.get("resolved_direction") or "-",
                f"{fmt.format(g)} {unit}",
                f"{fmt.format(t)} {unit}",
                f"{fmt.format(n)} {unit}",
                "FLAGGED" if is_flagged else "OK",
                reasons or "-",
            ]
            for c_idx, val in enumerate(vals):
                item = QTableWidgetItem(val)
                item.setData(Qt.ItemDataRole.UserRole, row)
                if is_flagged:
                    item.setBackground(QColor("#FEE2E2"))
                    item.setForeground(QColor("#991B1B"))
                elif c_idx == 6:
                    item.setBackground(QColor("#DCFCE7"))
                    item.setForeground(QColor("#166534"))
                self.recent_table.setItem(r_idx, c_idx, item)
        if recent:
            self.recent_table.selectRow(0)

    def _on_pending_clicked(self, row_idx: int, _col_idx: int) -> None:
        item = self.pending_table.item(row_idx, 1)
        if item:
            self.select_vehicle(item.text())

    def _selected_recent_record(self) -> dict[str, Any] | None:
        row_idx = self.recent_table.currentRow()
        if row_idx < 0:
            if self.recent_table.rowCount() > 0:
                row_idx = 0
            else:
                return None
        item = self.recent_table.item(row_idx, 0)
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _print_selected_slip(self) -> None:
        rec = self._selected_recent_record()
        if not rec:
            QMessageBox.information(self, "No Record", "No completed weighment selected.")
            return
        self.controller.ensure_slip_pdf(rec)
        print_weighment_slip_dialog(self, rec, self.controller.config)

    def _open_selected_pdf(self) -> None:
        rec = self._selected_recent_record()
        if not rec:
            QMessageBox.information(self, "No Record", "No completed weighment selected.")
            return
        pdf_path = self.controller.ensure_slip_pdf(rec)
        open_file_externally(self, pdf_path)

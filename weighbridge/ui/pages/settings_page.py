"""Admin-protected Settings & Configuration page with Live Test Connection and Custom Parser Auto-Detect."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from weighbridge.auth.security import Permission, Role
from weighbridge.config import AppConfig
from weighbridge.hardware import SerialTransport, probe_connection_once
from weighbridge.parsers import CustomRegexParser, auto_detect_pattern, list_parser_specs
from weighbridge.services.app_controller import AppController


class _ConnectionProbeWorker(QThread):
    """Runs one-shot serial/TCP/simulator connection test off the GUI thread."""

    finished_probe = Signal(bool, list, str)

    def __init__(self, cfg: AppConfig, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg

    def run(self) -> None:
        ok, samples, msg = probe_connection_once(self.cfg, duration_sec=2.0)
        self.finished_probe.emit(ok, samples, msg)


class SettingsPage(QWidget):
    """Admin-only configuration screen."""

    config_applied = Signal()

    def __init__(self, controller: AppController, parent=None) -> None:
        super().__init__(parent)
        self.controller = controller
        self._probe_worker: _ConnectionProbeWorker | None = None
        self._live_stream_active = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(18, 16, 18, 16)
        outer.setSpacing(12)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)

        # Page 0: Locked notice for non-admins
        lock_card = QFrame()
        lock_card.setObjectName("Card")
        lock_lay = QVBoxLayout(lock_card)
        lock_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lock_lbl = QLabel(
            "ADMIN ACCESS REQUIRED\n\n"
            "System settings, COM port config, parser rules, fraud thresholds, and user accounts\n"
            "are protected behind an Admin login."
        )
        lock_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lock_lbl.setStyleSheet("font-size: 16px; font-weight: 700; color: #991B1B; padding: 30px;")
        lock_lay.addWidget(lock_lbl)
        self.stack.addWidget(lock_card)

        # Page 1: Full Admin settings container
        admin_wrap = QWidget()
        admin_lay = QVBoxLayout(admin_wrap)
        admin_lay.setContentsMargins(0, 0, 0, 0)
        admin_lay.setSpacing(10)

        hdr = QHBoxLayout()
        title = QLabel("System Settings & Configuration (Admin)")
        title.setObjectName("PageTitle")
        self.save_btn = QPushButton("Save & Apply All Settings")
        self.save_btn.setObjectName("PrimaryBtn")
        self.save_btn.clicked.connect(self._save_all)
        hdr.addWidget(title)
        hdr.addStretch(1)
        hdr.addWidget(self.save_btn)
        admin_lay.addLayout(hdr)

        self.tabs = QTabWidget()
        admin_lay.addWidget(self.tabs, 1)

        self._build_connection_tab()
        self._build_parser_tab()
        self._build_workflow_camera_tab()
        self._build_excel_system_tab()
        self._build_fraud_users_tab()

        self.stack.addWidget(admin_wrap)
        self.load_from_config()
        self.update_permissions()

    def _scrollable(self, inner: QWidget) -> QScrollArea:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inner)
        return scroll

    def _build_connection_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(12)

        form = QFormLayout()
        self.transport_combo = QComboBox()
        self.transport_combo.addItems(["simulator", "serial", "tcp"])

        port_row = QHBoxLayout()
        self.port_combo = QComboBox()
        self.port_combo.setEditable(True)
        refresh_ports_btn = QPushButton("Refresh Ports")
        refresh_ports_btn.clicked.connect(self._refresh_com_ports)
        port_row.addWidget(self.port_combo, 1)
        port_row.addWidget(refresh_ports_btn)

        self.baud_combo = QComboBox()
        self.baud_combo.addItems(["1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200"])
        self.parity_combo = QComboBox()
        self.parity_combo.addItems(["N", "E", "O", "M", "S"])
        self.databits_combo = QComboBox()
        self.databits_combo.addItems(["8", "7"])
        self.stopbits_combo = QComboBox()
        self.stopbits_combo.addItems(["1.0", "1.5", "2.0"])

        self.tcp_host_edit = QLineEdit()
        self.tcp_port_spin = QSpinBox()
        self.tcp_port_spin.setRange(1, 65535)

        form.addRow("Transport Mode:", self.transport_combo)
        form.addRow("COM Port (RS-232):", port_row)
        form.addRow("Baud Rate:", self.baud_combo)
        form.addRow("Parity:", self.parity_combo)
        form.addRow("Data Bits:", self.databits_combo)
        form.addRow("Stop Bits:", self.stopbits_combo)
        form.addRow("TCP/IP Host:", self.tcp_host_edit)
        form.addRow("TCP/IP Port:", self.tcp_port_spin)
        lay.addLayout(form)

        test_row = QHBoxLayout()
        self.test_conn_btn = QPushButton("Test Connection (Probe 2s)")
        self.test_conn_btn.setObjectName("DarkBtn")
        self.test_conn_btn.clicked.connect(self._test_connection)
        self.live_stream_btn = QPushButton("Toggle Live Raw Monitor")
        self.live_stream_btn.setCheckable(True)
        self.live_stream_btn.toggled.connect(self._toggle_live_raw)
        test_row.addWidget(self.test_conn_btn)
        test_row.addWidget(self.live_stream_btn)
        test_row.addStretch(1)
        lay.addLayout(test_row)

        self.raw_console = QPlainTextEdit()
        self.raw_console.setReadOnly(True)
        self.raw_console.setPlaceholderText("Live raw incoming indicator data and parsed weights will appear here...")
        self.raw_console.setStyleSheet("font-family: Consolas, monospace; background: #0F172A; color: #38BDF8;")
        lay.addWidget(self.raw_console, 1)

        self._refresh_com_ports()
        self.tabs.addTab(self._scrollable(w), "Hardware & Connection")

    def _build_parser_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(12)

        form = QFormLayout()
        self.parser_combo = QComboBox()
        for key, disp, _ in list_parser_specs():
            self.parser_combo.addItem(disp, userData=key)
        form.addRow("Active Indicator Parser:", self.parser_combo)
        lay.addLayout(form)

        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.addWidget(QLabel("CUSTOM REGEX AUTO-DETECTOR (Paste any raw line from your indicator)"))

        c_form = QFormLayout()
        self.sample_line_edit = QLineEdit()
        self.sample_line_edit.setPlaceholderText("e.g. WT#0024680kg*ST or +012340 KG")
        self.custom_regex_edit = QLineEdit()
        self.custom_stable_edit = QLineEdit()
        c_form.addRow("Sample Raw Line:", self.sample_line_edit)
        c_form.addRow("Detected / Custom Regex:", self.custom_regex_edit)
        c_form.addRow("Stable Token:", self.custom_stable_edit)
        c_lay.addLayout(c_form)

        btn_row = QHBoxLayout()
        detect_btn = QPushButton("Auto-Detect Weight Pattern")
        detect_btn.setObjectName("PrimaryBtn")
        detect_btn.clicked.connect(self._auto_detect_regex)
        test_btn = QPushButton("Test Regex on Sample")
        test_btn.clicked.connect(self._test_custom_regex)
        btn_row.addWidget(detect_btn)
        btn_row.addWidget(test_btn)
        btn_row.addStretch(1)
        c_lay.addLayout(btn_row)

        self.parser_preview_lbl = QLabel("Preview: -")
        self.parser_preview_lbl.setWordWrap(True)
        self.parser_preview_lbl.setStyleSheet(
            "background:#F8FAFC;border:1px solid #CBD5E1;padding:10px;border-radius:6px;font-weight:600;"
        )
        c_lay.addWidget(self.parser_preview_lbl)
        lay.addWidget(card)
        lay.addStretch(1)
        self.tabs.addTab(self._scrollable(w), "Parser & Custom Regex")

    def _build_workflow_camera_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()

        self.stab_duration_spin = QDoubleSpinBox()
        self.stab_duration_spin.setRange(0.5, 30.0)
        self.stab_duration_spin.setSuffix(" sec")
        self.stab_tol_spin = QDoubleSpinBox()
        self.stab_tol_spin.setRange(0.0, 200.0)
        self.stab_tol_spin.setSuffix(" kg")
        self.min_readings_spin = QSpinBox()
        self.min_readings_spin.setRange(2, 50)
        self.use_flag_chk = QCheckBox("Require Indicator Stable Flag (ST) when provided")
        self.trigger_weight_spin = QDoubleSpinBox()
        self.trigger_weight_spin.setRange(50.0, 10000.0)
        self.trigger_weight_spin.setSuffix(" kg")
        self.zero_thresh_spin = QDoubleSpinBox()
        self.zero_thresh_spin.setRange(0.0, 2000.0)
        self.zero_thresh_spin.setSuffix(" kg")
        self.auto_cap_chk = QCheckBox("Enable Zero-Click Auto Capture on Stable Weight")
        self.def_dir_combo = QComboBox()
        self.def_dir_combo.addItems(["AUTO", "INBOUND", "OUTBOUND"])

        self.cam_enabled_chk = QCheckBox("Enable Camera + Photo Capture")
        self.cam_source_edit = QLineEdit()
        self.cam_source_edit.setPlaceholderText("'simulator', camera index '0', or rtsp://...")
        self.anpr_enabled_chk = QCheckBox("Run ANPR License Plate Recognition")
        self.anpr_backend_combo = QComboBox()
        self.anpr_backend_combo.addItems(["auto", "tesseract", "easyocr", "simulated"])
        self.save_photo_chk = QCheckBox("Save Gate Photo on Weighment")

        caps = self.controller.anpr_service.capabilities()
        cap_lbl = QLabel(
            f"OCR Capabilities — OpenCV: {caps['opencv']} | pytesseract: {caps['pytesseract']} | "
            f"Tesseract binary: {caps['tesseract_binary']} | EasyOCR: {caps['easyocr']}"
        )
        cap_lbl.setStyleSheet("color:#475569;font-size:12px;")

        form.addRow("Stability Duration:", self.stab_duration_spin)
        form.addRow("Stability Tolerance:", self.stab_tol_spin)
        form.addRow("Min Consecutive Readings:", self.min_readings_spin)
        form.addRow("", self.use_flag_chk)
        form.addRow("Truck Trigger Threshold:", self.trigger_weight_spin)
        form.addRow("Zero Return Threshold:", self.zero_thresh_spin)
        form.addRow("Default Trip Direction:", self.def_dir_combo)
        form.addRow("", self.auto_cap_chk)
        form.addRow("", self.cam_enabled_chk)
        form.addRow("Camera Source:", self.cam_source_edit)
        form.addRow("", self.anpr_enabled_chk)
        form.addRow("ANPR OCR Backend:", self.anpr_backend_combo)
        form.addRow("", self.save_photo_chk)
        form.addRow("Detected OCR Stack:", cap_lbl)
        lay.addLayout(form)
        lay.addStretch(1)
        self.tabs.addTab(self._scrollable(w), "Stability & Camera ANPR")

    def _build_excel_system_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()

        self.comp_name_edit = QLineEdit()
        self.comp_addr_edit = QLineEdit()
        self.comp_phone_edit = QLineEdit()
        self.comp_gst_edit = QLineEdit()
        self.wb_name_edit = QLineEdit()
        self.unit_combo = QComboBox()
        self.unit_combo.addItems(["kg", "t"])

        self.excel_rot_combo = QComboBox()
        self.excel_rot_combo.addItems(["monthly_sheet", "daily_file"])
        self.excel_prefix_edit = QLineEdit()

        ex_dir_row = QHBoxLayout()
        self.excel_dir_edit = QLineEdit()
        ex_browse = QPushButton("Browse...")
        ex_browse.clicked.connect(lambda: self._browse_dir(self.excel_dir_edit))
        ex_dir_row.addWidget(self.excel_dir_edit, 1)
        ex_dir_row.addWidget(ex_browse)

        bk_dir_row = QHBoxLayout()
        self.backup_dir_edit = QLineEdit()
        bk_browse = QPushButton("Browse...")
        bk_browse.clicked.connect(lambda: self._browse_dir(self.backup_dir_edit))
        bk_dir_row.addWidget(self.backup_dir_edit, 1)
        bk_dir_row.addWidget(bk_browse)

        self.auto_backup_chk = QCheckBox("Enable Automatic Daily Backup")
        self.backup_hour_spin = QSpinBox()
        self.backup_hour_spin.setRange(0, 23)
        self.backup_ret_spin = QSpinBox()
        self.backup_ret_spin.setRange(1, 365)

        self.autostart_chk = QCheckBox("Auto-Start on Windows Boot (Minimized to Tray)")
        self.min_tray_chk = QCheckBox("Minimize to System Tray when Closing Window")
        self.start_min_chk = QCheckBox("Start Application Minimized to Tray")

        form.addRow("Company Name:", self.comp_name_edit)
        form.addRow("Company Address:", self.comp_addr_edit)
        form.addRow("Company Phone:", self.comp_phone_edit)
        form.addRow("Company GSTIN:", self.comp_gst_edit)
        form.addRow("Weighbridge Name:", self.wb_name_edit)
        form.addRow("Display / Excel Unit:", self.unit_combo)
        form.addRow("Excel Rotation Mode:", self.excel_rot_combo)
        form.addRow("Excel File Prefix:", self.excel_prefix_edit)
        form.addRow("Excel Output Folder:", ex_dir_row)
        form.addRow("Backup Folder:", bk_dir_row)
        form.addRow("", self.auto_backup_chk)
        form.addRow("Daily Backup Hour (0-23):", self.backup_hour_spin)
        form.addRow("Backup Retention (days):", self.backup_ret_spin)
        form.addRow("", self.autostart_chk)
        form.addRow("", self.min_tray_chk)
        form.addRow("", self.start_min_chk)
        lay.addLayout(form)

        actions = QHBoxLayout()
        sync_btn = QPushButton("Sync Pending Excel Queue Now")
        sync_btn.setObjectName("SuccessBtn")
        sync_btn.clicked.connect(self._sync_excel_now)
        backup_btn = QPushButton("Run Backup Now")
        backup_btn.setObjectName("DarkBtn")
        backup_btn.clicked.connect(self._run_backup_now)
        actions.addWidget(sync_btn)
        actions.addWidget(backup_btn)
        actions.addStretch(1)
        lay.addLayout(actions)
        lay.addStretch(1)

        self.tabs.addTab(self._scrollable(w), "Company, Excel & Backup")

    def _build_fraud_users_tab(self) -> None:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setSpacing(12)

        form = QFormLayout()
        self.tare_dev_kg = QDoubleSpinBox()
        self.tare_dev_kg.setRange(0.0, 10000.0)
        self.tare_dev_kg.setSuffix(" kg")
        self.tare_dev_pct = QDoubleSpinBox()
        self.tare_dev_pct.setRange(0.0, 100.0)
        self.tare_dev_pct.setSuffix(" %")
        self.def_cap_kg = QDoubleSpinBox()
        self.def_cap_kg.setRange(1000.0, 200000.0)
        self.def_cap_kg.setSuffix(" kg")
        self.repeat_min = QSpinBox()
        self.repeat_min.setRange(1, 240)
        self.repeat_min.setSuffix(" min")
        self.stale_hrs = QDoubleSpinBox()
        self.stale_hrs.setRange(1.0, 168.0)
        self.stale_hrs.setSuffix(" hrs")
        self.drift_kg = QDoubleSpinBox()
        self.drift_kg.setRange(1.0, 1000.0)
        self.drift_kg.setSuffix(" kg")
        self.jump_kg = QDoubleSpinBox()
        self.jump_kg.setRange(10.0, 2000.0)
        self.jump_kg.setSuffix(" kg")
        self.op_hrs_chk = QCheckBox("Flag Weighments Outside Operating Hours")
        self.op_start_edit = QLineEdit()
        self.op_end_edit = QLineEdit()
        self.sound_chk = QCheckBox("Play Audible Alert on Flagged Weighment")

        form.addRow("Max Tare Deviation (kg):", self.tare_dev_kg)
        form.addRow("Max Tare Deviation (%):", self.tare_dev_pct)
        form.addRow("Default Legal Capacity:", self.def_cap_kg)
        form.addRow("Rapid Repeat Window:", self.repeat_min)
        form.addRow("Stale Pending Limit:", self.stale_hrs)
        form.addRow("Stable-vs-Printed Drift:", self.drift_kg)
        form.addRow("Sudden Platform Jump Limit:", self.jump_kg)
        form.addRow("", self.op_hrs_chk)
        form.addRow("Operating Start (HH:MM):", self.op_start_edit)
        form.addRow("Operating End (HH:MM):", self.op_end_edit)
        form.addRow("", self.sound_chk)
        lay.addLayout(form)

        # User Management Section
        u_hdr = QHBoxLayout()
        u_lbl = QLabel("USER ACCOUNTS & ROLES")
        u_lbl.setObjectName("SectionTitle")
        add_u_btn = QPushButton("Create User...")
        add_u_btn.setObjectName("PrimaryBtn")
        add_u_btn.clicked.connect(self._create_user)
        rst_pw_btn = QPushButton("Reset Password...")
        rst_pw_btn.clicked.connect(self._reset_password)
        u_hdr.addWidget(u_lbl)
        u_hdr.addStretch(1)
        u_hdr.addWidget(add_u_btn)
        u_hdr.addWidget(rst_pw_btn)
        lay.addLayout(u_hdr)

        self.users_table = QTableWidget(0, 5)
        self.users_table.setHorizontalHeaderLabels(["ID", "Username", "Full Name", "Role", "Active"])
        self.users_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.users_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.users_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.users_table.setMinimumHeight(170)
        lay.addWidget(self.users_table)

        self.tabs.addTab(self._scrollable(w), "Fraud Rules & Users")

    def update_permissions(self) -> None:
        user = self.controller.current_user
        is_admin = bool(user and user.has_permission(Permission.MANAGE_SETTINGS))
        self.stack.setCurrentIndex(1 if is_admin else 0)
        if is_admin:
            self._refresh_users_table()

    def load_from_config(self) -> None:
        c = self.controller.config
        self.transport_combo.setCurrentText(c.transport_mode)
        self.port_combo.setCurrentText(c.serial_port)
        self.baud_combo.setCurrentText(str(c.baud_rate))
        self.parity_combo.setCurrentText(c.parity)
        self.databits_combo.setCurrentText(str(c.data_bits))
        self.stopbits_combo.setCurrentText(str(c.stop_bits))
        self.tcp_host_edit.setText(c.tcp_host)
        self.tcp_port_spin.setValue(int(c.tcp_port))

        idx = self.parser_combo.findData(c.parser_name)
        if idx >= 0:
            self.parser_combo.setCurrentIndex(idx)
        self.sample_line_edit.setText(c.custom_sample_line)
        self.custom_regex_edit.setText(c.custom_regex)
        self.custom_stable_edit.setText(c.custom_stable_token)

        self.stab_duration_spin.setValue(c.stability_duration_sec)
        self.stab_tol_spin.setValue(c.stability_tolerance_kg)
        self.min_readings_spin.setValue(c.min_consecutive_readings)
        self.use_flag_chk.setChecked(c.use_indicator_stable_flag)
        self.trigger_weight_spin.setValue(c.min_trigger_weight_kg)
        self.zero_thresh_spin.setValue(c.zero_return_threshold_kg)
        self.def_dir_combo.setCurrentText(c.default_trip_direction)
        self.auto_cap_chk.setChecked(c.auto_capture_enabled)

        self.cam_enabled_chk.setChecked(c.camera_enabled)
        self.cam_source_edit.setText(c.camera_source)
        self.anpr_enabled_chk.setChecked(c.anpr_enabled)
        self.anpr_backend_combo.setCurrentText(c.anpr_backend)
        self.save_photo_chk.setChecked(c.save_photo_on_weighment)

        self.comp_name_edit.setText(c.company_name)
        self.comp_addr_edit.setText(c.company_address)
        self.comp_phone_edit.setText(c.company_phone)
        self.comp_gst_edit.setText(c.company_gstin)
        self.wb_name_edit.setText(c.weighbridge_name)
        self.unit_combo.setCurrentText(c.default_unit)
        self.excel_rot_combo.setCurrentText(c.excel_rotation_mode)
        self.excel_prefix_edit.setText(c.excel_filename_prefix)
        self.excel_dir_edit.setText(c.excel_output_dir or str(self.controller.paths.excel_dir))
        self.backup_dir_edit.setText(c.backup_dir or str(self.controller.paths.backup_dir))
        self.auto_backup_chk.setChecked(c.auto_backup_enabled)
        self.backup_hour_spin.setValue(int(c.backup_hour))
        self.backup_ret_spin.setValue(int(c.backup_retention_days))
        self.autostart_chk.setChecked(c.auto_start_windows)
        self.min_tray_chk.setChecked(c.minimize_to_tray)
        self.start_min_chk.setChecked(c.start_minimized)

        self.tare_dev_kg.setValue(c.tare_deviation_kg)
        self.tare_dev_pct.setValue(c.tare_deviation_pct)
        self.def_cap_kg.setValue(c.default_max_capacity_kg)
        self.repeat_min.setValue(int(c.repeat_weighment_minutes))
        self.stale_hrs.setValue(c.stale_pending_hours)
        self.drift_kg.setValue(c.drift_threshold_kg)
        self.jump_kg.setValue(c.jump_threshold_kg)
        self.op_hrs_chk.setChecked(c.operating_hours_enabled)
        self.op_start_edit.setText(c.operating_start_hour)
        self.op_end_edit.setText(c.operating_end_hour)
        self.sound_chk.setChecked(c.sound_alert_enabled)

    def _build_draft_config(self) -> AppConfig:
        return replace(
            self.controller.config,
            transport_mode=self.transport_combo.currentText(),
            serial_port=self.port_combo.currentText().split(" - ")[0].strip(),
            baud_rate=int(self.baud_combo.currentText()),
            parity=self.parity_combo.currentText(),
            data_bits=int(self.databits_combo.currentText()),
            stop_bits=float(self.stopbits_combo.currentText()),
            tcp_host=self.tcp_host_edit.text().strip(),
            tcp_port=int(self.tcp_port_spin.value()),
            parser_name=str(self.parser_combo.currentData() or "st_gs"),
            custom_sample_line=self.sample_line_edit.text(),
            custom_regex=self.custom_regex_edit.text(),
            custom_stable_token=self.custom_stable_edit.text(),
            stability_duration_sec=self.stab_duration_spin.value(),
            stability_tolerance_kg=self.stab_tol_spin.value(),
            min_consecutive_readings=self.min_readings_spin.value(),
            use_indicator_stable_flag=self.use_flag_chk.isChecked(),
            min_trigger_weight_kg=self.trigger_weight_spin.value(),
            zero_return_threshold_kg=self.zero_thresh_spin.value(),
            default_trip_direction=self.def_dir_combo.currentText(),
            auto_capture_enabled=self.auto_cap_chk.isChecked(),
            camera_enabled=self.cam_enabled_chk.isChecked(),
            camera_source=self.cam_source_edit.text().strip(),
            anpr_enabled=self.anpr_enabled_chk.isChecked(),
            anpr_backend=self.anpr_backend_combo.currentText(),
            save_photo_on_weighment=self.save_photo_chk.isChecked(),
            company_name=self.comp_name_edit.text().strip(),
            company_address=self.comp_addr_edit.text().strip(),
            company_phone=self.comp_phone_edit.text().strip(),
            company_gstin=self.comp_gst_edit.text().strip(),
            weighbridge_name=self.wb_name_edit.text().strip(),
            default_unit=self.unit_combo.currentText(),
            excel_rotation_mode=self.excel_rot_combo.currentText(),
            excel_filename_prefix=self.excel_prefix_edit.text().strip() or "WeighBridge_Log",
            excel_output_dir=self.excel_dir_edit.text().strip(),
            backup_dir=self.backup_dir_edit.text().strip(),
            auto_backup_enabled=self.auto_backup_chk.isChecked(),
            backup_hour=self.backup_hour_spin.value(),
            backup_retention_days=self.backup_ret_spin.value(),
            auto_start_windows=self.autostart_chk.isChecked(),
            minimize_to_tray=self.min_tray_chk.isChecked(),
            start_minimized=self.start_min_chk.isChecked(),
            tare_deviation_kg=self.tare_dev_kg.value(),
            tare_deviation_pct=self.tare_dev_pct.value(),
            default_max_capacity_kg=self.def_cap_kg.value(),
            repeat_weighment_minutes=self.repeat_min.value(),
            stale_pending_hours=self.stale_hrs.value(),
            drift_threshold_kg=self.drift_kg.value(),
            jump_threshold_kg=self.jump_kg.value(),
            operating_hours_enabled=self.op_hrs_chk.isChecked(),
            operating_start_hour=self.op_start_edit.text().strip(),
            operating_end_hour=self.op_end_edit.text().strip(),
            sound_alert_enabled=self.sound_chk.isChecked(),
        )

    def _save_all(self) -> None:
        new_cfg = self._build_draft_config()
        self.controller.reload_config(new_cfg)
        self.config_applied.emit()
        QMessageBox.information(self, "Saved", "Settings saved and active services reloaded.")

    def _refresh_com_ports(self) -> None:
        cur = self.port_combo.currentText()
        self.port_combo.clear()
        ports = SerialTransport.list_available_ports()
        for dev, label in ports:
            self.port_combo.addItem(label, userData=dev)
        if not ports:
            self.port_combo.addItem("COM1")
        if cur:
            self.port_combo.setCurrentText(cur)

    def _test_connection(self) -> None:
        draft = self._build_draft_config()
        self.raw_console.appendPlainText(f"--- Probing {draft.transport_mode.upper()} connection... ---")
        self.test_conn_btn.setEnabled(False)
        self._probe_worker = _ConnectionProbeWorker(draft, self)
        self._probe_worker.finished_probe.connect(self._on_probe_finished)
        self._probe_worker.start()

    def _on_probe_finished(self, ok: bool, samples: list, msg: str) -> None:
        self.test_conn_btn.setEnabled(True)
        self.raw_console.appendPlainText(f"[{'OK' if ok else 'ERROR'}] {msg}")
        for raw, parsed in samples:
            clean_raw = raw.replace("\x02", "<STX>").replace("\x03", "<ETX>")
            if parsed.valid:
                self.raw_console.appendPlainText(
                    f"  RAW: {clean_raw!r}  -->  {parsed.weight_kg:,.1f} kg (stable={parsed.is_stable_flag})"
                )
            else:
                self.raw_console.appendPlainText(f"  RAW: {clean_raw!r}  -->  PARSE ERR: {parsed.error}")
        if ok and not samples:
            self.raw_console.appendPlainText("  Connected, but no frames arrived within 2s (check baud rate or continuous output).")

    def _toggle_live_raw(self, checked: bool) -> None:
        self._live_stream_active = checked
        if checked:
            self.raw_console.appendPlainText("--- Live raw monitor started ---")

    def on_raw_line_received(self, raw_line: str, parsed) -> None:
        if not self._live_stream_active:
            return
        clean = raw_line.replace("\x02", "<STX>").replace("\x03", "<ETX>")
        status = f"{parsed.weight_kg:,.1f} kg" if parsed.valid else f"ERR: {parsed.error}"
        self.raw_console.appendPlainText(f"{clean}  ==>  {status}")

    def _auto_detect_regex(self) -> None:
        sample = self.sample_line_edit.text()
        try:
            suggestion = auto_detect_pattern(sample)
        except Exception as exc:
            QMessageBox.warning(self, "Auto-Detect Failed", str(exc))
            return
        self.custom_regex_edit.setText(suggestion.regex)
        self.custom_stable_edit.setText(suggestion.stable_token)
        idx = self.parser_combo.findData("custom_regex")
        if idx >= 0:
            self.parser_combo.setCurrentIndex(idx)
        p = suggestion.preview
        self.parser_preview_lbl.setText(
            f"{suggestion.explanation}\nExtracted: weight={p.weight_kg:,.2f} kg | unit={p.unit} | stable={p.is_stable_flag}"
        )

    def _test_custom_regex(self) -> None:
        parser = CustomRegexParser(self.custom_regex_edit.text(), self.custom_stable_edit.text())
        p = parser.parse(self.sample_line_edit.text())
        if p.valid:
            self.parser_preview_lbl.setText(
                f"MATCH OK -> {p.weight_kg:,.2f} kg (raw={p.raw_value}, unit={p.unit}, stable={p.is_stable_flag})"
            )
        else:
            self.parser_preview_lbl.setText(f"NO MATCH -> {p.error}")

    def _browse_dir(self, target_edit: QLineEdit) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Choose Folder", target_edit.text() or str(Path.home()))
        if chosen:
            target_edit.setText(chosen)

    def _sync_excel_now(self) -> None:
        res = self.controller.excel_exporter.sync_pending()
        QMessageBox.information(
            self,
            "Excel Sync",
            f"Synced: {res.synced_count}\nPending: {res.pending_count}\n" + (res.error_message or "Up to date."),
        )

    def _run_backup_now(self) -> None:
        try:
            dest = self.controller.backup_service.run_backup_now(Path(self.backup_dir_edit.text()))
            QMessageBox.information(self, "Backup Complete", f"Backup created at:\n{dest}")
        except Exception as exc:
            QMessageBox.critical(self, "Backup Failed", str(exc))

    def _refresh_users_table(self) -> None:
        users = self.controller.user_repo.list_users()
        self.users_table.setRowCount(len(users))
        for i, u in enumerate(users):
            for c, val in enumerate(
                [str(u["id"]), u["username"], u["full_name"], u["role"], "Yes" if u["active"] else "No"]
            ):
                self.users_table.setItem(i, c, QTableWidgetItem(val))

    def _create_user(self) -> None:
        if not self.controller.current_user:
            return
        uname, ok = QInputDialog.getText(self, "Create User", "Username:")
        if not ok or not uname.strip():
            return
        full_name, ok = QInputDialog.getText(self, "Create User", "Full Name:")
        if not ok:
            return
        role, ok = QInputDialog.getItem(
            self, "Create User", "Role:", [Role.OPERATOR.value, Role.VIEWER.value, Role.ADMIN.value], 0, False
        )
        if not ok:
            return
        pwd, ok = QInputDialog.getText(self, "Create User", "Password:", QLineEdit.EchoMode.Password)
        if not ok or not pwd:
            return
        try:
            self.controller.user_repo.create_user(uname, full_name or uname, role, pwd, self.controller.current_user)
            self._refresh_users_table()
        except Exception as exc:
            QMessageBox.critical(self, "Create User Failed", str(exc))

    def _reset_password(self) -> None:
        if not self.controller.current_user:
            return
        row = self.users_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Select User", "Select a user row first.")
            return
        uid = int(self.users_table.item(row, 0).text())
        uname = self.users_table.item(row, 1).text()
        pwd, ok = QInputDialog.getText(
            self, "Reset Password", f"New password for {uname}:", QLineEdit.EchoMode.Password
        )
        if not ok or not pwd:
            return
        self.controller.user_repo.reset_password(uid, pwd, self.controller.current_user)
        QMessageBox.information(self, "Updated", f"Password updated for {uname}.")

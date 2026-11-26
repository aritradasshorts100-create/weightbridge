"""Main Application Window with System Tray, Header Bar, Sidebar, Fraud Alerts, and Pages."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QStatusBar,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from weighbridge.auth.security import UserSession
from weighbridge.excel import ExcelSyncResult
from weighbridge.services.app_controller import AppController
from weighbridge.ui.login_dialog import LoginDialog
from weighbridge.ui.pages import (
    AuditPage,
    DashboardPage,
    FlaggedPage,
    MasterDataPage,
    PendingPage,
    ReportsPage,
    SettingsPage,
)
from weighbridge.ui.styles import create_app_icon


class MainWindow(QMainWindow):
    """Top-level WeighBridge Auto Logger window with system tray and multi-page navigation."""

    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.controller = controller
        self._force_quit = False

        self.setWindowTitle("WeighBridge Auto Logger")
        self.setWindowIcon(create_app_icon())
        self.resize(1340, 840)
        self.setMinimumSize(1024, 700)

        root = QWidget()
        root.setObjectName("RootCanvas")
        self.setCentralWidget(root)
        root_lay = QHBoxLayout(root)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # --- Sidebar ---
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(230)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(12, 16, 12, 16)
        sb_lay.setSpacing(6)

        brand = QLabel("WEIGHBRIDGE\nAUTO LOGGER")
        brand.setStyleSheet("color:#FFFFFF;font-size:18px;font-weight:800;padding:8px 8px 14px 8px;")
        sb_lay.addWidget(brand)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}

        nav_items = [
            ("dashboard", "Live Weighbridge"),
            ("pending", "Pending Trucks"),
            ("flagged", "Flagged Records"),
            ("reports", "Reports & History"),
            ("master", "Master Data"),
            ("audit", "Audit Log"),
            ("settings", "Settings (Admin)"),
        ]
        for idx, (key, label) in enumerate(nav_items):
            btn = QPushButton(label)
            btn.setObjectName("NavButton")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, k=key: self.navigate_to(k))
            self.nav_group.addButton(btn, idx)
            self.nav_buttons[key] = btn
            sb_lay.addWidget(btn)

        sb_lay.addStretch(1)

        self.tray_btn = QPushButton("Minimize to Tray")
        self.tray_btn.setObjectName("DarkBtn")
        self.tray_btn.clicked.connect(self._hide_to_tray)
        sb_lay.addWidget(self.tray_btn)

        root_lay.addWidget(sidebar)

        # --- Main Content Column ---
        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        # Header Bar
        header = QFrame()
        header.setObjectName("HeaderBar")
        header.setFixedHeight(60)
        h_lay = QHBoxLayout(header)
        h_lay.setContentsMargins(18, 8, 18, 8)
        h_lay.setSpacing(12)

        self.company_lbl = QLabel(controller.config.company_name)
        self.company_lbl.setStyleSheet("font-size:16px;font-weight:700;color:#0F172A;")
        self.conn_pill = QLabel("CONNECTING...")
        self.conn_pill.setStyleSheet(
            "background:#FEF3C7;color:#92400E;padding:6px 12px;border-radius:12px;font-weight:700;font-size:12px;"
        )
        self.clock_lbl = QLabel("")
        self.clock_lbl.setStyleSheet("color:#475569;font-weight:600;font-size:13px;")
        self.user_lbl = QLabel("User: -")
        self.user_lbl.setStyleSheet("font-weight:700;color:#0F172A;")
        self.switch_user_btn = QPushButton("Switch User")
        self.switch_user_btn.setMinimumHeight(36)
        self.switch_user_btn.clicked.connect(self._switch_user)

        h_lay.addWidget(self.company_lbl)
        h_lay.addStretch(1)
        h_lay.addWidget(self.conn_pill)
        h_lay.addWidget(self.clock_lbl)
        h_lay.addWidget(self.user_lbl)
        h_lay.addWidget(self.switch_user_btn)
        right_col.addWidget(header)

        # Red Fraud Alert Banner (shown on anomaly detection)
        self.alert_banner = QFrame()
        self.alert_banner.setObjectName("AlertBanner")
        self.alert_banner.setVisible(False)
        ab_lay = QHBoxLayout(self.alert_banner)
        ab_lay.setContentsMargins(16, 10, 16, 10)
        self.alert_text = QLabel("")
        self.alert_text.setWordWrap(True)
        self.alert_text.setStyleSheet("color:#991B1B;font-weight:800;font-size:14px;")
        review_btn = QPushButton("Review Flagged")
        review_btn.setObjectName("DangerBtn")
        review_btn.clicked.connect(lambda: self.navigate_to("flagged"))
        dismiss_btn = QPushButton("Dismiss")
        dismiss_btn.clicked.connect(lambda: self.alert_banner.setVisible(False))
        ab_lay.addWidget(self.alert_text, 1)
        ab_lay.addWidget(review_btn)
        ab_lay.addWidget(dismiss_btn)
        right_col.addWidget(self.alert_banner)

        # Stacked Pages
        self.stack = QStackedWidget()
        self.dashboard_page = DashboardPage(controller)
        self.pending_page = PendingPage(controller)
        self.flagged_page = FlaggedPage(controller)
        self.reports_page = ReportsPage(controller)
        self.master_page = MasterDataPage(controller)
        self.audit_page = AuditPage(controller)
        self.settings_page = SettingsPage(controller)

        self.page_map: dict[str, int] = {
            "dashboard": self.stack.addWidget(self.dashboard_page),
            "pending": self.stack.addWidget(self.pending_page),
            "flagged": self.stack.addWidget(self.flagged_page),
            "reports": self.stack.addWidget(self.reports_page),
            "master": self.stack.addWidget(self.master_page),
            "audit": self.stack.addWidget(self.audit_page),
            "settings": self.stack.addWidget(self.settings_page),
        }
        right_col.addWidget(self.stack, 1)
        root_lay.addLayout(right_col, 1)

        # Status bar
        self.status_bar = QStatusBar()
        self.setStatusBar(self.status_bar)
        self.excel_status_lbl = QLabel("Excel Sync: Ready")
        self.status_bar.addPermanentWidget(self.excel_status_lbl)

        self._setup_tray()
        self._connect_signals()

        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(1000)
        self._clock_timer.timeout.connect(self._update_clock)
        self._clock_timer.start()
        self._update_clock()

        self.navigate_to("dashboard")
        self._on_user_changed(controller.current_user)

    def _setup_tray(self) -> None:
        self.tray_icon = QSystemTrayIcon(create_app_icon(), self)
        self.tray_icon.setToolTip("WeighBridge Auto Logger — Running")
        menu = QMenu(self)
        open_act = QAction("Open WeighBridge Dashboard", self)
        open_act.triggered.connect(self._restore_from_tray)
        backup_act = QAction("Run Backup Now", self)
        backup_act.triggered.connect(self._tray_backup)
        quit_act = QAction("Exit Application", self)
        quit_act.triggered.connect(self.quit_application)
        menu.addAction(open_act)
        menu.addAction(backup_act)
        menu.addSeparator()
        menu.addAction(quit_act)
        self.tray_icon.setContextMenu(menu)
        self.tray_icon.activated.connect(
            lambda reason: self._restore_from_tray()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None
        )
        self.tray_icon.show()

    def _connect_signals(self) -> None:
        c = self.controller
        c.reading_updated.connect(self.dashboard_page.on_reading_updated)
        c.raw_line_received.connect(self.settings_page.on_raw_line_received)
        c.connection_changed.connect(self._on_connection_changed)
        c.weighment_recorded.connect(self._on_weighment_recorded)
        c.fraud_alert.connect(self._on_fraud_alert)
        c.excel_sync_updated.connect(self._on_excel_sync)
        c.anpr_captured.connect(self.dashboard_page.on_anpr_captured)
        c.vehicle_needed_for_capture.connect(self.dashboard_page.on_vehicle_needed)
        c.user_changed.connect(self._on_user_changed)
        c.status_toast.connect(lambda lvl, msg: self.status_bar.showMessage(f"[{lvl.upper()}] {msg}", 8000))

        self.pending_page.select_for_second_weighment.connect(self._load_vehicle_to_dashboard)
        self.master_page.master_data_changed.connect(self.dashboard_page.refresh_master_lists)
        self.settings_page.config_applied.connect(self._on_config_applied)

    def navigate_to(self, page_key: str) -> None:
        if page_key not in self.page_map:
            return
        self.nav_buttons[page_key].setChecked(True)
        self.stack.setCurrentIndex(self.page_map[page_key])

        if page_key == "dashboard":
            self.dashboard_page.refresh_tables()
        elif page_key == "pending":
            self.pending_page.refresh()
        elif page_key == "flagged":
            self.flagged_page.refresh()
        elif page_key == "reports":
            self.reports_page.refresh()
        elif page_key == "master":
            self.master_page.refresh()
        elif page_key == "audit":
            self.audit_page.refresh()
        elif page_key == "settings":
            self.settings_page.load_from_config()
            self.settings_page.update_permissions()

    def _load_vehicle_to_dashboard(self, vehicle_no: str) -> None:
        self.dashboard_page.select_vehicle(vehicle_no)
        self.navigate_to("dashboard")

    def _on_config_applied(self) -> None:
        self.company_lbl.setText(self.controller.config.company_name)
        self.dashboard_page.refresh_config()

    def _on_connection_changed(self, connected: bool, message: str) -> None:
        if connected:
            self.conn_pill.setText(f"CONNECTED: {message}")
            self.conn_pill.setStyleSheet(
                "background:#DCFCE7;color:#166534;padding:6px 12px;border-radius:12px;font-weight:700;font-size:12px;"
            )
        else:
            self.conn_pill.setText(f"DISCONNECTED: {message}")
            self.conn_pill.setStyleSheet(
                "background:#FEE2E2;color:#991B1B;padding:6px 12px;border-radius:12px;font-weight:700;font-size:12px;"
            )

    def _on_weighment_recorded(self, outcome) -> None:
        self.dashboard_page.on_weighment_recorded(outcome)
        self.pending_page.refresh()
        self.flagged_page.refresh()
        self.reports_page.refresh()
        self.audit_page.refresh()
        w = outcome.weighment
        if outcome.stage == "FIRST_WEIGHMENT_OPEN":
            self.status_bar.showMessage(
                f"Weight 1 recorded for {w['vehicle_no']} ({w['ticket_no']}): {w['weight_1_kg']:,.0f} kg", 8000
            )
        else:
            self.status_bar.showMessage(
                f"Completed {w['ticket_no']} ({w['vehicle_no']}) — Net: {w['net_weight_kg']:,.0f} kg", 10000
            )

    def _on_fraud_alert(self, weighment: dict[str, Any], reasons: list[str]) -> None:
        self.alert_text.setText(
            f"FRAUD / ANOMALY ALERT — {weighment['ticket_no']} ({weighment['vehicle_no']}): "
            + " | ".join(reasons)
        )
        self.alert_banner.setVisible(True)
        if self.tray_icon.isVisible():
            self.tray_icon.showMessage(
                f"Anomaly Flagged: {weighment['ticket_no']}",
                f"{weighment['vehicle_no']}: " + (reasons[0] if reasons else "Check Flagged Records"),
                QSystemTrayIcon.MessageIcon.Warning,
                5000,
            )

    def _on_excel_sync(self, result: ExcelSyncResult) -> None:
        if result.error_message:
            self.excel_status_lbl.setText(f"Excel Sync Pending ({result.pending_count}): {result.error_message}")
            self.excel_status_lbl.setStyleSheet("color:#B45309;font-weight:700;")
        elif result.pending_count == 0:
            self.excel_status_lbl.setText("Excel Sync: Up to date")
            self.excel_status_lbl.setStyleSheet("color:#166534;font-weight:600;")
        else:
            self.excel_status_lbl.setText(f"Excel Sync: {result.pending_count} buffered")

    def _on_user_changed(self, session: UserSession | None) -> None:
        if session:
            self.user_lbl.setText(f"{session.full_name} ({session.role.value})")
        else:
            self.user_lbl.setText("Not signed in")
        self.dashboard_page.update_permissions()
        self.pending_page.update_permissions()
        self.flagged_page.update_permissions()
        self.reports_page.update_permissions()
        self.master_page.update_permissions()
        self.settings_page.update_permissions()

    def _switch_user(self) -> None:
        dlg = LoginDialog(self.controller.user_repo, parent=self)
        if dlg.exec() == LoginDialog.DialogCode.Accepted and dlg.session:
            self.controller.set_current_user(dlg.session)

    def _update_clock(self) -> None:
        self.clock_lbl.setText(datetime.now().strftime("%d-%b-%Y  %H:%M:%S"))

    def _hide_to_tray(self) -> None:
        self.hide()
        self.tray_icon.showMessage(
            "WeighBridge Auto Logger",
            "Running in the background and recording weighments automatically.",
            QSystemTrayIcon.MessageIcon.Information,
            3000,
        )

    def _restore_from_tray(self) -> None:
        self.showNormal()
        self.activateWindow()
        self.raise_()

    def _tray_backup(self) -> None:
        dest = self.controller.backup_service.run_backup_now()
        self.tray_icon.showMessage("Backup Complete", str(dest), QSystemTrayIcon.MessageIcon.Information, 4000)

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self._force_quit and self.controller.config.minimize_to_tray and self.tray_icon.isVisible():
            event.ignore()
            self._hide_to_tray()
            return
        self.controller.stop_services()
        self.tray_icon.hide()
        event.accept()

    def quit_application(self) -> None:
        self._force_quit = True
        self.controller.stop_services()
        self.tray_icon.hide()
        QApplication.quit()

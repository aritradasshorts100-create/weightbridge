"""Application controller orchestrating hardware, state machine, ANPR, DB, Excel, PDF, and alerts."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import sys
import threading
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from weighbridge.auth.security import Permission, Role, UserSession
from weighbridge.config import AppConfig, AppPaths
from weighbridge.db import (
    AuditRepository,
    Database,
    MasterDataRepository,
    UserRepository,
    WeighmentRepository,
    normalize_vehicle_no,
)
from weighbridge.excel import ExcelExporter, ExcelSyncResult, ExcelSyncWorker
from weighbridge.fraud import FraudDetector
from weighbridge.hardware import ScaleReaderService
from weighbridge.parsers.base import ParsedReading
from weighbridge.reports import generate_weighment_slip_pdf
from weighbridge.services.backup_service import BackupService
from weighbridge.services.windows_startup import set_autostart_enabled
from weighbridge.vision import AnprResult, AnprService
from weighbridge.workflow import (
    ScaleState,
    ScaleStateTransition,
    StabilityDetector,
    WeighmentEngine,
    WeighmentOutcome,
    WeighmentStateMachine,
)

logger = logging.getLogger("weighbridge.controller")


class AppController(QObject):
    """Thread-safe Qt bridge coordinating all backend services and UI updates."""

    reading_updated = Signal(object, object)  # ParsedReading, ScaleStateTransition
    raw_line_received = Signal(str, object)  # raw_line, ParsedReading
    connection_changed = Signal(bool, str)
    weighment_recorded = Signal(object)  # WeighmentOutcome
    fraud_alert = Signal(dict, list)  # weighment dict, list[str] reasons
    excel_sync_updated = Signal(object)  # ExcelSyncResult
    anpr_captured = Signal(object)  # AnprResult
    vehicle_needed_for_capture = Signal(int, float, str)  # event_id, weight_kg, photo_path
    user_changed = Signal(object)  # UserSession | None
    status_toast = Signal(str, str)  # level ("info"|"warn"|"error"), message

    def __init__(
        self,
        config: AppConfig,
        paths: AppPaths,
        db: Database,
        current_user: UserSession | None = None,
    ) -> None:
        super().__init__()
        self.config = config
        self.paths = paths
        self.db = db

        self.audit_repo = AuditRepository(db)
        self.user_repo = UserRepository(db, self.audit_repo)
        self.master_repo = MasterDataRepository(db, self.audit_repo)
        self.weighment_repo = WeighmentRepository(db, self.audit_repo)
        self.fraud_detector = FraudDetector(config, self.weighment_repo)
        self.engine = WeighmentEngine(
            config=config,
            weighment_repo=self.weighment_repo,
            master_repo=self.master_repo,
            audit_repo=self.audit_repo,
            fraud_detector=self.fraud_detector,
        )
        self.excel_exporter = ExcelExporter(config, paths.excel_dir, self.weighment_repo)
        self.excel_worker = ExcelSyncWorker(
            exporter=self.excel_exporter,
            interval_sec=config.excel_sync_interval_sec,
            on_sync_result=self._on_excel_sync,
        )
        self.backup_service = BackupService(db, paths, config)
        self.anpr_service = AnprService(
            paths.photos_dir,
            camera_source=config.camera_source,
            backend=config.anpr_backend,
        )

        self.stability_detector = self._build_stability_detector(config)
        self.state_machine = self._build_state_machine(config, self.stability_detector)
        self.scale_service = ScaleReaderService(
            config=config,
            on_reading=self._on_scale_reading,
            on_raw_line=self._on_raw_line,
            on_status=self._on_scale_status,
        )

        self.current_user: UserSession | None = current_user
        self._active_lock = threading.RLock()
        self._active_vehicle_no: str = ""
        self._active_party: str = ""
        self._active_material: str = ""
        self._active_direction: str = config.default_trip_direction
        self._active_use_stored_tare: bool | None = None
        self._last_captured_weighment_id: int | None = None
        self._last_drift_flagged: bool = False

    def _build_stability_detector(self, cfg: AppConfig) -> StabilityDetector:
        return StabilityDetector(
            duration_sec=cfg.stability_duration_sec,
            tolerance_kg=cfg.stability_tolerance_kg,
            min_readings=cfg.min_consecutive_readings,
            use_indicator_flag=cfg.use_indicator_stable_flag,
            min_trigger_weight_kg=cfg.min_trigger_weight_kg,
            jump_threshold_kg=cfg.jump_threshold_kg,
        )

    def _build_state_machine(self, cfg: AppConfig, detector: StabilityDetector) -> WeighmentStateMachine:
        return WeighmentStateMachine(
            stability_detector=detector,
            min_trigger_weight_kg=cfg.min_trigger_weight_kg,
            zero_return_threshold_kg=cfg.zero_return_threshold_kg,
            zero_return_duration_sec=cfg.zero_return_duration_sec,
            auto_capture_enabled=cfg.auto_capture_enabled,
        )

    def start_services(self) -> None:
        self.excel_worker.start()
        self.backup_service.start()
        self.scale_service.start()

    def stop_services(self) -> None:
        self.scale_service.stop()
        self.excel_worker.stop()
        self.backup_service.stop()

    def set_current_user(self, session: UserSession | None) -> None:
        self.current_user = session
        if session:
            self.audit_repo.log(
                session.username,
                session.role.value,
                "USER_LOGIN",
                "session",
                session.username,
                new_value={"role": session.role.value},
                reason="Interactive user login",
            )
        self.user_changed.emit(session)

    def set_active_trip_context(
        self,
        vehicle_no: str,
        party_name: str = "",
        material_name: str = "",
        direction: str = "AUTO",
        use_stored_tare: bool | None = None,
    ) -> None:
        with self._active_lock:
            self._active_vehicle_no = normalize_vehicle_no(vehicle_no)
            self._active_party = party_name.strip()
            self._active_material = material_name.strip()
            self._active_direction = direction.strip().upper() or "AUTO"
            self._active_use_stored_tare = use_stored_tare

    def get_active_trip_context(self) -> dict[str, Any]:
        with self._active_lock:
            return {
                "vehicle_no": self._active_vehicle_no,
                "party_name": self._active_party,
                "material_name": self._active_material,
                "direction": self._active_direction,
                "use_stored_tare": self._active_use_stored_tare,
            }

    def reload_config(self, new_cfg: AppConfig) -> None:
        new_cfg.save(self.paths.config_file)
        self.config = new_cfg
        self.paths = AppPaths.from_root(self.paths.root, new_cfg)
        self.fraud_detector.config = new_cfg
        self.engine.config = new_cfg
        self.excel_exporter.config = new_cfg
        self.excel_exporter.excel_dir = self.paths.excel_dir
        self.backup_service.config = new_cfg
        self.backup_service.paths = self.paths
        self.anpr_service.camera_source = new_cfg.camera_source
        self.anpr_service.backend = new_cfg.anpr_backend
        self.anpr_service.photos_dir = self.paths.photos_dir

        self.stability_detector = self._build_stability_detector(new_cfg)
        self.state_machine = self._build_state_machine(new_cfg, self.stability_detector)
        self.scale_service.apply_config(new_cfg)
        set_autostart_enabled(new_cfg.auto_start_windows)

        if self.current_user:
            self.audit_repo.log(
                self.current_user.username,
                self.current_user.role.value,
                "UPDATE_SETTINGS",
                "config",
                "app_config",
                new_value={"transport_mode": new_cfg.transport_mode, "parser": new_cfg.parser_name},
                reason="Admin saved configuration",
            )
        self.status_toast.emit("info", "Settings saved and applied.")

    # --- Scale callbacks (executed in ScaleReaderThread) ---
    def _on_raw_line(self, raw_line: str, reading: ParsedReading) -> None:
        self.raw_line_received.emit(raw_line, reading)

    def _on_scale_status(self, connected: bool, message: str) -> None:
        self.connection_changed.emit(connected, message)

    def _on_excel_sync(self, result: ExcelSyncResult) -> None:
        self.excel_sync_updated.emit(result)

    def _on_scale_reading(self, reading: ParsedReading) -> None:
        transition = self.state_machine.process_reading(reading)
        self.reading_updated.emit(reading, transition)

        if transition.capture_triggered and transition.captured_weight_kg is not None:
            self._handle_auto_capture(reading, transition)
        elif (
            transition.state == ScaleState.WAIT_DEPARTURE
            and transition.stability.drift_from_locked_kg > self.config.drift_threshold_kg
            and not self._last_drift_flagged
        ):
            self._last_drift_flagged = True
            self.status_toast.emit(
                "warn",
                f"Post-stable drift alert: weight shifted by {transition.stability.drift_from_locked_kg:,.1f} kg before departure!",
            )
        elif transition.truck_departed:
            self._last_captured_weighment_id = None
            self._last_drift_flagged = False

    def _handle_auto_capture(self, reading: ParsedReading, transition: ScaleStateTransition) -> None:
        weight_kg = float(transition.captured_weight_kg or reading.weight_kg)
        ctx = self.get_active_trip_context()
        vehicle_no = ctx["vehicle_no"]
        photo_path = ""

        # Optional Camera + ANPR capture
        if self.config.camera_enabled or self.config.save_photo_on_weighment:
            should_capture_cam = self.config.camera_enabled or (
                self.config.transport_mode == "simulator" and self.config.save_photo_on_weighment
            )
            if should_capture_cam:
                anpr_res = self.anpr_service.capture_and_recognize(
                    tag=vehicle_no or "AUTO",
                    weight_kg=weight_kg,
                    simulated_plate=vehicle_no or "MH12AB1234",
                    run_ocr=self.config.anpr_enabled,
                )
                self.anpr_captured.emit(anpr_res)
                if anpr_res.photo_path:
                    photo_path = anpr_res.photo_path
                if self.config.anpr_enabled and anpr_res.vehicle_no and not vehicle_no:
                    vehicle_no = anpr_res.vehicle_no

        # Always persist raw scale event to SQLite first so nothing can ever be lost
        event_id = self.weighment_repo.record_scale_event(
            weight_kg=weight_kg,
            raw_line=reading.raw_line,
            jump_detected=transition.stability.jump_detected,
            jump_detail=transition.stability.jump_detail,
            vehicle_no=vehicle_no,
            photo_path=photo_path,
        )

        if not vehicle_no:
            self.vehicle_needed_for_capture.emit(event_id, weight_kg, photo_path)
            self.status_toast.emit(
                "warn",
                f"Stable weight {weight_kg:,.0f} kg captured (Event #{event_id}). Select or enter Vehicle No to assign.",
            )
            return

        actor = self.current_user or UserSession(0, "auto_scale", "Auto Scale Service", Role.OPERATOR)
        if not actor.has_permission(Permission.WEIGH_TRUCK):
            # Even if Viewer is logged in on screen, hardware auto-capture still logs safely as system auto_scale
            actor = UserSession(0, "auto_scale", "Auto Scale Service", Role.OPERATOR)

        outcome = self.engine.process_capture(
            vehicle_no=vehicle_no,
            weight_kg=weight_kg,
            actor=actor,
            party_name=ctx["party_name"],
            material_name=ctx["material_name"],
            direction=ctx["direction"],
            use_stored_tare_override=ctx["use_stored_tare"],
            source="AUTO",
            photo_path=photo_path,
            raw_line=reading.raw_line,
            stable_locked_kg=weight_kg,
            jump_detected=transition.stability.jump_detected,
            jump_detail=transition.stability.jump_detail,
            extra_drift_kg=transition.stability.drift_from_locked_kg,
        )
        self.weighment_repo.link_scale_event(event_id, int(outcome.weighment["id"]), vehicle_no)
        self._finalize_outcome_side_effects(outcome)

    def bind_pending_scale_event(
        self,
        event_id: int,
        vehicle_no: str,
        party_name: str = "",
        material_name: str = "",
        direction: str = "AUTO",
        use_stored_tare: bool | None = None,
    ) -> WeighmentOutcome:
        """Bind a captured scale event (e.g. when ANPR had no plate) to a vehicle number."""
        with self.db.transaction() as conn:
            ev = conn.execute("SELECT * FROM scale_events WHERE id = ?", (event_id,)).fetchone()
            if not ev:
                raise ValueError(f"Scale event #{event_id} not found.")
        actor = self.current_user or UserSession(0, "auto_scale", "Auto Scale Service", Role.OPERATOR)
        outcome = self.engine.process_capture(
            vehicle_no=vehicle_no,
            weight_kg=float(ev["weight_kg"]),
            actor=actor,
            party_name=party_name,
            material_name=material_name,
            direction=direction,
            use_stored_tare_override=use_stored_tare,
            source="AUTO",
            photo_path=ev["photo_path"],
            raw_line=ev["raw_line"],
            stable_locked_kg=float(ev["weight_kg"]),
            jump_detected=bool(ev["jump_detected"]),
            jump_detail=ev["jump_detail"],
        )
        self.weighment_repo.link_scale_event(event_id, int(outcome.weighment["id"]), vehicle_no)
        self._finalize_outcome_side_effects(outcome)
        return outcome

    def record_manual_weighment(
        self,
        vehicle_no: str,
        weight_kg: float,
        reason: str,
        party_name: str = "",
        material_name: str = "",
        direction: str = "AUTO",
        use_stored_tare: bool | None = None,
    ) -> WeighmentOutcome:
        if not self.current_user:
            raise PermissionError("You must be logged in to perform a manual weighment.")
        outcome = self.engine.process_capture(
            vehicle_no=vehicle_no,
            weight_kg=weight_kg,
            actor=self.current_user,
            party_name=party_name,
            material_name=material_name,
            direction=direction,
            use_stored_tare_override=use_stored_tare,
            source="MANUAL",
            manual_reason=reason,
            raw_line="MANUAL_ENTRY",
            stable_locked_kg=weight_kg,
        )
        self.state_machine.mark_manual_capture(weight_kg)
        self._finalize_outcome_side_effects(outcome)
        return outcome

    def capture_camera_now(self, plate_hint: str = "") -> AnprResult:
        res = self.anpr_service.capture_and_recognize(
            tag=plate_hint or "SNAP",
            weight_kg=self.state_machine.last_captured_weight_kg or 0.0,
            simulated_plate=plate_hint or "MH12AB1234",
            run_ocr=self.config.anpr_enabled,
        )
        self.anpr_captured.emit(res)
        return res

    def _finalize_outcome_side_effects(self, outcome: WeighmentOutcome) -> None:
        w = outcome.weighment
        self._last_captured_weighment_id = int(w["id"])

        if outcome.stage == "COMPLETED":
            pdf_path = self.paths.slips_dir / f"{w['ticket_no']}.pdf"
            try:
                generate_weighment_slip_pdf(w, self.config, pdf_path)
                self.weighment_repo.update_slip_path(int(w["id"]), str(pdf_path))
                w["slip_pdf_path"] = str(pdf_path)
            except Exception:
                logger.exception("Failed generating PDF slip for %s", w["ticket_no"])

            self.excel_worker.trigger_sync()

            if outcome.fraud_result and outcome.fraud_result.is_flagged:
                self._play_alert_sound()
                self.fraud_alert.emit(w, outcome.fraud_result.reasons)

        self.weighment_recorded.emit(outcome)

    def _play_alert_sound(self) -> None:
        if not self.config.sound_alert_enabled:
            return

        def _beep() -> None:
            try:
                if sys.platform == "win32":
                    import winsound

                    winsound.Beep(1200, 220)
                    winsound.Beep(880, 280)
                    return
            except Exception:
                pass
            try:
                QApplication.beep()
            except Exception:
                pass

        threading.Thread(target=_beep, daemon=True).start()

    def ensure_slip_pdf(self, weighment: dict[str, Any]) -> Path:
        existing = weighment.get("slip_pdf_path")
        if existing and Path(existing).exists():
            return Path(existing)
        pdf_path = self.paths.slips_dir / f"{weighment['ticket_no']}.pdf"
        generate_weighment_slip_pdf(weighment, self.config, pdf_path)
        self.weighment_repo.update_slip_path(int(weighment["id"]), str(pdf_path))
        return pdf_path

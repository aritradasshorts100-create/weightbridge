"""Application configuration and directory layout management."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


def load_env_file(env_path: Path | None = None) -> None:
    """Load key=value pairs from .env into os.environ without overwriting existing variables."""
    target = env_path
    if target is None:
        env_override = os.environ.get("WEIGHBRIDGE_ENV_FILE")
        if env_override:
            target = Path(env_override)
        elif getattr(sys, "frozen", False):
            target = Path(sys.executable).resolve().parent / ".env"
        else:
            target = Path(__file__).resolve().parent.parent / ".env"

    if not target.exists():
        return

    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(dotenv_path=target, override=False)
        return
    except Exception:
        pass

    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


def default_data_root() -> Path:
    """Return writable data root directory based on runtime environment."""
    env_dir = os.environ.get("WEIGHBRIDGE_DATA_DIR")
    if env_dir:
        return Path(env_dir).expanduser().resolve()

    if getattr(sys, "frozen", False):
        local_app = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(local_app) / "WeighBridgeAutoLogger"

    return Path(__file__).resolve().parent.parent / "data"


@dataclass
class AppPaths:
    """Resolved filesystem paths used by the application."""

    root: Path
    config_file: Path
    db_file: Path
    excel_dir: Path
    slips_dir: Path
    photos_dir: Path
    logs_dir: Path
    backup_dir: Path

    @classmethod
    def from_root(cls, root: Path | None = None, config: "AppConfig | None" = None) -> "AppPaths":
        base = (root or default_data_root()).resolve()
        excel_dir = Path(config.excel_output_dir).expanduser() if config and config.excel_output_dir else base / "excel"
        backup_dir = Path(config.backup_dir).expanduser() if config and config.backup_dir else base / "backups"
        paths = cls(
            root=base,
            config_file=base / "config.json",
            db_file=base / "weighbridge.db",
            excel_dir=excel_dir.resolve(),
            slips_dir=(base / "slips").resolve(),
            photos_dir=(base / "photos").resolve(),
            logs_dir=(base / "logs").resolve(),
            backup_dir=backup_dir.resolve(),
        )
        paths.ensure_directories()
        return paths

    def ensure_directories(self) -> None:
        for path in (
            self.root,
            self.excel_dir,
            self.slips_dir,
            self.photos_dir,
            self.logs_dir,
            self.backup_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


@dataclass
class AppConfig:
    """Persistent application configuration."""

    # Company & Slip Details
    company_name: str = "Apex Industrial Weighbridge Pvt. Ltd."
    company_address: str = "Plot 42, Industrial Estate, Phase II"
    company_phone: str = "+91 98765 43210"
    company_gstin: str = "27AABCA1234F1Z5"
    weighbridge_name: str = "WB-01 (80T Electronic Pitless)"
    default_unit: str = "kg"  # "kg" or "t"

    # Hardware / Transport
    transport_mode: str = "simulator"  # "serial", "tcp", "simulator"
    serial_port: str = "COM1"
    baud_rate: int = 9600
    parity: str = "N"  # N, E, O, M, S
    data_bits: int = 8  # 7, 8
    stop_bits: float = 1.0  # 1.0, 1.5, 2.0
    tcp_host: str = "127.0.0.1"
    tcp_port: int = 4001
    reconnect_interval_sec: float = 3.0
    read_timeout_sec: float = 1.0

    # Parser Settings
    parser_name: str = "st_gs"  # "st_gs", "plain_numeric", "continuous_stream", "custom_regex"
    custom_regex: str = r"(?P<weight>[+-]?\d+(?:\.\d+)?)\s*(?P<unit>kg|t|lb)?"
    custom_sample_line: str = "ST,GS,+012340kg"
    custom_stable_token: str = "ST"

    # Stability & Workflow
    stability_duration_sec: float = 3.0
    stability_tolerance_kg: float = 10.0
    min_consecutive_readings: int = 5
    use_indicator_stable_flag: bool = True
    min_trigger_weight_kg: float = 500.0
    zero_return_threshold_kg: float = 100.0
    zero_return_duration_sec: float = 1.5
    auto_capture_enabled: bool = True
    default_trip_direction: str = "AUTO"  # "AUTO", "INBOUND", "OUTBOUND"

    # Camera & ANPR
    camera_enabled: bool = False
    camera_source: str = "simulator"  # "simulator", "0", or RTSP URL
    anpr_enabled: bool = True
    anpr_backend: str = "auto"  # "auto", "tesseract", "easyocr", "simulated"
    save_photo_on_weighment: bool = True

    # Excel & Backup
    excel_output_dir: str = ""
    excel_rotation_mode: str = "monthly_sheet"  # "monthly_sheet" or "daily_file"
    excel_filename_prefix: str = "WeighBridge_Log"
    excel_sync_interval_sec: float = 5.0
    backup_dir: str = ""
    auto_backup_enabled: bool = True
    backup_hour: int = 23
    backup_retention_days: int = 30

    # Fraud & Anomaly Detection
    tare_deviation_kg: float = 250.0
    tare_deviation_pct: float = 5.0
    default_max_capacity_kg: float = 50000.0
    repeat_weighment_minutes: int = 15
    stale_pending_hours: float = 12.0
    duplicate_weight_lookback_days: int = 7
    drift_threshold_kg: float = 25.0
    operating_hours_enabled: bool = True
    operating_start_hour: str = "06:00"
    operating_end_hour: str = "22:00"
    jump_threshold_kg: float = 80.0
    sound_alert_enabled: bool = True

    # Windows / Tray Behavior
    auto_start_windows: bool = False
    minimize_to_tray: bool = True
    start_minimized: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        valid_fields = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)

    def save(self, config_path: Path) -> None:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = config_path.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2)
        os.replace(tmp_path, config_path)

    @classmethod
    def load(cls, config_path: Path) -> "AppConfig":
        if not config_path.exists():
            cfg = cls()
            cfg.save(config_path)
            return cfg
        with config_path.open("r", encoding="utf-8") as fh:
            raw = json.load(fh)
        return cls.from_dict(raw)

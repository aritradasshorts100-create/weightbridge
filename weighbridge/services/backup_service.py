"""Automated daily and on-demand backup service for SQLite DB, Excel files, and config."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging
from pathlib import Path
import shutil
import threading
import time

from weighbridge.config import AppConfig, AppPaths
from weighbridge.db.database import Database

logger = logging.getLogger("weighbridge.backup")


class BackupService:
    """Performs online SQLite backups and copies Excel logs + config to a backup folder."""

    def __init__(self, db: Database, paths: AppPaths, config: AppConfig) -> None:
        self.db = db
        self.paths = paths
        self.config = config
        self._running = False
        self._thread: threading.Thread | None = None
        self._last_backup_date: str = ""

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._scheduler_loop, name="BackupScheduler", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def run_backup_now(self, target_root: Path | None = None) -> Path:
        """Create a timestamped backup folder containing DB, Excel files, and config."""
        base_dir = (target_root or self.paths.backup_dir).resolve()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest_dir = base_dir / f"backup_{stamp}"
        dest_dir.mkdir(parents=True, exist_ok=True)

        # 1. Online consistent SQLite backup
        self.db.backup_to(dest_dir / "weighbridge.db")

        # 2. Copy config.json if present
        if self.paths.config_file.exists():
            shutil.copy2(self.paths.config_file, dest_dir / "config.json")

        # 3. Copy Excel files
        excel_backup = dest_dir / "excel"
        excel_backup.mkdir(exist_ok=True)
        if self.paths.excel_dir.exists():
            for xlsx in self.paths.excel_dir.glob("*.xlsx"):
                if not xlsx.name.startswith("."):
                    try:
                        shutil.copy2(xlsx, excel_backup / xlsx.name)
                    except OSError as exc:
                        logger.warning("Skipped locked Excel file during backup (%s): %s", xlsx.name, exc)

        self._prune_old_backups(base_dir)
        self._last_backup_date = datetime.now().strftime("%Y-%m-%d")
        logger.info("Backup completed at %s", dest_dir)
        return dest_dir

    def _prune_old_backups(self, base_dir: Path) -> None:
        retention = max(1, int(self.config.backup_retention_days))
        cutoff = datetime.now() - timedelta(days=retention)
        if not base_dir.exists():
            return
        for entry in base_dir.iterdir():
            if entry.is_dir() and entry.name.startswith("backup_"):
                try:
                    dt = datetime.strptime(entry.name.replace("backup_", ""), "%Y%m%d_%H%M%S")
                    if dt < cutoff:
                        shutil.rmtree(entry, ignore_errors=True)
                except ValueError:
                    continue

    def _scheduler_loop(self) -> None:
        while self._running:
            try:
                if self.config.auto_backup_enabled:
                    now = datetime.now()
                    today = now.strftime("%Y-%m-%d")
                    if now.hour >= int(self.config.backup_hour) and self._last_backup_date != today:
                        # Check if a backup folder for today already exists
                        existing_today = list(self.paths.backup_dir.glob(f"backup_{now.strftime('%Y%m%d')}_*"))
                        if existing_today:
                            self._last_backup_date = today
                        else:
                            self.run_backup_now()
            except Exception:
                logger.exception("Scheduled backup failed")
            for _ in range(30):
                if not self._running:
                    break
                time.sleep(1.0)

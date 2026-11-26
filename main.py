"""Entry point for WeighBridge Auto Logger desktop application."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys

from PySide6.QtWidgets import QApplication

from weighbridge.auth.security import Role, UserSession
from weighbridge.config import AppConfig, AppPaths, load_env_file
from weighbridge.db import Database
from weighbridge.logging_setup import setup_logging
from weighbridge.services import AppController
from weighbridge.ui import APP_STYLESHEET, LoginDialog, MainWindow, create_app_icon


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="WeighBridge Auto Logger Desktop Application")
    parser.add_argument("--demo", action="store_true", help="Launch directly in Simulator demo mode as Admin")
    parser.add_argument("--minimized", action="store_true", help="Start minimized to the system tray")
    parser.add_argument("--data-dir", type=str, default="", help="Custom data directory path")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_env_file()
    args = parse_args(argv)
    data_root = Path(args.data_dir) if args.data_dir else None
    paths = AppPaths.from_root(data_root)
    logger = setup_logging(paths.logs_dir)

    def _excepthook(exc_type, exc_val, exc_tb) -> None:
        logger.critical("Unhandled exception", exc_info=(exc_type, exc_val, exc_tb))
        sys.__excepthook__(exc_type, exc_val, exc_tb)

    sys.excepthook = _excepthook

    config = AppConfig.load(paths.config_file)
    if args.demo:
        config.transport_mode = "simulator"
        config.save(paths.config_file)
    paths = AppPaths.from_root(data_root, config)

    db = Database(paths.db_file)

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("WeighBridge Auto Logger")
    app.setOrganizationName("WeighBridgeAutoLogger")
    app.setStyleSheet(APP_STYLESHEET)
    app.setWindowIcon(create_app_icon())
    app.setQuitOnLastWindowClosed(False)

    controller = AppController(config=config, paths=paths, db=db)

    if args.demo:
        session = UserSession(1, "admin", "Demo Administrator", Role.ADMIN)
        controller.set_current_user(session)
    elif args.minimized or config.start_minimized:
        # Background boot auto-start runs scale capture passively until a user interacts
        controller.set_current_user(UserSession(0, "auto_scale", "Auto Scale Service", Role.OPERATOR))
    else:
        login = LoginDialog(controller.user_repo)
        if login.exec() != LoginDialog.DialogCode.Accepted or login.session is None:
            return 0
        controller.set_current_user(login.session)

    window = MainWindow(controller)
    controller.start_services()

    if args.minimized or config.start_minimized:
        window.hide()
    else:
        window.show()

    exit_code = app.exec()
    controller.stop_services()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

"""Windows auto-start on boot integration via HKCU Run registry key."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

logger = logging.getLogger("weighbridge.startup")

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_REG_NAME = "WeighBridgeAutoLogger"


def _build_startup_command() -> str:
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return f'"{exe}" --minimized'
    main_py = (Path(__file__).resolve().parent.parent.parent / "main.py").resolve()
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    interp = pythonw if pythonw.exists() else Path(sys.executable)
    return f'"{interp}" "{main_py}" --minimized'


def is_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_REG_NAME)
            return bool(val)
    except FileNotFoundError:
        return False
    except OSError:
        return False


def set_autostart_enabled(enabled: bool) -> tuple[bool, str]:
    if sys.platform != "win32":
        return False, "Auto-start registry configuration is only supported on Windows."
    try:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH) as key:
            if enabled:
                cmd = _build_startup_command()
                winreg.SetValueEx(key, APP_REG_NAME, 0, winreg.REG_SZ, cmd)
                logger.info("Enabled Windows auto-start: %s", cmd)
                return True, f"Auto-start enabled ({cmd})"
            try:
                winreg.DeleteValue(key, APP_REG_NAME)
            except FileNotFoundError:
                pass
            logger.info("Disabled Windows auto-start")
            return True, "Auto-start disabled."
    except OSError as exc:
        logger.warning("Failed updating Windows auto-start registry: %s", exc)
        return False, f"Could not update Windows startup setting: {exc}"

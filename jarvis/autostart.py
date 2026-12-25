"""Запуск Jarvis разом із Windows: запис у реєстрі поточного користувача."""

import subprocess
import sys
from pathlib import Path

from jarvis import launcher

_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_NAME = "Jarvis"


def available() -> bool:
    return sys.platform == "win32"


def command(config: Path) -> str:
    return subprocess.list2cmdline(launcher.command(config))


def enabled(config: Path) -> bool:
    """Чи запускається саме цей Jarvis, а не інша його копія."""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY) as key:
            return winreg.QueryValueEx(key, _NAME)[0] == command(config)
    except FileNotFoundError:
        return False


def enable(config: Path) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _KEY) as key:
        winreg.SetValueEx(key, _NAME, 0, winreg.REG_SZ, command(config))


def disable() -> None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _NAME)
    except FileNotFoundError:
        pass

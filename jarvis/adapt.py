"""Підлаштовує config.toml під цей ПК. Запускає інсталятор після перевірки пристрою.

Запуск: python -m jarvis.adapt --model qwen3.5:2b --stt-model small --device cpu
"""

import argparse
import copy
import os
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psutil

from jarvis.settings import save

_ENOUGH_MEMORY = 15 * 1024**3

# Програми, які інсталятор додає до білого списку, якщо знайде їх. У групі береться перша
# знайдена: два браузери плутали б модель у команді «відкрий браузер».
_KNOWN: list[list[tuple[str, str, list[str]]]] = [
    [
        (
            "chrome",
            "Google Chrome, браузер",
            [
                r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
                r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
                r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
            ],
        ),
        ("firefox", "Mozilla Firefox, браузер", [r"%ProgramFiles%\Mozilla Firefox\firefox.exe"]),
        (
            "edge",
            "Microsoft Edge, браузер",
            [r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"],
        ),
    ],
    [("vscode", "Visual Studio Code", [r"%ProgramFiles%\Microsoft VS Code\Code.exe"])],
    [("telegram", "Telegram", [r"%APPDATA%\Telegram Desktop\Telegram.exe"])],
    [("word", "Microsoft Word", [r"%ProgramFiles%\Microsoft Office\root\Office16\WINWORD.EXE"])],
    [("excel", "Microsoft Excel", [r"%ProgramFiles%\Microsoft Office\root\Office16\EXCEL.EXE"])],
]


def _installed(path: str) -> bool:
    return Path(os.path.expandvars(path)).is_file()


def installed_apps(
    apps: dict[str, dict[str, Any]], installed: Callable[[str], bool] = _installed
) -> dict[str, dict[str, Any]]:
    """Лишає програми, які є на цьому ПК, і додає знайдені поширені."""
    found = {key: app for key, app in apps.items() if installed(app["path"])}
    for group in _KNOWN:
        if any(key in found for key, _, _ in group):
            continue
        for key, title, paths in group:
            if path := next(filter(installed, paths), None):
                found[key] = {"title": title, "path": path}
                break
    return found


def adapt(
    path: Path,
    model: str | None = None,
    stt_model: str | None = None,
    device: str | None = None,
    light: bool = False,
    installed: Callable[[str], bool] = _installed,
) -> None:
    before = tomllib.loads(path.read_text("utf-8"))
    after = copy.deepcopy(before)
    after["apps"] = installed_apps(before.get("apps", {}), installed)
    if model:
        after["llm"]["model"] = model
    if stt_model:
        after.setdefault("stt", {})["model"] = stt_model
    if device:
        after.setdefault("stt", {})["device"] = device
        after["stt"]["compute_type"] = "int8" if device == "cpu" else "int8_float32"
        if device == "cpu":
            after["llm"]["timeout_seconds"] = max(after["llm"].get("timeout_seconds", 0), 600)
    if light:
        after["llm"]["light"] = True
        # Після вивантаження модель знову читала б опис функцій кілька хвилин. Але якщо
        # пам'яті обмаль, цілу добу її не займаємо.
        enough = psutil.virtual_memory().total >= _ENOUGH_MEMORY
        after["llm"]["keep_alive_minutes"] = 1440 if enough else 120
    save(path, before, after)


def main() -> None:
    parser = argparse.ArgumentParser(prog="jarvis.adapt")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--model")
    parser.add_argument("--stt-model")
    parser.add_argument("--device", choices=["cuda", "cpu"])
    parser.add_argument("--light", action="store_true", help="режим для ПК без відеокарти")
    options = parser.parse_args()
    adapt(options.config, options.model, options.stt_model, options.device, options.light)


if __name__ == "__main__":
    main()

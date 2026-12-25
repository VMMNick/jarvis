"""Відкриття й закриття програм."""

import asyncio
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import Field

from jarvis import windows
from jarvis.config import AppConfig
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.text import similarity
from jarvis.tools.web import known_site, open_site

ENOUGH = 0.8
REFRESH_SECONDS = 300

# Незмінна команда: слова користувача або моделі в PowerShell ніколи не потрапляють.
_LIST_PROGRAMS = (
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "ConvertTo-Json @(Get-StartApps | Select-Object Name, AppID)"
)

# Командні оболонки, редактор реєстру, видалення програм і те, що не є програмою.
_HIDDEN_NAME = re.compile(
    r"uninstall|деінсталя|видалити|command prompt|developer power|native tools|cross tools|"
    r"powershell|\bpsql\b|updater|reload config|additional tools|^jarvis",
    re.IGNORECASE,
)
_HIDDEN_ID = re.compile(
    r"^(https?|file):|(cmd|powershell|powershell_ise|regedit|wt|wsl|node)\.exe$|"
    r"\.(bat|cmd|ps1|vbs|js|reg|chm|html?|url|txt|pdf)$|RunDialog|WindowsTerminal|^Microsoft\.WSL$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Program:
    title: str
    app: AppConfig | None = None
    start_id: str = ""


def visible(entries: list[dict[str, str]]) -> list[Program]:
    """Програми з меню «Пуск» без тих, які Jarvis відкривати не можна."""
    return [
        Program(entry["Name"], start_id=entry["AppID"])
        for entry in entries
        if not _HIDDEN_NAME.search(entry["Name"]) and not _HIDDEN_ID.search(entry["AppID"])
    ]


def _read_start_menu() -> list[Program]:
    shell = Path(os.environ["SystemRoot"], r"System32\WindowsPowerShell\v1.0\powershell.exe")
    result = subprocess.run(
        [str(shell), "-NoProfile", "-NonInteractive", "-Command", _LIST_PROGRAMS],
        capture_output=True,
        timeout=30,
        check=True,
        stdin=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return visible(json.loads(result.stdout.decode("utf-8-sig")))


class Catalog:
    """Програми з config.toml і, якщо дозволено, з меню «Пуск»."""

    def __init__(self, apps: dict[str, AppConfig], start_menu: bool, read=_read_start_menu) -> None:
        self._own = [(key, Program(app.title, app=app)) for key, app in apps.items()]
        self._start_menu = start_menu
        self._read = read
        self._found: list[Program] = []
        self._updated: float | None = None

    def find(self, name: str) -> Program:
        # Власний список перший: у ньому користувач міг указати інший шлях або аргументи.
        own = [
            (max(similarity(name, key), similarity(name, program.title)), program)
            for key, program in self._own
        ]
        score, program = max(own, key=lambda item: item[0], default=(0, None))
        if score >= 0.85:
            return program
        others = [(similarity(name, item.title), item) for item in self._programs()]
        best, other = max(others, key=lambda item: item[0], default=(0, None))
        if best > score:
            score, program = best, other
        if program is None or score < ENOUGH:
            close = sorted(own + others, key=lambda item: item[0], reverse=True)[:3]
            similar = ", ".join(short_title(item.title) for mark, item in close if mark > 0.5)
            hint = f" Схожі назви: {similar}." if similar else ""
            raise ToolError(f"Програми {name} на цьому ПК не знайдено.{hint}")
        return program

    def _programs(self) -> list[Program]:
        if not self._start_menu:
            return []
        if self._updated is None or time.monotonic() - self._updated > REFRESH_SECONDS:
            try:
                self._found = self._read()
            except (OSError, KeyError, ValueError, subprocess.SubprocessError) as error:
                raise ToolError("Не вдалося прочитати список програм Windows.") from error
            self._updated = time.monotonic()
        return self._found


def short_title(title: str) -> str:
    """«Google Chrome, браузер» -> «Google Chrome»: пояснення після коми потрібне лише моделі."""
    return title.split(",")[0].strip()


def _start(program: Program) -> None:
    if program.app is None:
        if "://" in program.start_id:  # ігри Steam
            os.startfile(program.start_id)
            return
        explorer = Path(os.environ["SystemRoot"], "explorer.exe")
        command = [str(explorer), rf"shell:AppsFolder\{program.start_id}"]
    else:
        path = Path(os.path.expandvars(program.app.path))
        if not path.is_absolute() or not path.is_file():
            raise ToolError(
                f"Не знайдено файл програми {short_title(program.title)}: {path}. "
                "Виправте config.toml."
            )
        command = [str(path), *program.app.args]
    # Список аргументів без shell: рядок ніколи не потрапляє в cmd чи PowerShell.
    subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class OpenAppArgs(ToolArgs):
    name: str = Field(
        min_length=1,
        max_length=100,
        description="Назва програми або гри. Іноземні назви пиши латиницею: Discord, VS Code, Word",
    )


def open_app_tool(catalog: Catalog) -> Tool:
    async def run(args: OpenAppArgs) -> str:
        try:
            program = await asyncio.to_thread(catalog.find, args.name)
        except ToolError:
            # Модель інколи вважає програмою відомий сайт.
            if site := known_site(args.name):
                return await open_site(site)
            raise
        title = short_title(program.title)
        try:
            await asyncio.to_thread(_start, program)
        except OSError as error:
            raise ToolError(f"Не вдалося запустити {title}: {error}") from error
        return f"Відкриваю {title}."

    return Tool(
        name="open_app",
        title="Відкривати програми",
        description="Відкриває встановлену програму або гру, зокрема блокнот, калькулятор, браузер, провідник. "
        "Не для сайтів (YouTube, Gmail), папок і файлів.",
        args=OpenAppArgs,
        run=run,
        direct=True,
    )


class CloseAppArgs(ToolArgs):
    name: str = Field(min_length=1, max_length=100, description="Назва програми, латиницею")


# Робочий стіл, панель завдань та інші вікна самої Windows.
_SYSTEM_WINDOWS = {"Progman", "WorkerW", "Shell_TrayWnd", "Windows.UI.Core.CoreWindow"}


def matching_windows(name: str, opened: list[windows.Window], exe: str = "") -> list:
    """Вікна програми: за її .exe або за назвою наприкінці заголовка."""
    found = []
    for window in opened:
        if window.kind in _SYSTEM_WINDOWS:
            continue
        process = window.process.lower()
        program = re.split(r"\s[-–—]\s", window.title)[-1]
        if exe:
            matches = process == exe.lower()
        else:
            stem = process.removesuffix(".exe")
            matches = max(similarity(name, stem), similarity(name, program)) >= ENOUGH
        if process == "explorer.exe" and window.kind != "CabinetWClass":
            matches = False
        if matches:
            found.append(window)
    return found


def program_windows(catalog: Catalog, name: str) -> tuple[str, list[windows.Window]]:
    """Назва програми та її відкриті вікна, спершу верхні."""
    title, exe = name, ""
    try:
        program = catalog.find(name)
        title = short_title(program.title)
        path = program.app.path if program.app else program.start_id
        if path.lower().endswith(".exe"):
            exe = re.split(r"[\\/]", path)[-1]
    except ToolError:
        pass
    opened = windows.windows()
    return title, matching_windows(title, opened, exe) or matching_windows(title, opened)


def close_app_tool(catalog: Catalog) -> Tool:
    def work(name: str) -> str:
        title, found = program_windows(catalog, name)
        if not found:
            raise ToolError(f"Відкритих вікон програми {title} немає.")
        for window in found:
            windows.close(window)
        return f"Закриваю {title}."

    async def run(args: CloseAppArgs) -> str:
        return await asyncio.to_thread(work, args.name)

    return Tool(
        name="close_app",
        title="Закривати програми",
        description="Закриває відкриту програму або гру, виходить з неї.",
        args=CloseAppArgs,
        run=run,
        dangerous=True,
        question=lambda args: f"Закрити програму {args.name}?",
        direct=True,
    )

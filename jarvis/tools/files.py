"""Пошук і відкриття файлів у дозволених папках."""

import asyncio
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import Field

from jarvis import windows
from jarvis.config import FilesConfig
from jarvis.executor import Tool, ToolArgs, ToolError

SHOWN = 8
SEARCH_SECONDS = 6

# Лише документи, зображення, звук і відео. Програми та скрипти файлами не відкриваємо.
OPENABLE = set(
    ".pdf .doc .docx .rtf .odt .txt .md .csv .xls .xlsx .ods .ppt .pptx .odp .epub .djvu "
    ".jpg .jpeg .png .gif .webp .bmp .heic .mp3 .wav .flac .ogg .m4a "
    ".mp4 .mkv .avi .mov .webm .zip .rar .7z".split()
)
_SKIPPED = {"node_modules", "__pycache__", "venv", "site-packages", "appdata"}


def allowed_folders(config: FilesConfig) -> list[Path]:
    folders = []
    for item in config.folders:
        if windows.is_known_folder(item):
            path = windows.known_folder(item)
        else:
            path = Path(os.path.expandvars(item))
        if path.is_absolute() and path.is_dir():
            folders.append(path.resolve())
    return folders


def _stem(word: str) -> str:
    """Відкидає закінчення: «звіти» знайде і «Звіт.docx»."""
    return word if len(word) < 5 or not word.isalpha() else word[: -1 if len(word) < 7 else -2]


def search(folders: list[Path], query: str, seconds: float = SEARCH_SECONDS) -> list[Path]:
    """Файли й папки, у назві яких є всі слова запиту, спершу найновіші."""
    parts = [_stem(word) for word in re.findall(r"\w+", query.lower())]
    if not parts:
        return []
    deadline = time.monotonic() + seconds
    found: dict[Path, float] = {}
    for root in folders:
        # os.walk не заходить у посилання, тому не виходить за межі дозволеної папки.
        for folder, subfolders, files in os.walk(root):
            if time.monotonic() > deadline:
                break
            subfolders[:] = [
                name
                for name in subfolders
                if not name.startswith((".", "$")) and name.lower() not in _SKIPPED
            ]
            for name in [*files, *subfolders]:
                lowered = name.lower()
                if lowered.startswith("~$") or not all(part in lowered for part in parts):
                    continue
                path = Path(folder, name)
                try:
                    found[path] = path.stat().st_mtime
                except OSError:
                    continue
    return sorted(found, key=found.__getitem__, reverse=True)


class FindFilesArgs(ToolArgs):
    query: str = Field(
        min_length=1, max_length=200, description="Слова з назви файлу або розширення, як-от pdf"
    )


def find_files_tool(folders: list[Path]) -> Tool:
    async def run(args: FindFilesArgs) -> str:
        found = await asyncio.to_thread(search, folders, args.query)
        if not found:
            return f"У дозволених папках немає файлів із назвою «{args.query}»."
        lines = [f"Знайдено: {len(found)}. Найновіші:"]
        for path in found[:SHOWN]:
            changed = datetime.fromtimestamp(path.stat().st_mtime)
            lines.append(f"{path.name}, папка {path.parent}, змінено {changed:%d.%m.%Y}")
        return "\n".join(lines)

    return Tool(
        name="find_files",
        title="Шукати файли",
        description="Показує, де лежать файли з такою назвою, але не відкриває їх.",
        args=FindFilesArgs,
        run=run,
    )


class OpenFileArgs(ToolArgs):
    name: str = Field(min_length=1, max_length=400, description="Назва файлу або повний шлях")


def pick_file(folders: list[Path], name: str) -> Path:
    if (path := Path(name)).is_absolute():
        found = [path]
    else:
        found = search(folders, name)
        exact = [path for path in found if name.lower() in (path.name.lower(), path.stem.lower())]
        found = exact or found
    if not found:
        raise ToolError(f"Файлу «{name}» у дозволених папках немає.")
    if len(found) > 1:
        names = ", ".join(path.name for path in found[:5])
        raise ToolError(f"Знайдено кілька файлів, уточніть який: {names}.")
    path = found[0].resolve()
    if not any(path.is_relative_to(folder) for folder in folders):
        raise ToolError("Цей файл лежить поза дозволеними папками.")
    if not path.exists():
        raise ToolError(f"Файлу «{path.name}» немає.")
    if not path.is_dir() and path.suffix.lower() not in OPENABLE:
        raise ToolError(
            f"Файли {path.suffix or 'без розширення'} не відкриваю: це може бути небезпечно."
        )
    return path


def open_file_tool(folders: list[Path]) -> Tool:
    async def run(args: OpenFileArgs) -> str:
        path = await asyncio.to_thread(pick_file, folders, args.name)
        try:
            os.startfile(path)
        except OSError as error:
            raise ToolError(f"Не вдалося відкрити «{path.name}».") from error
        return f"Відкриваю {path.stem}."

    return Tool(
        name="open_file",
        title="Відкривати файли",
        description="Відкриває файл за назвою: документ, фото, музику або відео. Сама його знаходить.",
        args=OpenFileArgs,
        run=run,
        direct=True,
    )


_CHANGES_FILES = re.compile(
    r"\b(?:видал(?:и|іть|ити|иш|ите)|стер(?:ти|и|іть)|перемі(?:сти|стіть|стити)|"
    r"перенес(?:и|іть|ти)|перейменуй\w*|перейменувати)\b",
    re.IGNORECASE,
)
CANNOT_CHANGE = "Видаляти, переміщувати й перейменовувати файли не вмію."


def asks_to_change(text: str) -> bool:
    """На «Видали всі файли» мала модель відкриває папку, хоч опис функції це забороняє."""
    return bool(_CHANGES_FILES.search(text))


_TITLES = {
    "Desktop": "робочий стіл",
    "Documents": "документи",
    "Downloads": "завантаження",
    "Pictures": "зображення",
    "Videos": "відео",
    "Music": "музику",
}


class OpenFolderArgs(ToolArgs):
    name: Literal["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"] = Field(
        description="Робочий стіл, документи, завантаження, зображення, відео або музика"
    )


def open_folder_tool() -> Tool:
    async def run(args: OpenFolderArgs) -> str:
        try:
            os.startfile(windows.known_folder(args.name))
        except OSError as error:
            raise ToolError("Не вдалося відкрити папку.") from error
        return f"Відкриваю {_TITLES[args.name]}."

    return Tool(
        name="open_folder",
        title="Відкривати папки",
        description="Відкриває одну з папок: завантаження, документи та інші. "
        "Не викликай, якщо просять видалити або перемістити файли: цього ти не вмієш.",
        args=OpenFolderArgs,
        run=run,
        direct=True,
    )

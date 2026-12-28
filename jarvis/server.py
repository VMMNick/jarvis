"""Запускає Ollama разом із Jarvis: окремо відкривати її не потрібно."""

import asyncio
import os
import shutil
import subprocess
import sys
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.parse import urlsplit

# Програма Ollama сама слухає лише цей порт. На інших адресах сервер ведуть вручну.
_LOCAL = {"127.0.0.1", "localhost"}
_PORT = 11434

_WAIT_SECONDS = 60
# Якщо програма в треї досі не підняла сервер, запускаємо його напряму.
_FALLBACK_SECONDS = 30
_PAUSE_SECONDS = 0.5

_starting = asyncio.Lock()


def is_ours(host: str) -> bool:
    """Чи це звичайна Ollama на цьому ПК, яку Jarvis може запустити."""
    address = urlsplit(host if "//" in host else f"//{host}")
    return address.hostname in _LOCAL and (address.port or _PORT) == _PORT


def folder() -> Path | None:
    if sys.platform != "win32":
        return None
    usual = Path(os.environ["LOCALAPPDATA"], "Programs", "Ollama")
    if (usual / "ollama.exe").is_file():
        return usual
    found = shutil.which("ollama")
    return Path(found).parent if found else None


async def start(home: Path, responds: Callable[[], Awaitable[bool]]) -> bool:
    """Запускає Ollama без вікна й чекає на відповідь. False - не дочекалися."""
    async with _starting:
        # Поки чекали на чергу, її міг запустити попередній запит.
        if await responds():
            return True
        app, server = home / "ollama app.exe", home / "ollama.exe"
        direct = not app.is_file()
        if direct:
            _run(server, "serve")
        else:
            _run(app, "--hide", "--fast-startup")
        started = time.monotonic()
        while (passed := time.monotonic() - started) < _WAIT_SECONDS:
            await asyncio.sleep(_PAUSE_SECONDS)
            if await responds():
                return True
            if passed >= _FALLBACK_SECONDS and not direct:
                direct = True
                _run(server, "serve")
        return False


def _run(program: Path, *options: str) -> None:
    # Своя тека й порожні потоки: Ollama не тримає файлів Jarvis і працює далі без нього.
    subprocess.Popen(
        [program, *options],
        cwd=program.parent,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )

"""Запуск Jarvis у фоні. Два голосові режими разом чули б ту саму клавішу, тому він один."""

import itertools
import os
import subprocess
import sys
from pathlib import Path

import psutil

# Вікно віджета без заголовка на екрані; за цією назвою новий Jarvis знаходить попередній.
WINDOW_TITLE = "JarvisBackground"
_CLOSE_SECONDS = 6


def _is_voice(arguments: list[str]) -> bool:
    pairs = itertools.pairwise(arguments)
    return ("-m", "jarvis") in pairs and not {"--voice", "--tray"}.isdisjoint(arguments)


def running() -> list[psutil.Process]:
    """Інші процеси голосового режиму, хоч би звідки їх запустили."""
    own = {os.getpid()}
    if sys.prefix != sys.base_prefix:
        # У .venv програму pythonw.exe запускає однойменна оболонка з тими самими аргументами.
        own.add(os.getppid())
    return [
        process
        for process in psutil.process_iter(["cmdline"])
        if process.pid not in own and _is_voice(process.info["cmdline"] or [])
    ]


def close_running() -> None:
    """Просить попередній Jarvis закритися, а якщо він не відповідає, завершує його."""
    old = running()
    if old and _ask_to_close():
        _, old = psutil.wait_procs(old, timeout=_CLOSE_SECONDS)
    for process in old:
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(old, timeout=5)


def _ask_to_close() -> bool:
    """Закритий так Jarvis прибирає свою іконку; після terminate вона зависла б у треї."""
    if sys.platform != "win32":
        return False
    import ctypes

    window = ctypes.windll.user32.FindWindowW("TkTopLevel", WINDOW_TITLE)
    return bool(window and ctypes.windll.user32.PostMessageW(window, 0x10, 0, 0))


def command(config: Path, *options: str) -> list[str]:
    """Команда фонового режиму без вікна консолі."""
    python = Path(sys.executable)
    if sys.platform == "win32":
        python = python.with_name("pythonw.exe")
    return [str(python), "-m", "jarvis", "--tray", *options, "--config", str(config.resolve())]


def restart(config: Path) -> None:
    """Запускає новий Jarvis; попередній він закриває сам."""
    subprocess.Popen(command(config, "--replace"), cwd=config.resolve().parent)

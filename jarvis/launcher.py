"""Запуск голосового режиму в окремому вікні консолі."""

import itertools
import subprocess
import sys
from pathlib import Path

import psutil


def _is_voice(arguments: list[str]) -> bool:
    pairs = itertools.pairwise(arguments)
    return ("-m", "jarvis") in pairs and "--voice" in arguments


def running() -> list[psutil.Process]:
    """Процеси голосового режиму, хоч би звідки їх запустили."""
    return [
        process
        for process in psutil.process_iter(["cmdline"])
        if _is_voice(process.info["cmdline"] or [])
    ]


def restart(config: Path) -> None:
    """Закриває попередній голосовий режим і запускає новий: два разом чули б ту саму клавішу."""
    old = running()
    for process in old:
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(old, timeout=5)
    # Вікно налаштувань працює через pythonw.exe, у якого немає консолі.
    python = Path(sys.executable).with_name("python.exe" if sys.platform == "win32" else "python")
    config = config.resolve()
    subprocess.Popen(
        [str(python), "-m", "jarvis", "--voice", "--pause", "--config", str(config)],
        cwd=config.parent,
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
    )

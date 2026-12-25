"""Гучність, відтворення, екран і живлення ПК."""

import asyncio
import os
import subprocess
import time
from pathlib import Path
from typing import Literal

from pydantic import Field

from jarvis import windows
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.phrases import vary
from jarvis.tools.device import new_level

STEP = 10
SHUTDOWN_DELAY = 30


class VolumeArgs(ToolArgs):
    action: Literal["set", "up", "down", "mute", "unmute", "get"] = Field(
        description="set: точне значення, up: гучніше, down: тихіше, "
        "mute: вимкнути звук, unmute: увімкнути звук, get: дізнатися"
    )
    level: int | None = Field(
        None, ge=0, le=100, description="Відсотки: рівень для set або зміна для up і down"
    )


def _speakers():
    import comtypes
    from pycaw.utils import AudioUtilities

    # Кожен потік, який працює зі звуком Windows, має спершу підключити COM.
    comtypes.CoInitialize()
    return AudioUtilities.GetSpeakers().EndpointVolume


def change_volume(args: VolumeArgs, speakers) -> str:
    current = round(speakers.GetMasterVolumeLevelScalar() * 100)
    if args.action == "get":
        return f"Зараз гучність {current}%." if not speakers.GetMute() else "Звук вимкнено."
    if args.action in ("mute", "unmute"):
        speakers.SetMute(args.action == "mute", None)
        return "Вимкнув звук." if args.action == "mute" else "Звук знову є."
    level = new_level(args.action, args.level, current, STEP)
    speakers.SetMasterVolumeLevelScalar(level / 100, None)
    if args.action != "down" and level:
        speakers.SetMute(False, None)
    if level == current:
        return "Гучніше вже нікуди." if level == 100 else f"Гучність і так {level}%."
    return f"{'Гучніше' if level > current else 'Тихіше'}, тепер {level}%."


def volume_tool() -> Tool:
    def work(args: VolumeArgs) -> str:
        try:
            return change_volume(args, _speakers())
        except (OSError, windows.COMError) as error:
            raise ToolError(
                "Не можу змінити гучність: Windows не бачить ні колонок, ні навушників."
            ) from error

    async def run(args: VolumeArgs) -> str:
        return await asyncio.to_thread(work, args)

    return Tool(
        name="volume",
        title="Гучність",
        description="Змінює або показує гучність звуку комп'ютера.",
        args=VolumeArgs,
        run=run,
        direct=True,
    )


class MediaArgs(ToolArgs):
    action: Literal["play_pause", "next", "previous"] = Field(
        description="play_pause: пауза або продовжити, next: наступний трек, previous: попередній"
    )


_MEDIA = {
    "play_pause": ("Готово.", "Зроблено.", "Є."),
    "next": ("Вмикаю наступну.", "Перемикаю далі."),
    "previous": ("Повертаю попередню.", "Вмикаю попередню."),
}


def media_tool() -> Tool:
    async def run(args: MediaArgs) -> str:
        windows.press(args.action)
        return vary(*_MEDIA[args.action])

    return Tool(
        name="media",
        title="Музика й відео",
        description="Керує музикою або відео, які вже відкриті: пауза, продовжити, інший трек.",
        args=MediaArgs,
        run=run,
        direct=True,
    )


class ComputerArgs(ToolArgs):
    action: Literal[
        "screenshot",
        "show_desktop",
        "screen_off",
        "lock",
        "sleep",
        "shutdown",
        "restart",
        "cancel_shutdown",
        "empty_recycle_bin",
    ] = Field(
        description="screenshot: знімок екрана, show_desktop: згорнути всі вікна, "
        "screen_off: вимкнути екран, lock: заблокувати, sleep: сон, shutdown: вимкнути, restart: перезавантажити, "
        "cancel_shutdown: скасувати вимкнення, empty_recycle_bin: очистити кошик"
    )


_QUESTIONS = {
    "empty_recycle_bin": "Очистити кошик? Відновити ці файли буде неможливо.",
    "sleep": "Перевести комп'ютер у сон?",
    "shutdown": f"Вимкнути комп'ютер через {SHUTDOWN_DELAY} секунд?",
    "restart": f"Перезавантажити комп'ютер через {SHUTDOWN_DELAY} секунд?",
}


def _shutdown(*arguments: str) -> int:
    program = Path(os.environ["SystemRoot"], r"System32\shutdown.exe")
    return subprocess.run(
        [str(program), *arguments],
        capture_output=True,
        check=False,
        timeout=15,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ).returncode


def _screenshot() -> str:
    folder = windows.known_folder("Pictures") / "Screenshots"
    before = set(folder.glob("*.png"))
    windows.press("screenshot")
    for _ in range(20):
        time.sleep(0.25)
        if set(folder.glob("*.png")) - before:
            return "Зробив знімок екрана, він у папці зі знімками."
    raise ToolError("Знімок екрана чомусь не зберігся. Спробуйте ще раз.")


def _act(action: str) -> str:
    match action:
        case "screenshot":
            return _screenshot()
        case "show_desktop":
            windows.press("show_desktop")
            return "Згорнув усі вікна."
        case "screen_off":
            windows.turn_screen_off()
            return "Вимикаю екран."
        case "empty_recycle_bin":
            if not windows.empty_recycle_bin():
                raise ToolError("Здається, кошик і так порожній.")
            return "Очистив кошик."
        case "lock":
            done, answer = windows.lock(), "Блокую комп'ютер."
        case "sleep":
            done, answer = windows.sleep(), "Комп'ютер прокинувся."
        case "shutdown":
            done = _shutdown("/s", "/t", str(SHUTDOWN_DELAY)) == 0
            answer = "Вимикаю комп'ютер за пів хвилини."
        case "restart":
            done = _shutdown("/r", "/t", str(SHUTDOWN_DELAY)) == 0
            answer = "Перезавантажую комп'ютер за пів хвилини."
        case _:
            if _shutdown("/a"):
                raise ToolError("А вимикатися комп'ютер і не збирався.")
            return "Добре, комп'ютер не вимикаю."
    if not done:
        raise ToolError("Windows не дала цього зробити.")
    return answer


def computer_tool() -> Tool:
    async def run(args: ComputerArgs) -> str:
        return await asyncio.to_thread(_act, args.action)

    return Tool(
        name="computer",
        title="Екран і живлення",
        description="Дії з комп'ютером: знімок екрана, згорнути вікна, вимкнути екран, "
        "блокування, сон, вимкнення, перезавантаження, очищення кошика.",
        args=ComputerArgs,
        run=run,
        dangerous=lambda args: args.action in _QUESTIONS,
        question=lambda args: _QUESTIONS.get(args.action, "Дозволити дію з комп'ютером?"),
        direct=True,
    )

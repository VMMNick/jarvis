"""Керування вікнами, екраном, бездротовим зв'язком і введенням тексту."""

import asyncio
import os
import re
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import Field, model_validator

from jarvis import windows
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.phrases import vary
from jarvis.tools.programs import SYSTEM_WINDOWS, Catalog, program_windows

STEP = 20
MAX_WINDOWS = 15
CURRENT = "current"


class WindowArgs(ToolArgs):
    action: Literal["switch", "minimize", "maximize", "restore", "left", "right", "list"] = Field(
        description="switch: перейти до вікна, minimize: згорнути, maximize: на весь екран, "
        "restore: звичайний розмір, left або right: на половину екрана ліворуч чи праворуч, "
        "list: які вікна відкриті"
    )
    # Обов'язкова: інакше на «Згорни хром» мала модель інколи пропускала назву
    # і згорталося зовсім інше вікно.
    name: str = Field(
        max_length=100, description=f"Назва програми, про яку йдеться; {CURRENT}: поточне вікно"
    )

    @model_validator(mode="before")
    @classmethod
    def _current_by_default(cls, data: Any) -> Any:
        if isinstance(data, Mapping) and data.get("name") in (None, "", "null"):
            return {**data, "name": CURRENT}
        return data


_WINDOW_ANSWERS = {
    "switch": "Перемикаю.",
    "minimize": "Згорнув.",
    "maximize": "Розгорнув на весь екран.",
    "restore": "Повернув звичайний розмір.",
    "left": "Поставив ліворуч.",
    "right": "Поставив праворуч.",
}


def opened_windows() -> str:
    titles = [
        window.title
        for window in windows.windows()
        if window.kind not in SYSTEM_WINDOWS and not windows.cloaked(window)
    ]
    if not titles:
        return "Відкритих вікон немає."
    return "Відкриті вікна:\n" + "\n".join(title[:80] for title in titles[:MAX_WINDOWS])


def window_tool(catalog: Catalog) -> Tool:
    def work(args: WindowArgs) -> str:
        if args.action == "list":
            return opened_windows()
        if args.name.lower() != CURRENT:
            title, found = program_windows(catalog, args.name)
            if not found:
                raise ToolError(f"Відкритих вікон програми {title} немає.")
            window = found[0]
        elif (window := windows.active()) is None:
            raise ToolError("Не бачу активного вікна. Скажіть, яка це програма.")
        windows.arrange(window, args.action)
        return _WINDOW_ANSWERS[args.action]

    async def run(args: WindowArgs) -> str:
        return await asyncio.to_thread(work, args)

    return Tool(
        name="window",
        title="Керувати вікнами",
        description="Керує вікном уже відкритої програми: перейти, згорнути, розгорнути, "
        "поставити збоку. Показує, які вікна відкриті.",
        args=WindowArgs,
        run=run,
        direct=lambda args: args.action != "list",
    )


class BrightnessArgs(ToolArgs):
    action: Literal["set", "up", "down", "get"] = Field(
        description="set: точне значення, up: яскравіше, down: темніше, get: дізнатися"
    )
    level: int | None = Field(None, ge=0, le=100, description="Відсотки для set, up або down")


def new_level(action: str, level: int | None, current: int, step: int) -> int:
    if action == "set":
        if level is None:
            raise ToolError("На скільки відсотків?")
        return level
    change = level or step
    return max(0, min(100, current + change if action == "up" else current - change))


def brightness_tool() -> Tool:
    def work(args: BrightnessArgs) -> str:
        try:
            current = windows.brightness()
            if args.action == "get":
                return f"Зараз яскравість {current}%."
            # Нуль на деяких екранах вимикає підсвічування повністю.
            level = max(5, new_level(args.action, args.level, current, STEP))
            windows.set_brightness(level)
        except (OSError, windows.COMError) as error:
            raise ToolError("Яскравість цього екрана змінюється лише кнопками на ньому.") from error
        if level == current:
            return f"Яскравість і так {level}%."
        return f"{'Яскравіше' if level > current else 'Темніше'}, тепер {level}%."

    async def run(args: BrightnessArgs) -> str:
        return await asyncio.to_thread(work, args)

    return Tool(
        name="brightness",
        title="Яскравість екрана",
        description="Змінює або показує яскравість екрана ноутбука.",
        args=BrightnessArgs,
        run=run,
        direct=True,
    )


class WirelessArgs(ToolArgs):
    device: Literal["wifi", "bluetooth"]
    state: Literal["on", "off", "get"] = Field(
        description="on: увімкнути, off: вимкнути, get: дізнатися, чи увімкнено"
    )


_WIRELESS = {"wifi": "вайфай", "bluetooth": "блютуз"}


async def _radios(device: str) -> list:
    from winrt.windows.devices.radios import Radio, RadioKind

    kind = RadioKind.WI_FI if device == "wifi" else RadioKind.BLUETOOTH
    radios = [radio for radio in await Radio.get_radios_async() if radio.kind == kind]
    if not radios:
        raise ToolError(f"Не бачу {_WIRELESS[device]} на цьому комп'ютері.")
    return radios


async def _radio_on(device: str) -> bool:
    from winrt.windows.devices.radios import RadioState

    return any(radio.state == RadioState.ON for radio in await _radios(device))


async def _switch_radio(device: str, on: bool) -> None:
    from winrt.windows.devices.radios import Radio, RadioAccessStatus, RadioState

    if await Radio.request_access_async() != RadioAccessStatus.ALLOWED:
        raise ToolError("Windows не дозволяє мені цим керувати.")
    state = RadioState.ON if on else RadioState.OFF
    for radio in await _radios(device):
        if await radio.set_state_async(state) != RadioAccessStatus.ALLOWED:
            raise ToolError(f"Windows не дала змінити {_WIRELESS[device]}.")


def wireless_tool() -> Tool:
    async def run(args: WirelessArgs) -> str:
        name = _WIRELESS[args.device].capitalize()
        try:
            if args.state == "get":
                return f"{name} {'увімкнено' if await _radio_on(args.device) else 'вимкнено'}."
            await _switch_radio(args.device, args.state == "on")
        except (ImportError, OSError) as error:
            raise ToolError(
                "Не вдалося дізнатися або змінити стан бездротового зв'язку."
            ) from error
        return f"{'Увімкнув' if args.state == 'on' else 'Вимкнув'} {_WIRELESS[args.device]}."

    return Tool(
        name="wireless",
        title="Wi-Fi і Bluetooth",
        description="Вмикає або вимикає Wi-Fi чи Bluetooth, показує, чи увімкнено.",
        args=WirelessArgs,
        run=run,
        # Без зв'язку можуть зупинитися завантаження, навушники, миша чи клавіатура.
        dangerous=lambda args: args.state == "off",
        question=lambda args: (
            f"Вимкнути {'Wi-Fi' if args.device == 'wifi' else 'Bluetooth'}? "
            "Пристрої та програми, які ним користуються, втратять зв'язок."
        ),
        direct=True,
    )


_PAGES = {
    "main": "",
    "wifi": "network-wifi",
    "bluetooth": "bluetooth",
    "sound": "sound",
    "display": "display",
    "night_light": "nightlight",
    "notifications": "notifications",
    "battery": "batterysaver",
    "storage": "storagesense",
    "apps": "appsfeatures",
    "startup": "startupapps",
    "background": "personalization-background",
    "theme": "colors",
    "language": "regionlanguage",
    "date_time": "dateandtime",
    "printers": "printers",
    "mouse": "mousetouchpad",
    "microphone": "privacy-microphone",
    "update": "windowsupdate",
}


class SettingsArgs(ToolArgs):
    page: Literal[tuple(_PAGES)] = Field("main", description="Розділ; main: головна сторінка")


def windows_settings_tool() -> Tool:
    async def run(args: SettingsArgs) -> str:
        try:
            os.startfile(f"ms-settings:{_PAGES[args.page]}")
        except OSError as error:
            raise ToolError("Не вдалося відкрити налаштування.") from error
        return "Відкриваю налаштування."

    return Tool(
        name="windows_settings",
        title="Відкривати налаштування Windows",
        description="Відкриває налаштування Windows на потрібному розділі. Сама нічого не змінює.",
        args=SettingsArgs,
        run=run,
        direct=True,
    )


class TypeTextArgs(ToolArgs):
    text: str = Field(min_length=1, max_length=2000, description="Текст, який треба ввести")


def printable(text: str) -> str:
    """Без Enter і Tab: набраний текст не може сам відправитися або виконатися як команда."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\s]+", " ", text).strip()


def type_text_tool() -> Tool:
    async def run(args: TypeTextArgs) -> str:
        text = printable(args.text)
        if not text:
            raise ToolError("Немає тексту для введення.")
        window = await asyncio.to_thread(windows.active)
        if window is None:
            raise ToolError("Спершу клацніть у вікні, куди вводити текст.")
        await asyncio.to_thread(windows.type_text, text)
        return vary("Написав.", "Є, написав.")

    return Tool(
        name="type_text",
        title="Набирати текст",
        description="Друкує продиктований текст в активному вікні, замість клавіатури. "
        "Лише коли просять надрукувати, набрати або ввести.",
        args=TypeTextArgs,
        run=run,
        direct=True,
    )

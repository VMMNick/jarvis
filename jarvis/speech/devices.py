"""Мікрофони й динаміки, які бачить Windows."""

import logging
from typing import Literal

Kind = Literal["input", "output"]

log = logging.getLogger(__name__)


def _devices(kind: Kind) -> dict[str, int]:
    import sounddevice

    # Кожен пристрій повторюється в кількох звукових системах Windows, беремо типову.
    api = sounddevice.query_hostapis(sounddevice.default.hostapi)
    devices: dict[str, int] = {}
    for index in api["devices"]:
        device = sounddevice.query_devices(index)
        if device[f"max_{kind}_channels"]:
            devices.setdefault(device["name"], index)
    return devices


def names(kind: Kind) -> dict[str, str]:
    """Повна назва пристрою і та, за якою його шукає find.

    Типова звукова система обрізає назви до 31 символу, тому повні беремо в інших.
    """
    import sounddevice

    full = [device["name"] for device in sounddevice.query_devices()]
    return {
        max((name for name in full if name.startswith(short)), key=len): short
        for short in _devices(kind)
        # Це той самий типовий пристрій, він уже є у списку окремо.
        if not short.startswith("Microsoft Sound Mapper")
    }


def find(name: str, kind: Kind) -> int | None:
    """Номер пристрою або None для типового, зокрема коли вибраний від'єднано."""
    if not name:
        return None
    index = _devices(kind).get(name)
    if index is None:
        log.warning("Пристрій «%s» не знайдено, використовую типовий.", name)
    return index

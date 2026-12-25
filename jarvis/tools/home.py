"""Розумний дім: лампи, розетки, штори, клімат, пилосос і датчики.

Функція додаткова: доки користувач нічого не підключив, моделі про неї не розповідають, тож
решті вона не заважає. Є два способи підключення: Home Assistant, який знає пристрої
будь-яких марок, або Wi-Fi пристрої Shelly й Tasmota напряму, без хмари та посередників.
"""

import asyncio
import ipaddress
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field

from jarvis import vault
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.text import mentions, number, words

NAME = "home"
NOT_CONNECTED = "Розумний дім не підключено. Це можна зробити в налаштуваннях."
GUARDED = (
    "Замків, дверей, воріт і сигналізації я не відчиняю й не вимикаю: "
    "таку команду може подати хтось чужий."
)
LATER = "Пристроями керую лише одразу й без винятків, відкладати команди поки не вмію."
# Пристрій у домашній мережі відповідає за частку секунди.
_TIMEOUT = httpx.Timeout(10, connect=3)
# Стільки не питаємо знову: список для впізнавання фраз або адресу, яка не відповіла.
_LIST_SECONDS, _PAUSE_SECONDS = 600, 60
_SHOWN = 6
# А стільки назв зручно слухати після виконаної дії.
_SPOKEN = 3

Action = Literal["on", "off", "open", "close", "set", "status"]


@dataclass(frozen=True)
class Device:
    id: str
    name: str
    # light, socket, cover, climate, fan, vacuum, lock, temperature або humidity.
    kind: str
    room: str = ""
    # on, off, open, closed... або порожньо, якщо стан невідомий.
    state: str = ""
    # Яскравість або положення у відсотках; температура або вологість.
    level: float | None = None
    # Температура, задана кондиціонеру чи термостату.
    target: float | None = None
    low: float = 0
    high: float = 100
    adjustable: bool = False
    online: bool = True


# Як називають вид пристроїв, якщо не кажуть точної назви.
_KINDS = {
    "light": r"світл\w*|ламп\w*|освітлен\w*|light\w*|lamp\w*",
    "socket": r"розет\w*|вимикач\w*",
    "cover": r"штор\w*|жалюзі|ролет\w*|фіранк\w*|завіс\w*",
    "climate": r"кондиціонер\w*|кондиціонір\w*|кондер\w*|термостат\w*|опаленн\w*|обігрівач\w*|клімат\w*",
    "fan": r"вентилятор\w*",
    "vacuum": r"пилосос\w*|порохотяг\w*",
    "lock": r"замок|замк\w*",
    "temperature": r"температур\w*|градус\w*|тепло|холодно",
    "humidity": r"вологіст\w*|вологост\w*",
}
_FILLERS = set(
    "в у на з із зі до й і та а все усе всі усі всю усю весь увесь всюди скрізь зараз мені нам мене нас "
    "там тут є чи яка який яке які".split()
)
_WHOLE = re.compile(r"\b[ву]?(?:се|сі|сю|есь|сюди)\b|\bскрізь\b", re.IGNORECASE)
# Реле зі звичайною назвою «Світло в коридорі» для користувача є лампою.
_LAMP = re.compile(
    rf"\b(?:{_KINDS['light']}|люстр\w*|торшер|нічник|гірлянд\w*|бра)\b", re.IGNORECASE
)
_GUARDS = re.compile(
    r"\b(?:замок|замк\w*|двер\w*|ворот\w*|воріт|хвіртк\w*|гараж\w*|шлагбаум\w*|сигналізац\w*|"
    r"door\w*|gate\w*|garage\w*|lock\w*|alarm\w*)\b",
    re.IGNORECASE,
)
# «Вимкни комп'ютер» не означає розетку комп'ютера: так зникло б незбережене.
_THIS_PC = re.compile(
    r"\b(?:комп['’ʼ]?ютер\w*|комп|пк|ноут\w*|екран\w*|монітор\w*|звук\w*|мікрофон\w*|музик\w*|"
    r"блютуз\w*|bluetooth|вай[- ]?фа\w*|wi-?fi|інтернет\w*|режим\w*)\b",
    re.IGNORECASE,
)

_CAN: dict[str, set[str]] = {
    "on": {"light", "socket", "cover", "climate", "fan", "vacuum", "lock"},
    "off": {"light", "socket", "cover", "climate", "fan", "vacuum", "lock"},
    "open": {"cover", "lock"},
    "close": {"cover", "lock"},
    "set": {"light", "cover", "climate", "fan"},
    "status": set(_KINDS),
}


def _tokens(query: str) -> list[str]:
    return [word for word in re.findall(r"[\w'’ʼ-]+", query.lower()) if word not in _FILLERS]


def _is_kind(word: str, device: Device) -> bool:
    if re.fullmatch(_KINDS[device.kind], word):
        return True
    # Кондиціонер теж знає, скільки градусів у кімнаті.
    warm = device.kind == "climate" and device.level is not None
    return warm and bool(re.fullmatch(_KINDS["temperature"], word))


def _guarded(device: Device) -> bool:
    return device.kind == "lock" or (device.kind != "light" and bool(_GUARDS.search(device.name)))


def choose(query: str, action: str, devices: Iterable[Device]) -> list[Device]:
    """Пристрої, яких стосується прохання. Кидає ToolError, якщо незрозуміло, яких саме.

    Кожне слово має щось означати: назву, кімнату або вид пристрою. Тому «світло через
    годину» чи «світло, крім кухні» не вмикає нічого, замість того щоб виконати половину.
    """
    asked = _tokens(query)
    able = [device for device in devices if device.kind in _CAN[action]]
    if not asked:
        raise ToolError("Скажіть, який саме пристрій: усе разом я не вмикаю й не вимикаю.")
    kinds = any(re.fullmatch(pattern, word) for pattern in _KINDS.values() for word in asked)
    found = [
        device
        for device in able
        if all(
            _is_kind(word, device) or _named(word, f"{device.name} {device.room}") for word in asked
        )
    ]
    if not found or (action != "status" and not kinds and _THIS_PC.search(query)):
        raise ToolError(_unknown(query, able))
    # «Вимкни люстру» є про люстру, навіть якщо в кімнаті «Люстра» є ще лампи. Датчик із назвою
    # «Температура» решти датчиків не затуляє.
    exact = [
        device
        for device in found
        if device.kind not in ("temperature", "humidity")
        and len(words(device.name)) == len(asked)
        and all(_named(word, device.name) for word in asked)
    ]
    if exact and not _WHOLE.search(query):
        found = exact
    if action == "status":
        return found
    safe = [
        device
        for device in found
        if not _guarded(device) or (device.kind == "lock" and action == "close")
    ]
    if not safe:
        raise ToolError(GUARDED)
    if not kinds and len(safe) > 1:
        # «Вимкни на кухні» означає світло, а не холодильник у розетці.
        safe = [device for device in safe if device.kind == "light"] or safe
    if len(safe) > 1 and (
        len({device.kind for device in safe}) > 1 or safe[0].kind not in ("light", "cover")
    ):
        raise ToolError(f"Що саме: {_names(safe)}?")
    return safe


def _named(word: str, text: str) -> bool:
    if len(words(word)[0] if words(word) else "") <= 2:
        return word in text.lower().split()
    return mentions(word, text)


def _names(devices: list[Device], limit: int = _SHOWN) -> str:
    names = [
        f"{device.name} ({device.room})"
        if device.room and sum(other.name == device.name for other in devices) > 1
        else device.name
        for device in devices
    ]
    more = f" і ще {len(names) - limit}" if len(names) > limit else ""
    return ", ".join(names[:limit]) + more


def _unknown(query: str, able: list[Device]) -> str:
    known = f" Знаю такі: {_names(able)}." if able else ""
    return f"Не знаю пристрою «{query}», який це вміє.{known}"


# Запити


class Refused(ToolError):
    """Пристрій відповів, але відмовив."""


def _is_local(host: str) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home", ".home.arpa"))
    return address.is_private and not address.is_unspecified


def clean_home(text: str) -> str:
    """Адреса Home Assistant або ToolError. Ключ не можна слати відкритим текстом в інтернет."""
    text = text.strip()
    bare = "://" not in text
    try:
        parts = urlsplit(f"http://{text}" if bare else text)
        host, port = parts.hostname, parts.port
    except ValueError:
        host = port = None
    if not host or parts.scheme not in ("http", "https") or parts.username or " " in host:
        raise ToolError("Вставте адресу Home Assistant, наприклад http://homeassistant.local:8123")
    if parts.scheme == "http" and not _is_local(host):
        raise ToolError("Адреса поза домашньою мережею має починатися з https://")
    name = f"[{host}]" if ":" in host else host
    if port is None and bare:
        port = 8123
    return f"{parts.scheme}://{name}" + (f":{port}" if port else "")


def clean_device(text: str) -> str:
    """Адреса Wi-Fi пристрою в домашній мережі, без http:// і шляху."""
    text = re.sub(r"^http://", "", text.strip(), flags=re.IGNORECASE).split("/")[0]
    try:
        parts = urlsplit(f"http://{text}")
        host, port = parts.hostname, parts.port
    except ValueError:
        host = port = None
    if not host or parts.username or not re.fullmatch(r"[\w.-]+", host) or not _is_local(host):
        raise ToolError("Вставте адресу пристрою в домашній мережі, наприклад 192.168.1.50")
    return f"{host}:{port}" if port else host


async def _request(
    client: httpx.AsyncClient, method: str, url: str, **options: Any
) -> httpx.Response:
    # У помилках httpx є адреса, тож далі їх не передаємо.
    try:
        return await client.request(method, url, **options)
    except httpx.HTTPError:
        raise ToolError("не на зв'язку") from None


_SERVICES = {
    ("cover", "on"): "open_cover",
    ("cover", "open"): "open_cover",
    ("cover", "off"): "close_cover",
    ("cover", "close"): "close_cover",
    ("cover", "set"): "set_cover_position",
    ("lock", "close"): "lock",
    ("vacuum", "on"): "start",
    ("vacuum", "off"): "return_to_base",
    ("climate", "set"): "set_temperature",
    ("fan", "set"): "set_percentage",
}
_VALUES = {
    "light": "brightness_pct",
    "cover": "position",
    "climate": "temperature",
    "fan": "percentage",
}
_DOMAINS = {
    "light": "light",
    "switch": "socket",
    "cover": "cover",
    "climate": "climate",
    "fan": "fan",
    "vacuum": "vacuum",
    "lock": "lock",
}
# Кімнати є лише в шаблонах; звичайний список станів їх не містить.
_ROOMS = (
    "[{% for s in states if s.domain in "
    f"{[*_DOMAINS, 'sensor']}"
    " %}{{ [s.entity_id, area_name(s.entity_id), is_hidden_entity(s.entity_id)] | to_json }}"
    "{{ '' if loop.last else ',' }}{% endfor %}]"
)
_NO_KEY = "Home Assistant не прийняв токен. Створіть новий і підключіть ще раз."


class HomeAssistant:
    def __init__(self, saved: dict[str, str], client: httpx.AsyncClient) -> None:
        self._url, self._client = saved["address"], client
        self._headers = {"Authorization": f"Bearer {saved['token']}"}

    async def _ask(self, method: str, path: str, **options: Any) -> httpx.Response:
        try:
            response = await _request(
                self._client, method, f"{self._url}/api/{path}", headers=self._headers, **options
            )
        except ToolError:
            raise ToolError("Home Assistant не на зв'язку.") from None
        if response.status_code == 401:
            raise ToolError(_NO_KEY)
        return response

    async def devices(self) -> list[Device]:
        response = await self._ask("GET", "states")
        try:
            states = response.json() if response.status_code == 200 else None
        except ValueError:
            states = None
        if not isinstance(states, list):
            raise ToolError("За цією адресою немає Home Assistant.")
        rooms = await self._rooms()
        found = []
        for item in states:
            room, hidden = rooms.get(item["entity_id"], ("", False))
            if not hidden and (device := _entity(item, room)):
                found.append(device)
        return found

    async def _rooms(self) -> dict[str, tuple[str, bool]]:
        # Без прав адміністратора шаблони заборонені; тоді пристрої лишаються без кімнат.
        response = await self._ask("POST", "template", json={"template": _ROOMS})
        try:
            items = response.json() if response.status_code == 200 else []
            return {entity: (room or "", hidden) for entity, room, hidden in items}
        except (ValueError, TypeError):
            return {}

    async def act(self, devices: list[Device], action: str, value: int | None) -> None:
        """Одна дія для всіх пристроїв одного домену: лампи вмикаються разом."""
        groups: dict[str, list[Device]] = {}
        for device in devices:
            groups.setdefault(device.id.split(".")[0], []).append(device)
        for domain, group in groups.items():
            kind = group[0].kind
            service = _SERVICES.get((kind, action), "turn_off" if action == "off" else "turn_on")
            data: dict[str, Any] = {"entity_id": [device.id for device in group]}
            if action == "set":
                data[_VALUES[kind]] = value
            response = await self._ask("POST", f"services/{domain}/{service}", json=data)
            if response.status_code != 200:
                raise Refused("Home Assistant не зміг цього виконати.")


def _entity(item: dict[str, Any], room: str) -> Device | None:
    more = item.get("attributes") or {}
    domain, state = item["entity_id"].split(".")[0], str(item.get("state", ""))
    name = " ".join(str(more.get("friendly_name") or item["entity_id"]).split())[:80]
    kind = _DOMAINS.get(domain, "")
    level, target, adjustable = None, None, False
    low, high = 0.0, 100.0
    if domain == "sensor":
        kind = more.get("device_class")
        level = _float(state)
        if kind not in ("temperature", "humidity") or (level is None and not _lost(state)):
            return None
        if "F" in str(more.get("unit_of_measurement")) and level is not None:
            level = (level - 32) / 1.8
    elif kind == "light":
        adjustable = any(mode != "onoff" for mode in more.get("supported_color_modes") or [])
        bright = _float(more.get("brightness"))
        level = max(1, round(bright / 2.55)) if bright else None
    elif kind == "cover":
        if more.get("device_class") in ("garage", "gate", "door"):
            kind = "lock"
        level = _float(more.get("current_position"))
        # Біти можливостей: 4 означає «поставити в положення».
        adjustable = bool(int(more.get("supported_features") or 0) & 4)
    elif kind == "climate":
        level, target = _float(more.get("current_temperature")), _float(more.get("temperature"))
        low, high = _float(more.get("min_temp")) or 5, _float(more.get("max_temp")) or 35
        adjustable = bool(int(more.get("supported_features") or 0) & 1)
    elif kind == "fan":
        level = _float(more.get("percentage"))
        adjustable = bool(int(more.get("supported_features") or 0) & 1)
    elif kind == "socket" and _LAMP.search(name):
        kind = "light"
    if not kind:
        return None
    return Device(
        item["entity_id"], name, kind, room, state, level, target, low, high, adjustable,
        not _lost(state),
    )  # fmt: skip


def _lost(state: str) -> bool:
    return state in ("unavailable", "unknown")


def _float(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class WifiDevice:
    """Одне реле або лампа Shelly чи Tasmota: name, address, model і part (яке саме реле)."""

    def __init__(self, saved: dict[str, str], client: httpx.AsyncClient) -> None:
        self._saved, self._client = saved, client
        self.device = Device(
            f"{saved['address']}/{saved['part']}",
            saved["name"],
            "light" if _is_lamp(saved) or _LAMP.search(saved["name"]) else "socket",
            adjustable=_is_lamp(saved),
        )

    async def refresh(self) -> Device:
        """Пристрій разом зі станом."""
        address, part = self._saved["address"], self._saved["part"]
        try:
            if self._saved["model"] == "tasmota":
                state = await _tasmota(self._client, address, "State")
                on, level = state.get(part) == "ON", state.get("Dimmer")
            elif self._saved["model"] == "shelly2":
                state = (await _json(self._client, address, "rpc/Shelly.GetStatus"))[part]
                on, level = state["output"], state.get("brightness")
            else:
                state = await _json(self._client, address, part)
                on = state["ison"]
                level = state.get("gain" if state.get("mode") == "color" else "brightness")
        except Refused:
            raise
        except (ToolError, KeyError, TypeError):
            return replace(self.device, online=False)
        return replace(
            self.device,
            state="on" if on else "off",
            level=_float(level) if on and self.device.adjustable else None,
        )

    async def act(self, action: str, value: int | None) -> None:
        address, part = self._saved["address"], self._saved["part"]
        on = action != "off"
        if self._saved["model"] == "tasmota":
            command = f"Dimmer {value}" if action == "set" else f"{part} {'ON' if on else 'OFF'}"
            answer = await _tasmota(self._client, address, command)
            done = action == "set" and "Dimmer" in answer or answer.get(part) == command.split()[-1]
        elif self._saved["model"] == "shelly2":
            kind, number_ = part.split(":")
            method = "Light" if kind == "light" else "Switch"
            params = {"id": number_, "on": str(on).lower()}
            if action == "set":
                params["brightness"] = str(value)
            await _json(self._client, address, f"rpc/{method}.Set", params)
            done = True
        else:
            params = {"turn": "on" if on else "off"}
            if action == "set":
                # У кольоровому режимі яскравість називається gain; зайве лампа пропускає.
                params |= {"brightness": str(value), "gain": str(value)}
            answer = await _json(self._client, address, part, params)
            done = isinstance(answer, dict) and answer.get("ison") == on
        if not done:
            raise Refused("пристрій не виконав команду")


def _is_lamp(saved: dict[str, str]) -> bool:
    if saved["model"] == "tasmota":
        return saved.get("dimmer") == "yes"
    return not saved["part"].startswith(("relay", "switch"))


async def _json(
    client: httpx.AsyncClient, address: str, path: str, params: dict[str, str] | None = None
) -> Any:
    response = await _request(client, "GET", f"http://{address}/{path}", params=params)
    if response.status_code == 401:
        raise Refused(PROTECTED)
    if response.status_code != 200:
        raise ToolError("пристрій не виконав команду")
    try:
        return response.json()
    except ValueError:
        raise ToolError("пристрій відповів незрозуміло") from None


PROTECTED = "Пристрій захищено паролем. Такі пристрої підключайте через Home Assistant."


async def _tasmota(client: httpx.AsyncClient, address: str, command: str) -> dict[str, Any]:
    answer = await _json(client, address, "cm", {"cmnd": command})
    if not isinstance(answer, dict):
        raise ToolError("пристрій відповів незрозуміло")
    if "Need user" in str(answer.get("WARNING")):
        raise Refused(PROTECTED)
    return answer


async def detect(name: str, entered: str, client: httpx.AsyncClient) -> list[dict[str, str]]:
    """Впізнає Wi-Fi пристрій і повертає по запису на кожне його реле чи лампу."""
    name, address = " ".join(name.split())[:60], clean_device(entered)
    if not words(name):
        raise ToolError("Дайте пристрою назву, наприклад «Лампа у спальні».")
    model, parts, dimmer = "", [], ""
    try:
        about = await _json(client, address, "shelly")
    except Refused:
        raise
    except ToolError as error:
        if "зв'язку" in str(error):
            raise ToolError(f"Пристрій {address} не відповідає. Перевірте адресу.") from None
        about = None
    if isinstance(about, dict) and about.get("gen", 1) >= 2:
        if about.get("auth_en"):
            raise ToolError(PROTECTED)
        status = await _json(client, address, "rpc/Shelly.GetStatus")
        model = "shelly2"
        parts = [key for key in status if re.fullmatch(r"(?:switch|light):\d+", key)]
    elif isinstance(about, dict) and "type" in about:
        if about.get("auth"):
            raise ToolError(PROTECTED)
        model = "shelly1"
        settings = await _json(client, address, "settings")
        lamps = settings.get("mode") if about["type"] == "SHRGBW2" else "light"
        if settings.get("mode") != "roller":
            parts = [f"relay/{index}" for index, _ in enumerate(settings.get("relays") or [])]
        parts += [f"{lamps}/{index}" for index, _ in enumerate(settings.get("lights") or [])]
    else:
        try:
            state = await _tasmota(client, address, "State")
        except Refused:
            raise
        except ToolError:
            state = {}
        model = "tasmota"
        parts = [key for key in state if re.fullmatch(r"POWER\d*", key)]
        dimmer = "yes" if "Dimmer" in state and len(parts) == 1 else ""
    if not parts:
        raise ToolError(
            "За цією адресою немає лампи чи реле Shelly або Tasmota. "
            "Пристрої інших марок підключайте через Home Assistant."
        )
    return [
        {
            "name": name if len(parts) == 1 else f"{name} {index}",
            "address": address,
            "model": model,
            "part": part,
            **({"dimmer": dimmer} if dimmer else {}),
        }
        for index, part in enumerate(parts, 1)
    ]


def client(transport: httpx.AsyncBaseTransport | None = None) -> httpx.AsyncClient:
    # Без переспрямувань: ключ не має піти на іншу адресу.
    return httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False, transport=transport)


async def check(address: str, token: str) -> tuple[dict[str, str], int]:
    """Перевірене підключення до Home Assistant і кількість знайдених пристроїв."""
    saved = {"address": clean_home(address), "token": "".join(token.split())}
    if not re.fullmatch(r"[\x21-\x7e]+", saved["token"]):
        raise ToolError("Вставте токен доступу з Home Assistant.")
    async with client() as connection:
        return saved, len(await HomeAssistant(saved, connection).devices())


async def check_device(name: str, address: str) -> list[dict[str, str]]:
    async with client() as connection:
        return await detect(name, address, connection)


def connected() -> bool:
    try:
        return bool(vault.read(vault.HOME) or vault.read(vault.DEVICES))
    except vault.VaultError:
        return False


class HomeArgs(ToolArgs):
    action: Action = Field(description="set: яскравість, положення, температура")
    device: str = Field(
        min_length=1,
        max_length=100,
        description="Назва або вид і кімната: світло в спальні. Якщо всюди, лише вид: світло",
    )
    value: int | None = Field(
        None, ge=0, le=100, description="Для set: 0-100 відсотків або градуси"
    )


_VERBS = {
    "on": r"увімкни|ввімкни|вімкни|включи|вруби|запали|засвіти|увімкнути|ввімкнути|включити|запусти",
    "off": r"вимкни|виключи|вируби|погаси|загаси|вимкнути|виключити|погасити",
    "open": r"відкрий|відчини|підніми|відкрити|підняти",
    "close": r"закрий|зачини|опусти|замкни|закрити|зачинити|опустити",
}
_POLITE = re.compile(
    r"\b(?:джарвіс|jarvis|будь ласка|прошу|можеш|можете|слухай|давай|ну)\b", re.IGNORECASE
)
_COMMAND = re.compile(
    rf"(?:{'|'.join(f'(?P<{action}>{verbs})' for action, verbs in _VERBS.items())})\s+(?P<device>.+)",
    re.IGNORECASE,
)
_LEVEL = re.compile(
    r"(?:зроби|постав|встанови|увімкни|ввімкни|включи|опусти|підніми|відкрий|закрий)\s+(?P<device>.+?)\s+"
    r"(?:на\s+)?(?P<value>\d{1,3})\s*(?:%|°|відсот\w*|градус\w*)?",
    re.IGNORECASE,
)
_LATER = re.compile(
    r"\b(?:через|після|коли|якщо|крім|окрім|щодня|щоранку|щовечора|завтра|опівночі)\b"
    r"|\bо(?:б)?\s+\d|\bна\s+\d+\s+(?:хвилин|годин|секунд)",
    re.IGNORECASE,
)


def understand(text: str) -> HomeArgs | None:
    """Проста команда, яку може виконати код; чи є такий пристрій, вирішить функція."""
    said = " ".join(re.sub(r"[,.!?;]+(?=\s|$)", " ", _POLITE.sub(" ", text)).split())
    if len(said) > 100 or _LATER.search(said):
        return None
    if (found := _LEVEL.fullmatch(said)) and int(found["value"]) <= 100:
        return HomeArgs(action="set", device=found["device"], value=int(found["value"]))
    if found := _COMMAND.fullmatch(said):
        action = next(name for name in _VERBS if found[name])
        return HomeArgs(action=action, device=found["device"])
    return None


def asks_later(text: str) -> bool:
    """«Вимкни світло через годину»: мала модель вимкнула б одразу."""
    return bool(_LATER.search(text))


class Home:
    """Усі підключені пристрої. Підключення читаються щоразу, тож нові працюють одразу."""

    def __init__(
        self,
        read: Callable[[str], Any] = vault.read,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._read, self._transport = read, transport
        self._known: tuple[float, Any, list[Device]] | None = None
        self._silent: tuple[float, Any] | None = None

    async def __call__(self, args: HomeArgs) -> str:
        try:
            saved = await asyncio.to_thread(self._read, vault.HOME)
            wifi = await asyncio.to_thread(self._read, vault.DEVICES) or []
        except vault.VaultError as error:
            raise ToolError(str(error)) from error
        if not saved and not wifi:
            raise ToolError(NOT_CONNECTED)
        async with client(self._transport) as connection:
            direct = {}
            for item in wifi:
                device = WifiDevice(item, connection)
                direct[device.device.id] = device
            hub = HomeAssistant(saved, connection) if saved else None
            listed, trouble = await self._listed(hub, saved, fresh=args.action == "status")
            known = [*listed, *(item.device for item in direct.values())]
            try:
                chosen = choose(args.device, args.action, known)
                if hub and not all(device.online for device in chosen):
                    # За час, поки список пам'ятали, пристрій міг повернутися на зв'язок.
                    listed, trouble = await self._listed(hub, saved, fresh=True)
                    known = [*listed, *(item.device for item in direct.values())]
                    chosen = choose(args.device, args.action, known)
            except ToolError:
                if trouble:
                    raise trouble from None
                raise
            if args.action == "status":
                chosen = await asyncio.gather(
                    *(direct[d.id].refresh() if d.id in direct else _same(d) for d in chosen)
                )
                return describe(list(chosen))
            action, value = args.action, args.value
            if action == "set":
                chosen, action = _adjustable(chosen, value)
            ready = [device for device in chosen if device.online]
            if not ready:
                raise ToolError(f"Не на зв'язку: {_names(chosen)}.")
            done, failed = await self._act(hub, direct, ready, action, value)
        if not done:
            raise ToolError(" ".join(failed))
        # Про вимкнені з мережі лампи серед решти мовчимо, інакше слухати про них довелося б щоразу.
        return " ".join([_report(done, action, value), *failed])

    async def _listed(
        self, hub: HomeAssistant | None, saved: Any, fresh: bool
    ) -> tuple[list[Device], ToolError | None]:
        """Пристрої Home Assistant. Список пам'ятаємо, бо його питає і «відкрий хром»."""
        if not hub:
            return [], None
        now = time.monotonic()
        known = self._known and self._known[1] == saved
        if not fresh and known and now - self._known[0] < _LIST_SECONDS:
            return self._known[2], None
        silent = self._silent and self._silent[1] == saved
        if not fresh and silent and now - self._silent[0] < _PAUSE_SECONDS:
            return [], ToolError("Home Assistant не на зв'язку.")
        try:
            devices = await hub.devices()
        except ToolError as error:
            self._known, self._silent = None, (now, saved)
            return [], error
        self._known, self._silent = (now, saved, devices), None
        return devices, None

    async def _act(
        self,
        hub: HomeAssistant | None,
        direct: dict[str, WifiDevice],
        devices: list[Device],
        action: str,
        value: int | None,
    ) -> tuple[list[Device], list[str]]:
        async def one(device: Device) -> None:
            await direct[device.id].act(action, value)

        listed = [device for device in devices if device.id not in direct]
        jobs = [([device], one(device)) for device in devices if device.id in direct]
        if hub and listed:
            jobs.append((listed, hub.act(listed, action, value)))
        results = await asyncio.gather(*(job for _, job in jobs), return_exceptions=True)
        done, failed = [], []
        for (group, _), result in zip(jobs, results, strict=True):
            if isinstance(result, ToolError):
                text = str(result)
                own = text[0].islower() or group[0].id in direct
                failed.append(f"{_names(group)}: {text.rstrip('.')}." if own else text)
                if group is listed:
                    self._known = None
            elif isinstance(result, BaseException):
                raise result
            else:
                done += group
        return done, failed


async def _same(device: Device) -> Device:
    return device


def _adjustable(devices: list[Device], value: int | None) -> tuple[list[Device], str]:
    if value is None:
        raise ToolError("На скільки відсотків або градусів?")
    able = [device for device in devices if device.adjustable]
    if not able:
        # Реле не має яскравості, але «0» чи «100» усе одно зрозумілі.
        if devices[0].kind == "light" and value in (0, 100):
            return devices, "on" if value else "off"
        raise ToolError(f"{_names(devices)}: можна лише ввімкнути або вимкнути.")
    first = able[0]
    if not first.low <= value <= first.high:
        raise ToolError(
            f"{first.name}: можна від {number(first.low)} до {number(first.high)} градусів."
        )
    return able, "off" if value == 0 and first.kind in ("light", "fan") else "set"


_DONE = {
    ("cover", "on"): "Відкрив",
    ("cover", "open"): "Відкрив",
    ("cover", "off"): "Закрив",
    ("cover", "close"): "Закрив",
    ("lock", "close"): "Замкнув",
    ("vacuum", "on"): "Почав прибирати",
    ("vacuum", "off"): "Повертається на базу",
}


def _report(devices: list[Device], action: str, value: int | None) -> str:
    kind = devices[0].kind
    if action == "set":
        return f"{_names(devices, _SPOKEN)}: {value}{' °C' if kind == 'climate' else '%'}."
    done = _DONE.get((kind, action), "Увімкнув" if action == "on" else "Вимкнув")
    return f"{done}: {_names(devices, _SPOKEN)}."


_STATES = {
    "on": "увімкнено",
    "off": "вимкнено",
    "open": "відкрито",
    "opening": "відкривається",
    "closed": "закрито",
    "closing": "закривається",
    "locked": "замкнено",
    "unlocked": "не замкнено",
    "cleaning": "прибирає",
    "returning": "повертається на базу",
    "docked": "на базі",
    "paused": "на паузі",
    "idle": "чекає",
    "error": "потребує уваги",
}


def _state(device: Device) -> str:
    if not device.online:
        return "не на зв'язку"
    level = None if device.level is None else number(device.level, 1)
    if device.kind == "temperature":
        return f"{level} °C"
    if device.kind == "humidity":
        return f"{level}%"
    if device.kind == "climate":
        now = f", у кімнаті {level} °C" if level else ""
        aim = f" на {number(device.target, 1)} °C" if device.target is not None else ""
        return ("вимкнено" if device.state == "off" else f"увімкнено{aim}") + now
    text = _STATES.get(device.state, device.state)
    partly = device.kind == "cover" and device.level not in (None, 0, 100)
    lit = device.kind in ("light", "fan") and device.state == "on" and level
    return f"{text} на {level}%" if partly or lit else text


def describe(devices: list[Device]) -> str:
    """Стан коротко: серед багатьох ламп важливо, які з них світять."""
    if len(devices) > 3 and all(device.kind == "light" for device in devices):
        shining = [device for device in devices if device.state == "on"]
        if not shining:
            return "Усе світло вимкнено."
        return f"Увімкнено: {_names(shining)}. Решту вимкнено."
    parts = [
        f"{_names([device]) if len(devices) == 1 else _title(device)}: {_state(device)}"
        for device in devices[:_SHOWN]
    ]
    more = f"; і ще {len(devices) - _SHOWN}" if len(devices) > _SHOWN else ""
    return "; ".join(parts) + more + "."


def _title(device: Device) -> str:
    return f"{device.name} ({device.room})" if device.room else device.name


def home_tool(home: Home) -> Tool:
    return Tool(
        name=NAME,
        title="Розумний дім",
        description="Пристрої вдома: світло, лампи, розетки, штори, кондиціонер, пилосос, "
        "температура в кімнатах. Не для програм, ігор і самого комп'ютера.",
        args=HomeArgs,
        run=home,
        direct=True,
    )

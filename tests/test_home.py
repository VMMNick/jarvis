import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest

from jarvis import vault
from jarvis.config import ScenarioConfig, load_config
from jarvis.core import Assistant
from jarvis.executor import Executor, Tool, ToolArgs, ToolError
from jarvis.llm import LLM
from jarvis.memory import Memory
from jarvis.tools import build_tools
from jarvis.tools.home import (
    GUARDED,
    LATER,
    Home,
    HomeArgs,
    clean_device,
    clean_home,
    detect,
    home_tool,
    understand,
)

HUB = {vault.HOME: {"address": "http://ha.local:8123", "token": "key"}}


def entity(name, title, state="off", **attributes):
    return {
        "entity_id": name,
        "state": state,
        "attributes": {"friendly_name": title, **attributes},
    }


DIM = {"supported_color_modes": ["brightness"]}
HOUSE = [
    entity("light.a", "Люстра", "on", brightness=128, **DIM),
    entity("light.b", "Торшер", **DIM),
    entity("light.c", "Нічник", supported_color_modes=["onoff"]),
    entity("light.d", "Гірлянда", "unavailable", supported_color_modes=["onoff"]),
    entity("light.e", "Службова"),
    entity("switch.a", "Чайник"),
    entity("switch.b", "Телевізор"),
    entity("switch.c", "Ворота"),
    entity("switch.d", "Світло в коридорі"),
    entity("switch.e", "Комп'ютер"),
    entity("cover.a", "Штори", "closed", current_position=0, supported_features=15),
    entity("cover.b", "Ролети в гаражі", "closed", device_class="garage", supported_features=3),
    entity("lock.a", "Вхідні двері", "locked"),
    entity(
        "climate.a", "Кондиціонер", "cool", current_temperature=24.5, temperature=22,
        min_temp=16, max_temp=30, supported_features=1,
    ),
    entity("sensor.a", "Датчик", "21.46", device_class="temperature", unit_of_measurement="°C"),
    entity("sensor.b", "Батарейка", "80", device_class="battery"),
    entity("vacuum.a", "Пилосос", "docked"),
]  # fmt: skip
ROOMS = {
    "light.a": "Вітальня", "light.b": "Вітальня", "light.c": "Спальня", "light.d": "Спальня",
    "switch.a": "Кухня", "switch.b": "Вітальня", "climate.a": "Спальня", "sensor.a": "Спальня",
}  # fmt: skip


class Hub:
    """Підставний Home Assistant: запам'ятовує команди."""

    def __init__(self, states=HOUSE, template=200, service=200, online=True) -> None:
        self.states, self.template, self.service, self.online = states, template, service, online
        self.commands, self.lists = [], 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.lists += request.url.path == "/api/states"
        if not self.online:
            raise httpx.ConnectError("немає", request=request)
        if request.headers["Authorization"] != "Bearer key":
            return httpx.Response(401)
        if request.url.path == "/api/states":
            return httpx.Response(200, json=self.states)
        if request.url.path == "/api/template":
            rooms = [
                [item["entity_id"], ROOMS.get(item["entity_id"]), item["entity_id"] == "light.e"]
                for item in self.states
            ]
            return httpx.Response(self.template, json=rooms)
        self.commands.append(
            (request.url.path[len("/api/services/") :], json.loads(request.read()))
        )
        return httpx.Response(self.service, json=[])


def tell(hub, action, device, value=None, saved=HUB):
    home = Home(saved.get, httpx.MockTransport(hub))
    return asyncio.run(home(HomeArgs(action=action, device=device, value=value)))


@pytest.mark.parametrize(
    ("action", "device", "value", "service", "data", "answer"),
    [
        ("on", "світло у вітальні", None, "light/turn_on", {"entity_id": ["light.a", "light.b"]},
         "Увімкнув: Люстра, Торшер."),
        ("off", "люстру", None, "light/turn_off", {"entity_id": ["light.a"]}, "Вимкнув: Люстра."),
        ("set", "торшер", 40, "light/turn_on", {"entity_id": ["light.b"], "brightness_pct": 40},
         "Торшер: 40%."),
        ("set", "торшер", 0, "light/turn_off", {"entity_id": ["light.b"]}, "Вимкнув: Торшер."),
        ("on", "світло в коридорі", None, "switch/turn_on", {"entity_id": ["switch.d"]},
         "Увімкнув: Світло в коридорі."),
        ("on", "чайник", None, "switch/turn_on", {"entity_id": ["switch.a"]}, "Увімкнув: Чайник."),
        ("on", "світло у спальні", None, "light/turn_on", {"entity_id": ["light.c"]},
         "Увімкнув: Нічник."),
        ("open", "штори", None, "cover/open_cover", {"entity_id": ["cover.a"]}, "Відкрив: Штори."),
        ("set", "штори", 30, "cover/set_cover_position", {"entity_id": ["cover.a"], "position": 30},
         "Штори: 30%."),
        ("set", "кондиціонер", 21, "climate/set_temperature",
         {"entity_id": ["climate.a"], "temperature": 21}, "Кондиціонер: 21 °C."),
        ("close", "вхідні двері", None, "lock/lock", {"entity_id": ["lock.a"]},
         "Замкнув: Вхідні двері."),
        ("off", "пилосос", None, "vacuum/return_to_base", {"entity_id": ["vacuum.a"]},
         "Повертається на базу: Пилосос."),
    ],
)  # fmt: skip
def test_commands(action, device, value, service, data, answer):
    hub = Hub()
    assert tell(hub, action, device, value) == answer
    assert hub.commands == [(service, data)]


@pytest.mark.parametrize(
    ("action", "device", "value", "expected"),
    [
        ("open", "вхідні двері", None, GUARDED),
        ("on", "ворота", None, GUARDED),
        ("off", "ворота", None, GUARDED),
        ("open", "ролети в гаражі", None, GUARDED),
        ("off", "комп'ютер", None, "Не знаю"),
        ("off", "все", None, "який саме"),
        ("on", "світло крім кухні", None, "Не знаю"),
        ("off", "телевізор і чайник", None, "Не знаю"),
        ("on", "гірлянда", None, "Не на зв'язку: Гірлянда"),
        ("on", "службова", None, "Не знаю"),
        ("set", "нічник", 40, "лише ввімкнути"),
        ("set", "торшер", None, "скільки"),
        ("set", "кондиціонер", 50, "від 16 до 30"),
    ],
)
def test_nothing_happens_when_refused(action, device, value, expected):
    hub = Hub()
    with pytest.raises(ToolError, match=expected.replace("(", r"\(")):
        tell(hub, action, device, value)
    assert not hub.commands


def test_sockets_are_never_switched_together():
    hub = Hub([entity("switch.a", "Чайник"), entity("switch.b", "Холодильник")])
    with pytest.raises(ToolError, match="Що саме: Чайник, Холодильник"):
        tell(hub, "off", "розетки")
    assert not hub.commands


def test_state():
    assert tell(Hub(), "status", "люстра") == "Люстра: увімкнено на 50%."
    assert "Датчик (Спальня): 21,5 °C" in tell(Hub(), "status", "температура в спальні")
    assert "у кімнаті 24,5 °C" in tell(Hub(), "status", "температура в спальні")
    assert tell(Hub(), "status", "вхідні двері") == "Вхідні двері: замкнено."
    assert tell(Hub(), "status", "світло") == "Увімкнено: Люстра. Решту вимкнено."


def test_hub_troubles_are_explained():
    with pytest.raises(ToolError, match="не на зв'язку"):
        tell(Hub(online=False), "on", "люстра")
    with pytest.raises(ToolError, match="не прийняв токен"):
        tell(Hub(), "on", "люстра", saved={vault.HOME: {**HUB[vault.HOME], "token": "old"}})
    with pytest.raises(ToolError, match="не зміг"):
        tell(Hub(service=500), "on", "люстра")
    # Без прав адміністратора кімнат не видно, але назви працюють.
    assert tell(Hub(template=403), "on", "люстра") == "Увімкнув: Люстра."


def test_list_is_remembered_and_silence_too():
    async def twice(hub):
        home = Home(HUB.get, httpx.MockTransport(hub))
        for _ in range(3):
            try:
                await home(HomeArgs(action="on", device="хром"))
            except ToolError:
                pass
        return hub.lists

    assert asyncio.run(twice(Hub())) == 1
    assert asyncio.run(twice(Hub(online=False))) == 1


# Wi-Fi пристрої


class Wifi:
    def __init__(self, answers) -> None:
        self.answers, self.asked = answers, []

    def __call__(self, request):
        path = request.url.path.lstrip("/")
        query = {key: value[0] for key, value in parse_qs(request.url.query.decode()).items()}
        self.asked.append((path, query))
        answer = self.answers.get(f"{path}:{query['cmnd']}" if "cmnd" in query else path)
        return httpx.Response(404) if answer is None else httpx.Response(200, json=answer)


SHELLY1 = {
    "shelly": {"type": "SHSW-25", "auth": False},
    "settings": {"mode": "relay", "relays": [{}, {}]},
    "relay/1": {"ison": True},
}
SHELLY2 = {
    "shelly": {"gen": 3, "app": "DimmerG3", "auth_en": False},
    "rpc/Shelly.GetStatus": {"light:0": {"output": True, "brightness": 35}, "sys": {}},
    "rpc/Light.Set": {},
}
TASMOTA = {
    "cm:State": {"POWER": "OFF", "Dimmer": 10},
    "cm:POWER ON": {"POWER": "ON"},
    "cm:Dimmer 40": {"POWER": "ON", "Dimmer": 40},
}


def found(answers, name="Лампа"):
    async def run():
        transport = httpx.MockTransport(Wifi(answers))
        async with httpx.AsyncClient(transport=transport) as client:
            return await detect(name, "http://192.168.1.50/", client)

    return asyncio.run(run())


@pytest.mark.parametrize(
    ("answers", "action", "device", "value", "asked", "answer"),
    [
        (SHELLY1, "on", "лампа 2", None, ("relay/1", {"turn": "on"}), "Увімкнув: Лампа 2."),
        (SHELLY2, "set", "лампа", 40,
         ("rpc/Light.Set", {"id": "0", "on": "true", "brightness": "40"}), "Лампа: 40%."),
        (SHELLY2, "status", "лампа", None, ("rpc/Shelly.GetStatus", {}),
         "Лампа: увімкнено на 35%."),
        (TASMOTA, "on", "лампа", None, ("cm", {"cmnd": "POWER ON"}), "Увімкнув: Лампа."),
        (TASMOTA, "set", "лампа", 40, ("cm", {"cmnd": "Dimmer 40"}), "Лампа: 40%."),
        (TASMOTA, "status", "лампа", None, ("cm", {"cmnd": "State"}), "Лампа: вимкнено."),
    ],
)  # fmt: skip
def test_wifi_devices_are_recognised_and_work(answers, action, device, value, asked, answer):
    wifi = Wifi(answers)
    assert tell(wifi, action, device, value, {vault.DEVICES: found(answers)}) == answer
    assert wifi.asked == [asked]


def test_unknown_or_protected_wifi_device_is_not_added():
    with pytest.raises(ToolError, match="інших марок"):
        found({})
    with pytest.raises(ToolError, match="паролем"):
        found({"shelly": {"gen": 2, "auth_en": True}})
    with pytest.raises(ToolError, match="паролем"):
        found({"cm:State": {"WARNING": "Need user=<username>&password=<password>"}})
    with pytest.raises(ToolError, match="назву"):
        found(SHELLY1, name=" ")


def test_silent_wifi_device():
    def silent(request):
        raise httpx.ConnectTimeout("немає", request=request)

    saved = {vault.DEVICES: found(TASMOTA)}
    with pytest.raises(ToolError, match="Лампа: не на зв'язку"):
        tell(silent, "on", "лампа", saved=saved)
    assert tell(silent, "status", "лампа", saved=saved) == "Лампа: не на зв'язку."


# Адреси


@pytest.mark.parametrize(
    ("entered", "address"),
    [
        ("homeassistant.local", "http://homeassistant.local:8123"),
        (" http://192.168.1.10:8123/lovelace/0 ", "http://192.168.1.10:8123"),
        ("https://dim.example.com/", "https://dim.example.com"),
    ],
)
def test_hub_address(entered, address):
    assert clean_home(entered) == address


@pytest.mark.parametrize(
    "entered", ["", "http://dim.example.com:8123", "ftp://ha.local", "http://8.8.8.8", "http://a:x"]
)
def test_key_never_goes_unprotected_to_the_internet(entered):
    with pytest.raises(ToolError):
        clean_home(entered)


def test_wifi_device_must_be_at_home():
    assert clean_device("http://192.168.1.50/") == "192.168.1.50"
    for entered in ("", "8.8.8.8", "example.com", "user@192.168.1.5", "0.0.0.0"):
        with pytest.raises(ToolError):
            clean_device(entered)


# Розмова


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Увімкни світло у спальні", ("on", "світло у спальні", None)),
        ("Джарвіс, погаси, будь ласка, люстру.", ("off", "люстру", None)),
        ("Постав кондиціонер на 22 градуси", ("set", "кондиціонер", 22)),
        ("Зроби світло на кухні 40%", ("set", "світло на кухні", 40)),
        ("Закрий штори", ("close", "штори", None)),
        ("Увімкни світло через 10 хвилин", None),
        ("Не вмикай світло", None),
        ("Чи вимкнене світло?", None),
        ("Яка погода?", None),
    ],
)
def test_simple_commands_need_no_model(text, expected):
    wish = understand(text)
    assert (wish and (wish.action, wish.device, wish.value)) == expected


def talk(fake_ollama, hub, text):
    tool = home_tool(Home(HUB.get, httpx.MockTransport(hub)))
    assistant = Assistant(LLM(fake_ollama.config), Executor([tool]), Memory(":memory:"), 6)
    return asyncio.run(assistant.ask(text, "voice", None, spoken=True))


def test_conversation(fake_ollama):
    hub = Hub()
    assert talk(fake_ollama, hub, "Увімкни світло у вітальні") == "Увімкнув: Люстра, Торшер."
    assert not fake_ollama.requests
    fake_ollama.say("Такої програми не бачу.")
    assert talk(fake_ollama, hub, "Увімкни музику") == "Такої програми не бачу."
    assert len(hub.commands) == 1


def test_programs_still_open_without_asking_the_house(fake_ollama):
    opened = []

    class Name(ToolArgs):
        name: str

    async def run(args):
        opened.append(args.name)
        return "Відкриваю."

    tools = [
        home_tool(Home(HUB.get, httpx.MockTransport(Hub()))),
        Tool("open_app", "Програми", Name, run),
    ]
    assistant = Assistant(LLM(fake_ollama.config), Executor(tools), Memory(":memory:"), 6)
    assert asyncio.run(assistant.ask("Запусти доту", "voice", None)) == "Відкриваю."
    assert opened == ["доту"]


def test_delayed_command_is_not_done_at_once(fake_ollama):
    hub = Hub()
    fake_ollama.call("home", action="off", device="люстра")
    assert talk(fake_ollama, hub, "Вимкни люстру через годину") == LATER
    assert not hub.commands


@pytest.mark.parametrize("kept", [{}, HUB])
def test_model_hears_about_home_only_when_it_is_connected(monkeypatch, tmp_path, kept):
    path = tmp_path / "config.toml"
    path.write_text('[llm]\nmodel = "test"\n', encoding="utf-8")
    monkeypatch.setattr(vault, "read", kept.get)
    config = load_config(path)
    config.scenarios = [ScenarioConfig(name="Ніч", steps=[{"do": "home_off", "value": "світло"}])]
    executor = Executor(build_tools(config))
    assert executor.has("home") == bool(kept)
    if not kept:
        result = asyncio.run(executor.execute("run_scenario", {"name": "Ніч"}, None))
        assert "не підключено" in result.text

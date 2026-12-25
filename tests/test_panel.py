import shutil
import tkinter
from pathlib import Path

import pytest

from jarvis.config import load_config
from jarvis.tools import build_tools

PROJECT_CONFIG = Path(__file__).parent.parent / "config.toml"


@pytest.fixture
def saved(monkeypatch):
    """Сховище паролів у пам'яті: справжнє сховище цього ПК тести не чіпають."""
    from jarvis import vault

    kept = {}
    monkeypatch.setattr(vault, "read", kept.get)
    monkeypatch.setattr(vault, "write", kept.__setitem__)
    monkeypatch.setattr(vault, "delete", lambda name: kept.pop(name, None))
    return kept


@pytest.fixture
def panel(tmp_path, fake_ollama, saved):
    from jarvis.panel import Panel

    path = Path(shutil.copy(PROJECT_CONFIG, tmp_path / "config.toml"))
    config = load_config(path)
    config.llm.host = fake_ollama.config.host
    try:
        window = Panel(path, config)
    except tkinter.TclError as error:
        pytest.skip(f"немає екрана: {error}")
    window.withdraw()
    for title in window._buttons:
        window.show(title)
    yield window
    window.destroy()


def test_saving_untouched_window_keeps_the_file(panel):
    source = panel._path.read_bytes()
    assert panel.save()
    assert panel._path.read_bytes() == source


def test_edits_reach_the_config(panel):
    panel._voice.set("Олекса")
    panel._stt_model.set("Whisper large-v2 (відеокарта)")
    panel._device.set("Процесор")
    panel._match_precision("Процесор")
    panel._think.select()
    panel._local.insert("1.0", "http://localhost:3000/\n")
    panel._pronounce.add("Steam", "стім")
    panel._apps.add("Telegram", r'"C:\Apps\Telegram.exe"')
    panel._apps._remove(panel._apps._rows[0])
    assert panel.save()

    config = load_config(panel._path)
    assert config.tts.voice == "uk_UA-oleksa-high"
    assert (config.stt.model, config.stt.device, config.stt.compute_type) == (
        "large-v2",
        "cpu",
        "int8",
    )
    assert config.llm.think is True
    assert config.web.allow_local == ["localhost:3000"]
    assert config.tts.pronounce["Steam"] == "стім"
    assert config.apps["telegram"].path == r"C:\Apps\Telegram.exe"
    assert "vscode" not in config.apps


def test_advanced_edits_reach_the_config(panel):
    panel._name.insert(0, "Коля")
    panel._formal.set("На «ти»")
    panel._length.set("Докладні")
    panel._instructions.insert("1.0", "Жартуй.")
    panel._mode.set("Натиснути двічі")
    panel._speak.deselect()
    panel._wake.select()
    panel._sensitivity.set("Висока")
    panel._tools["check_url"].set("Вимкнено")
    panel._tools["open_app"].set("Питати")
    panel._host.delete(0, "end")
    panel._host.insert(0, "192.168.0.5:11434/")
    panel._apps.add("Гра", r"C:\Гра.exe", r'--dir "C:\Мої ігри" -w')
    assert panel.save()

    config = load_config(panel._path)
    character = config.assistant
    assert (character.name, character.formal, character.length) == ("Коля", False, "detailed")
    assert character.instructions == "Жартуй."
    assert (config.voice.mode, config.voice.speak) == ("toggle", False)
    assert (config.voice.wake, config.voice.wake_sensitivity) == (True, "high")
    assert (config.tools.off, config.tools.ask) == (["check_url"], ["open_app"])
    assert config.llm.host == "http://192.168.0.5:11434"
    assert config.apps["app"].args == ["--dir", r"C:\Мої ігри", "-w"]


def test_defaults_fill_the_window_but_wait_for_save(panel):
    panel._speed._slider.set(1.5)
    panel._apps.add("Telegram", r"C:\Telegram.exe")
    assert panel.save()
    panel._reset()
    assert load_config(panel._path).tts.speed == 1.5
    assert panel.save()
    config = load_config(panel._path)
    assert config.tts.speed == 1.0
    assert "telegram" in config.apps


def test_journal_and_deleting_history(panel, monkeypatch):
    from jarvis import panel as module
    from jarvis.memory import Memory

    memory = Memory(panel._config.memory.path)
    memory.log_tool("voice", "open_app", {}, "ok", "Програму запущено.")
    memory.close()
    panel._show_journal()
    text = panel._journal.get("1.0", "end")
    assert "Відкривати програми, виконано: Програму запущено." in text

    monkeypatch.setattr(module.messagebox, "askyesno", lambda *args, **options: True)
    panel._delete_history()
    assert "Поки порожньо" in panel._journal.get("1.0", "end")


def test_incomplete_row_is_reported_and_not_saved(panel):
    source = panel._path.read_bytes()
    panel._apps.add("Без шляху", "")
    assert not panel.save()
    assert "Без шляху" in panel._status.cget("text")
    assert panel._path.read_bytes() == source


def test_value_unknown_to_the_window_survives(panel):
    from jarvis.panel import Choice

    choice = Choice(panel, {"Перша": "a"}, "власна")
    assert choice.value() == "власна"


def test_pages_never_opened_are_left_alone(tmp_path, panel):
    from jarvis.panel import Panel

    window = Panel(panel._path, load_config(panel._path))
    try:
        assert set(window.collect()) == {"assistant"}
        window._name.insert(0, "Коля")
        assert window.save()
        window.show("Голос")
        window._speed._slider.set(1.5)
        assert window.save()
        config = load_config(panel._path)
        assert (config.assistant.name, config.tts.speed) == ("Коля", 1.5)
        assert config.apps
    finally:
        window.destroy()


def test_restored_copy_is_saved_without_opening_pages(tmp_path, panel, monkeypatch):
    from jarvis import panel as module

    copy = tmp_path / "copy.toml"
    text = panel._path.read_text("utf-8").replace("speed = 1.0", "speed = 1.4")
    copy.write_text(text.replace("[apps.notepad]", "[apps.other]"), "utf-8")
    monkeypatch.setattr(module.filedialog, "askopenfilename", lambda **options: str(copy))
    panel._import()
    assert load_config(panel._path).tts.speed == 1.0
    assert panel.save()
    config = load_config(panel._path)
    assert config.tts.speed == 1.4
    assert "other" in config.apps
    assert "notepad" not in config.apps
    assert "# Налаштування Jarvis." in panel._path.read_text("utf-8")


def test_risky_abilities_keep_their_confirmation(panel):
    computer = panel._tools["computer"]
    assert computer.get() == "Дозволено"
    computer.set("Питати")
    assert panel.save()
    tools = {tool.name: tool for tool in build_tools(load_config(panel._path))}
    assert tools["computer"].dangerous is True
    computer.set("Дозволено")
    assert panel.save()
    tools = {tool.name: tool for tool in build_tools(load_config(panel._path))}
    assert callable(tools["computer"].dangerous)


def test_every_page_has_a_readable_color(panel):
    from jarvis.panel import ACCENTS, PERMISSION_COLORS

    def luminance(color):
        parts = [int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        linear = [p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    assert set(ACCENTS) == set(panel._buttons)
    for color in (*(accent[0] for accent in ACCENTS.values()), *PERMISSION_COLORS.values()):
        # Стільки контрасту з білим текстом вимагає WCAG AA.
        assert 1.05 / (luminance(color) + 0.05) >= 4.5, color


def test_permission_changes_its_color(panel):
    from jarvis.panel import PERMISSION_COLORS

    switch = panel._tools["computer"]
    switch.set("Вимкнено")
    assert switch.cget("selected_color") == PERMISSION_COLORS["Вимкнено"]


def test_scenarios_are_edited_and_saved(panel):
    panel._add_template("Робочий режим")
    card = panel._cards[0]
    card._phrases.insert(0, "Час працювати, До роботи")
    card.steps.add("lock")
    card.steps._raise(card.steps._rows[1])
    assert panel.save()
    (item,) = load_config(panel._path).scenarios
    assert (item.name, item.phrases) == ("Робочий режим", ["Час працювати", "До роботи"])
    assert [(step.do, step.value) for step in item.steps] == [
        ("open_app", "Chrome"),
        ("open_app", "VS Code"),
        ("volume", "30"),
        ("lock", ""),
    ]
    source = panel._path.read_bytes()
    assert panel.save()
    assert panel._path.read_bytes() == source
    panel._reset()
    panel.show("Сценарії")
    assert panel.save()
    assert len(load_config(panel._path).scenarios) == 1
    panel._remove_card(panel._cards[0])
    assert panel.save()
    assert load_config(panel._path).scenarios == []


def test_unfinished_scenario_is_not_saved(panel):
    source = panel._path.read_bytes()
    panel._add_template("Порожній")
    assert not panel.save()
    assert "назву" in panel._status.cget("text")
    panel._cards[0]._name.insert(0, "Гра")
    assert not panel.save()
    assert "заповніть поле" in panel._status.cget("text")
    assert panel._path.read_bytes() == source


def test_scenario_is_tried_without_saving(panel):
    panel._add_template("Порожній")
    card = panel._cards[0]
    card._name.insert(0, "Вітання")
    card.steps._remove(card.steps._rows[0])
    card.steps.add("say", "Гарного дня!")
    panel._try_scenario(card)
    while card.test.cget("state") == "disabled":
        panel.update()
    assert panel._status.cget("text") == "Гарного дня!"
    assert load_config(panel._path).scenarios == []


def test_facts_about_the_user_are_edited_without_losing_new_ones(panel):
    from jarvis.store import Store

    store = Store(panel._config.memory.path)
    for text in ("Живе в Києві", "Любить каву"):
        store.add_fact(text)
    panel._show_facts()
    panel._facts.delete("1.0", "end")
    panel._facts.insert("1.0", "Любить каву\nМає кота\n\n")
    panel._about_user.deselect()
    # Jarvis запам'ятав це, поки вікно було відкрите.
    store.add_fact("Працює вчителем")
    assert panel.save()
    expected = ["Любить каву", "Працює вчителем", "Має кота"]
    assert [fact.text for fact in store.facts()] == expected
    assert panel._facts.get("1.0", "end").split("\n")[:3] == expected
    assert load_config(panel._path).memory.about_user is False

    panel._facts.insert("1.0", "Пароль qwerty\n")
    assert not panel.save()
    assert [fact.text for fact in store.facts()] == expected
    store.close()


def wait(panel, button):
    while button.cget("state") == "disabled":
        panel.update()


def test_calendar_is_checked_before_it_is_kept(panel, saved, monkeypatch):
    from jarvis import panel as module
    from jarvis import vault

    async def name(self, address):
        return "Робота"

    monkeypatch.setattr(module.Calendars, "name", name)
    panel._calendar_address.insert(0, "https://calendar.google.com/calendar/r/settings")
    panel._connect_calendar()
    wait(panel, panel._calendar_button)
    assert "iCal" in panel._status.cget("text")
    assert not saved

    address = "https://calendar.google.com/calendar/ical/a/private-1/basic.ics"
    for _ in range(2):
        panel._calendar_address.delete(0, "end")
        panel._calendar_address.insert(0, address)
        panel._connect_calendar()
        wait(panel, panel._calendar_button)
    assert saved == {vault.CALENDARS: [{"name": "Робота", "address": address}]}
    assert panel._calendar_address.get() == ""
    source = panel._path.read_bytes()
    assert panel.save()
    assert panel._path.read_bytes() == source
    panel._drop(saved[vault.CALENDARS][0])
    assert not saved


def test_home_is_optional_and_checked_before_it_is_kept(panel, saved, monkeypatch):
    from jarvis import vault
    from jarvis.executor import ToolError
    from jarvis.panel import _known_tools
    from jarvis.tools import home

    async def check(address, token):
        if token != "good":
            raise ToolError("Home Assistant не прийняв токен.")
        return {"address": address, "token": token}, 3

    lamp = {"name": "Лампа", "address": "192.168.1.50", "model": "shelly2", "part": "light:0"}

    async def check_device(name, address):
        return [lamp]

    monkeypatch.setattr(home, "check", check)
    monkeypatch.setattr(home, "check_device", check_device)
    assert "home" not in [tool.name for tool in _known_tools(panel._config)]
    panel._hub_address.insert(0, "http://ha.local:8123")
    for token in ("bad", "good"):
        panel._hub_token.delete(0, "end")
        panel._hub_token.insert(0, token)
        panel._connect_hub()
        wait(panel, panel._hub_button)
        assert (vault.HOME in saved) == (token == "good")
    assert "запустити" in panel._status.cget("text")
    assert "home" in [tool.name for tool in _known_tools(panel._config)]
    for _ in range(2):
        panel._connect_device()
        wait(panel, panel._device_button)
    assert saved[vault.DEVICES] == [lamp]
    assert "одразу" in panel._status.cget("text")
    source = panel._path.read_bytes()
    assert panel.save()
    assert panel._path.read_bytes() == source
    panel._drop_home(lamp)
    panel._drop_home(None)
    assert not saved


def test_mail_with_a_wrong_password_is_not_kept(panel, saved, monkeypatch):
    from jarvis import vault
    from jarvis.executor import ToolError
    from jarvis.tools import mail

    def check(who):
        if who.password != "good":
            raise ToolError("Пошта не прийняла пароль.")

    monkeypatch.setattr(mail, "check", check)
    panel._mail_address.insert(0, "me@firm.example")
    for password in ("bad", "good"):
        panel._mail_password.delete(0, "end")
        panel._mail_password.insert(0, password)
        panel._connect_mail()
        wait(panel, panel._mail_button)
        assert (vault.MAIL in saved) == (password == "good")
    assert saved[vault.MAIL]["server"] == "imap.firm.example"
    panel._drop(None)
    assert not saved


def test_update_is_found_downloaded_and_started(panel, tmp_path, monkeypatch):
    from jarvis import update

    release = update.Release("9.0.0", "https://github.com/", "0", 1)
    started, left = [], []
    monkeypatch.setattr(update, "latest", lambda: None)
    panel._updater.invoke()
    wait(panel, panel._updater)
    assert "найновіша" in panel._status.cget("text")

    monkeypatch.setattr(update, "latest", lambda: release)
    monkeypatch.setattr(update, "installed", lambda: False)
    panel._updater.invoke()
    wait(panel, panel._updater)
    assert "git" in panel._status.cget("text")
    assert panel._updater.cget("text") == "Перевірити оновлення"

    monkeypatch.setattr(update, "installed", lambda: True)
    monkeypatch.setattr(update, "download", lambda release, report: tmp_path / "setup.exe")
    monkeypatch.setattr(update, "start", lambda *arguments: started.append(arguments))
    monkeypatch.setattr(panel, "_leave", lambda: left.append(True))
    panel._updater.invoke()
    wait(panel, panel._updater)
    assert panel._updater.cget("text") == "Оновити до 9.0.0"
    assert not started

    # Поки є незбережені зміни й користувач не вирішив, що з ними робити, нічого не закривається.
    monkeypatch.setattr(panel, "_keep_changes", lambda: False)
    panel._updater.invoke()
    wait(panel, panel._updater)
    assert not started

    monkeypatch.setattr(panel, "_keep_changes", lambda: True)
    panel._updater.invoke()
    while not left:
        panel.update()
    assert started == [(tmp_path / "setup.exe", panel._path)]


def test_failed_update_can_be_tried_again(panel, monkeypatch):
    from jarvis import update

    def broken(*_):
        raise update.UpdateError("Завантаження обірвалося.")

    monkeypatch.setattr(update, "download", broken)
    panel._download_update(update.Release("9.0.0", "", "", 1))
    wait(panel, panel._updater)
    assert "обірвалося" in panel._status.cget("text")
    assert panel._updater.cget("text") == "Оновити до 9.0.0"

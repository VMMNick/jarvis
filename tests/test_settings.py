import copy
import shutil
import tomllib
from pathlib import Path

import pytest

from jarvis.config import load_config
from jarvis.launcher import _is_voice
from jarvis.settings import app_key, hotkey_from_keys, hotkey_title, local_addresses, save

PROJECT_CONFIG = Path(__file__).parent.parent / "config.toml"


@pytest.fixture
def path(tmp_path):
    return Path(shutil.copy(PROJECT_CONFIG, tmp_path / "config.toml"))


def read(path):
    return tomllib.loads(path.read_text("utf-8"))


def test_unchanged_values_keep_the_file_byte_for_byte(path):
    source, values = path.read_bytes(), read(path)
    save(path, values, values)
    assert path.read_bytes() == source


@pytest.mark.parametrize("newline", [b"\n", b"\r\n"])
def test_save_changes_only_the_edited_line(path, newline):
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", newline))
    source = path.read_bytes().split(newline)
    before = read(path)
    after = copy.deepcopy(before)
    after["tts"]["speed"] = 1.3
    save(path, before, after)
    result = path.read_bytes().split(newline)
    assert [line for line in result if line not in source] == [b"speed = 1.3"]
    assert len(result) == len(source)


def test_save_adds_and_removes_apps_and_keeps_arguments(path):
    text = path.read_text("utf-8").replace("[apps.cursor]", '[apps.cursor]\nargs = ["--new"]')
    path.write_text(text, "utf-8")
    before = {
        key: {"title": app["title"], "path": app["path"]} for key, app in read(path)["apps"].items()
    }
    after = copy.deepcopy(before)
    del after["notepad"]
    after["cursor"]["title"] = "Курсор"
    after["telegram"] = {"title": "Telegram", "path": r"C:\Apps\Telegram.exe"}
    save(path, {"apps": before}, {"apps": after})
    apps = load_config(path).apps
    assert "notepad" not in apps
    assert (apps["cursor"].title, apps["cursor"].args) == ("Курсор", ["--new"])
    assert apps["telegram"].path == r"C:\Apps\Telegram.exe"


def test_save_creates_missing_sections(path):
    path.write_text('[llm]\nmodel = "a"\n', "utf-8")
    app = {"title": "X", "path": "C:\\x.exe"}
    save(path, {}, {"tts": {"pronounce": {"VS Code": "ві ес"}}, "apps": {"x": app}})
    config = load_config(path)
    assert config.tts.pronounce == {"VS Code": "ві ес"}
    assert config.apps["x"].title == "X"


def test_save_writes_multiline_and_quoted_text(path):
    prompt = 'Перший "рядок"\nдругий \\ рядок'
    save(path, {}, {"stt": {"prompt": prompt}})
    assert load_config(path).stt.prompt == prompt


def test_save_rejects_values_jarvis_could_not_read(path):
    source = path.read_bytes()
    with pytest.raises(ValueError):
        save(path, {}, {"tts": {"speed": 100.0}})
    assert path.read_bytes() == source


def test_app_key():
    assert app_key(r"C:\Program Files\Telegram Desktop\Telegram.exe", []) == "telegram"
    assert app_key("C:/a/7-Zip FM.exe", ["7_zip_fm"]) == "7_zip_fm_2"
    assert app_key(r"C:\Гра.exe", []) == "app"


def test_local_addresses():
    text = " http://LocalHost:3000/path \n\n192.168.0.1"
    assert local_addresses(text) == ["localhost:3000", "192.168.0.1"]


@pytest.mark.parametrize(
    ("pressed", "expected"),
    [
        ({"Control_L", "Shift_R", "space"}, "<ctrl>+<shift>+<space>"),
        ({"F9"}, "<f9>"),
        ({"space"}, None),
        ({"Shift_L", "space"}, None),
        ({"Alt_L", "F4"}, None),
        ({"Control_L", "Cyrillic_ef"}, None),
        ({"Control_L"}, None),
    ],
)
def test_hotkey_from_keys(pressed, expected):
    assert hotkey_from_keys(pressed) == expected


def test_hotkey_title():
    assert hotkey_title("<ctrl>+<shift>+<space>") == "Ctrl + Shift + Пробіл"


def test_only_voice_mode_is_restarted():
    assert _is_voice(["python.exe", "-m", "jarvis", "--voice"])
    assert not _is_voice(["python.exe", "-m", "jarvis", "--settings"])
    assert not _is_voice(["code.exe", "jarvis", "--voice"])

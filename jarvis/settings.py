"""Зміна config.toml з вікна налаштувань: коментарі й решта файла лишаються як були."""

import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import tomlkit

from jarvis.config import Config, LLMConfig, STTConfig, TTSConfig, WebConfig

# Ці таблиці вікно показує цілком, тому відсутній у ньому запис треба видалити з файла.
_LISTS = {("apps",), ("tts", "pronounce")}


def save(path: Path, before: Mapping, after: Mapping) -> None:
    """Записує в config.toml лише те, що відрізняється в after від before."""
    source = path.read_bytes().decode("utf-8")
    newline = "\r\n" if "\r\n" in source else "\n"
    document = tomlkit.parse(source.replace("\r\n", "\n"))
    _apply(document, before, after, ())
    text = tomlkit.dumps(document)
    # Файл, який Jarvis потім не прочитає, записувати не можна.
    Config.model_validate(tomlkit.parse(text).unwrap())
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_bytes(text.replace("\n", newline).encode("utf-8"))
    os.replace(temporary, path)


def _apply(table, before: Mapping, after: Mapping, place: tuple[str, ...]) -> None:
    if place in _LISTS:
        for key in before:
            if key not in after and key in table:
                del table[key]
    for key, value in after.items():
        old = before.get(key)
        if value == old:
            continue
        if key == "scenarios":
            # Порожній список наприкінці файла потрапив би в сусідню таблицю.
            if value:
                table[key] = _tables(value)
            elif key in table:
                del table[key]
            continue
        if isinstance(value, Mapping):
            if key not in table:
                table[key] = tomlkit.table(is_super_table=(*place, key) == ("apps",))
            _apply(table[key], old or {}, value, (*place, key))
        else:
            table[key] = _item(value)


def _tables(items: Iterable[Mapping]) -> Any:
    """[[scenarios]], де кожна дія займає один рядок."""
    tables = tomlkit.aot()
    for item in items:
        table = tomlkit.table()
        for key, value in item.items():
            if key == "steps":
                steps = tomlkit.array().multiline(True)
                for step in value:
                    line = tomlkit.inline_table()
                    line.update({name: _item(text) for name, text in step.items()})
                    steps.append(line)
                value = steps
            table[key] = value
        tables.append(table)
    return tables


def _item(value: Any) -> Any:
    if isinstance(value, str):
        if "\n" in value:
            return tomlkit.string(value, multiline=True)
        if "\\" in value and "'" not in value:
            return tomlkit.string(value, literal=True)
    return value


def app_key(path: str, taken: Iterable[str]) -> str:
    """Коротка латинська назва для [apps.назва] з імені .exe. Її бачить мовна модель."""
    stem = re.split(r"[\\/]", path)[-1].rsplit(".", 1)[0]
    base = re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_") or "app"
    taken, key, number = set(taken), base, 2
    while key in taken:
        key, number = f"{base}_{number}", number + 1
    return key


def split_arguments(text: str) -> list[str]:
    """Розбиває рядок за пробілами, крім тих, що в лапках. Зворотна коса риска звичайна."""
    parts = re.findall(r'(?:[^\s"]|"[^"]*")+', text)
    return [part.replace('"', "") for part in parts]


def join_arguments(arguments: Iterable[str]) -> str:
    return " ".join(
        f'"{item}"' if not item or re.search(r"\s", item) else item for item in arguments
    )


def with_defaults(config: Config) -> Config:
    """Типові значення, крім того, що залежить від ПК: моделі, програми, вимова, адреси, сценарії."""
    return Config(
        llm=LLMConfig(model=config.llm.model, host=config.llm.host),
        stt=STTConfig(
            **config.stt.model_dump(include={"model", "device", "compute_type", "prompt"})
        ),
        tts=TTSConfig(voice=config.tts.voice, pronounce=config.tts.pronounce),
        web=WebConfig(allow_local=config.web.allow_local),
        apps=config.apps,
        scenarios=config.scenarios,
        programs=config.programs,
        files=config.files,
        weather=config.weather,
    )


def local_addresses(text: str) -> list[str]:
    """Адреси по одній у рядку; http:// і шлях відкидаються."""
    lines = (re.sub(r"^\w+://", "", line.strip()).split("/")[0] for line in text.splitlines())
    return [line.lower() for line in lines if line]


_MODIFIERS = {"Control": "<ctrl>", "Shift": "<shift>", "Alt": "<alt>"}
_KEYS = {"space": "<space>", "Insert": "<insert>"} | {f"F{n}": f"<f{n}>" for n in range(1, 13)}
_SHOWN = {"<space>": "Пробіл"}


def hotkey_from_keys(pressed: Iterable[str]) -> str | None:
    """Комбінація у форматі pynput із назв клавіш Tk або None, якщо вона не підходить.

    Літери й цифри не підтримуються: їхній код залежить від розкладки, і після
    перемикання на українську така комбінація перестала б працювати.
    """
    names = {re.sub(r"_[LR]$", "", key) for key in pressed}
    main = [_KEYS[name] for name in names if name in _KEYS]
    modifiers = [code for name, code in _MODIFIERS.items() if name in names]
    if len(main) != 1 or len(names) != len(main) + len(modifiers):
        return None
    if main == ["<space>"] and modifiers in ([], ["<shift>"], ["<alt>"]):
        return None  # звичайне введення тексту або меню вікна Windows
    if main == ["<f4>"] and "<alt>" in modifiers:
        return None  # закриває вікна
    return "+".join([*modifiers, *main])


def hotkey_title(combination: str) -> str:
    parts = combination.split("+")
    return " + ".join(_SHOWN.get(part, part.strip("<>").capitalize()) for part in parts)

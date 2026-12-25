"""Запуск: python -m jarvis [--voice | --tray | --settings] [--model НАЗВА] [--config ШЛЯХ]"""

import argparse
import asyncio
import logging
import os
import sys
import tomllib
import traceback
from pathlib import Path

from pydantic import ValidationError

from jarvis.channels.console import run_console
from jarvis.channels.view import View
from jarvis.channels.voice import run_voice
from jarvis.config import Config, load_config
from jarvis.core import Assistant
from jarvis.executor import Executor
from jarvis.llm import LLM, LLMError
from jarvis.memory import Memory
from jarvis.store import Store
from jarvis.tools import build_tools


async def _main(config: Config, voice: bool, view: View | None = None) -> None:
    llm = LLM(config.llm)
    await llm.check()
    memory, store = Memory(config.memory.path), Store(config.memory.path)
    try:
        if config.memory.keep_days:
            memory.delete(config.memory.keep_days)
        assistant = Assistant(
            llm,
            Executor(build_tools(config, store)),
            memory,
            config.memory.history_exchanges,
            config.assistant,
            config.scenarios,
            store if config.memory.about_user else None,
        )
        if voice:
            await run_voice(assistant, config, store, view)
        else:
            await run_console(assistant, store, config.llm.light)
    finally:
        store.close()
        memory.close()


def main() -> int:
    options = _options()
    if options.settings:
        # Імпорт тут, щоб чат і голос працювали й без бібліотек вікна.
        from jarvis.panel import run_panel

        return run_panel(options.config)
    if options.tray:
        from jarvis.tray import run_tray

        return run_tray(
            options.config,
            options.model,
            options.replace,
            lambda config, view: _main(config, voice=True, view=view),
        )
    try:
        code = _run(options)
    except Exception:
        if not options.pause:
            raise
        traceback.print_exc()
        code = 1
    if code and options.pause:
        input("Натисніть Enter, щоб закрити вікно.")
    return code


def _options() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="jarvis", description="Локальний помічник Jarvis")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--voice", action="store_true", help="голосовий режим")
    parser.add_argument("--tray", action="store_true", help="голосовий режим у фоні, без консолі")
    parser.add_argument(
        "--replace", action="store_true", help="разом із --tray: закрити Jarvis, який уже працює"
    )
    parser.add_argument("--settings", action="store_true", help="вікно налаштувань")
    parser.add_argument("--model", help="інша модель Ollama замість указаної в config.toml")
    parser.add_argument(
        "--pause", action="store_true", help="після помилки не закривати вікно консолі одразу"
    )
    return parser.parse_args()


def _run(options: argparse.Namespace) -> int:
    logging.basicConfig(level=logging.WARNING)
    try:
        config = load_config(options.config)
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        print(f"Не вдалося прочитати {options.config}: {error}", file=sys.stderr)
        return 1
    if options.model:
        config.llm.model = options.model
    try:
        asyncio.run(_main(config, options.voice))
    except LLMError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        # Потік, що чекає на введення, перервати не можна, тому виходимо одразу.
        print(flush=True)
        os._exit(130)
    return 0


if __name__ == "__main__":
    sys.exit(main())

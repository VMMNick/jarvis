"""Запуск: python -m jarvis [--voice] [--model НАЗВА] [--config ШЛЯХ]"""

import argparse
import asyncio
import logging
import os
import sys
import tomllib
from pathlib import Path

from pydantic import ValidationError

from jarvis.channels.console import run_console
from jarvis.channels.voice import run_voice
from jarvis.config import Config, load_config
from jarvis.core import Assistant
from jarvis.executor import Executor
from jarvis.llm import LLM, LLMError
from jarvis.memory import Memory
from jarvis.tools import build_tools


async def _main(config: Config, voice: bool) -> None:
    llm = LLM(config.llm)
    await llm.check()
    memory = Memory(config.memory.path)
    try:
        assistant = Assistant(
            llm, Executor(build_tools(config)), memory, config.memory.history_exchanges
        )
        if voice:
            await run_voice(assistant, config)
        else:
            await run_console(assistant)
    finally:
        memory.close()


def main() -> int:
    parser = argparse.ArgumentParser(prog="jarvis", description="Локальний помічник Jarvis")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--voice", action="store_true", help="голосовий режим")
    parser.add_argument("--model", help="інша модель Ollama замість указаної в config.toml")
    options = parser.parse_args()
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

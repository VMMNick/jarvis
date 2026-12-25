"""Перевірка на справжніх моделях: чи все працює на цьому ПК і як швидко.

Запуск: python -m jarvis.check [--voice]. Програми при цьому не відкриваються.
"""

import argparse
import asyncio
import sys
import time
from pathlib import Path

from jarvis.config import Config, load_config
from jarvis.core import system_prompt
from jarvis.evaluate import Case, judge
from jarvis.executor import Executor
from jarvis.llm import LLM, LLMError
from jarvis.tools import build_tools

PHRASE = "Скільки вільної пам'яті?"


async def check_model(config: Config) -> float:
    """Тривалість відповіді моделі в секундах."""
    llm, executor = LLM(config.llm), Executor(build_tools(config))
    await llm.check()
    print(f"Завантажую {config.llm.model} у пам'ять...", flush=True)

    async def ask(text: str):
        messages = [
            {"role": "system", "content": system_prompt()},
            {"role": "user", "content": text},
        ]
        return await llm.chat(messages, executor.schemas())

    # Перший запит завантажує модель, тому час міряємо на другому.
    await ask("Привіт")
    started = time.perf_counter()
    reply = await ask(PHRASE)
    seconds = time.perf_counter() - started
    calls = [(call.function.name, dict(call.function.arguments)) for call in reply.tool_calls or []]
    problem = judge(Case(PHRASE, "system_info"), calls, executor)
    print(f"Мовна модель: відповідь за {seconds:.1f} с, {await placement(llm)}.")
    if problem:
        print(f"Увага: пробну команду модель зрозуміла неправильно ({problem}).")
    return seconds


async def placement(llm: LLM) -> str:
    share = await llm.gpu_share()
    if share is None:
        return "розміщення невідоме"
    if share == 0:
        return "працює на процесорі"
    if share > 0.99:
        return "повністю на відеокарті"
    return f"на відеокарті {share:.0%}, решта на процесорі"


def check_voice(config: Config) -> float:
    """Озвучує фразу й сам її розпізнає; повертає тривалість озвучення й розпізнавання."""
    import numpy as np

    from jarvis.speech.stt import SAMPLE_RATE, SpeechToText
    from jarvis.speech.tts import TextToSpeech

    tts = TextToSpeech(config.tts)
    started = time.perf_counter()
    parts = list(tts.synthesize(PHRASE))
    speaking = time.perf_counter() - started
    rate = parts[0][0]
    sound = np.concatenate([audio for _, audio in parts]).astype(np.float32) / 32768
    length = int(len(sound) * SAMPLE_RATE / rate)
    sound = np.interp(np.arange(length) * rate / SAMPLE_RATE, np.arange(len(sound)), sound)
    stt = SpeechToText(config.stt, config.tts.pronounce)
    started = time.perf_counter()
    text = stt.transcribe(sound.astype(np.float32))
    seconds = time.perf_counter() - started
    where = "на відеокарті" if stt.device == "cuda" else "на процесорі"
    print(f"Голос: «{PHRASE}» розпізнано як «{text}» за {seconds:.1f} с, {where}.")
    return speaking + seconds


def main() -> int:
    parser = argparse.ArgumentParser(prog="jarvis.check")
    parser.add_argument("--config", type=Path, default=Path("config.toml"))
    parser.add_argument("--voice", action="store_true", help="перевірити й голос")
    options = parser.parse_args()
    config = load_config(options.config)
    try:
        # Голос перший: так видно, чи поміщаються обидві моделі у відеопам'ять разом.
        voice = check_voice(config) if options.voice else 0
        model = asyncio.run(check_model(config))
    except LLMError as error:
        print(error, file=sys.stderr)
        return 1
    if options.voice:
        print(f"Проста команда голосом виконуватиметься приблизно за {voice + model:.0f} с.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

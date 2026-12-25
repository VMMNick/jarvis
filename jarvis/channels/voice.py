"""Голосовий режим: утримуйте клавіші, говоріть, відпустіть."""

import asyncio
import contextlib
import logging
import threading
from typing import Protocol

import numpy as np

from jarvis import windows
from jarvis.channels import console
from jarvis.core import Assistant
from jarvis.executor import Tool, ToolArgs
from jarvis.llm import LLMError
from jarvis.reminders import watch
from jarvis.speech.microphone import MicrophoneError
from jarvis.speech.stt import SAMPLE_RATE
from jarvis.store import Store

MIN_SECONDS = 0.3
MAX_SECONDS = 30

log = logging.getLogger(__name__)


async def confirm(tool: Tool, args: ToolArgs) -> bool:
    """Кнопкою, а не голосом: «так» розпізнавання може почути помилково."""
    if windows.AVAILABLE:
        return await asyncio.to_thread(windows.ask, tool.confirmation(args))
    return await console.confirm(tool, args)


class Recorder(Protocol):
    def start(self) -> None: ...
    def stop(self) -> np.ndarray: ...


class Transcriber(Protocol):
    def transcribe(self, audio: np.ndarray) -> str: ...


class Speaker(Protocol):
    def speak(self, text: str, stop: threading.Event) -> None: ...


class VoiceChannel:
    def __init__(
        self, assistant: Assistant, microphone: Recorder, stt: Transcriber, tts: Speaker
    ) -> None:
        self._assistant = assistant
        self._microphone = microphone
        self._stt = stt
        self._tts = tts
        self._keys: asyncio.Queue[bool] = asyncio.Queue()
        self._stop_speaking = threading.Event()
        self._speech: asyncio.Task | None = None
        # Нагадування не звучить, поки користувач говорить або чекає на відповідь.
        self._turn = asyncio.Lock()

    def key_down(self) -> None:
        # Натискання одразу перериває озвучення попередньої відповіді.
        self._stop_speaking.set()
        self._keys.put_nowait(True)

    def key_up(self) -> None:
        self._keys.put_nowait(False)

    async def run(self) -> None:
        while True:
            if await self._keys.get():
                async with self._turn:
                    await self.handle_press()

    async def announce(self, text: str) -> None:
        """Озвучує нагадування, щойно закінчиться поточна розмова."""
        async with self._turn:
            await self.wait_speech()
            print(f"Jarvis: {text}\n")
            self._start_speaking(text)

    async def handle_press(self) -> None:
        """Один оберт: запис, розпізнавання, відповідь, початок озвучення."""
        await self.wait_speech()
        audio = await self._record()
        if len(audio) < MIN_SECONDS * SAMPLE_RATE:
            return
        text = await asyncio.to_thread(self._stt.transcribe, audio)
        if not text:
            print("Не розчув, спробуйте ще раз.\n")
            return
        print(f"Ви: {text}")
        try:
            answer = await self._assistant.ask(text, "voice", confirm, spoken=True)
        except LLMError as error:
            answer = str(error)
        print(f"Jarvis: {answer}\n")
        self._start_speaking(answer)

    def _start_speaking(self, text: str) -> None:
        self._stop_speaking.clear()
        self._speech = asyncio.create_task(
            asyncio.to_thread(self._tts.speak, text, self._stop_speaking)
        )

    async def wait_speech(self) -> None:
        if self._speech is not None:
            try:
                await self._speech
            except Exception:
                log.exception("Не вдалося озвучити відповідь")
            self._speech = None

    async def _record(self) -> np.ndarray:
        try:
            self._microphone.start()
        except MicrophoneError as error:
            print(f"Мікрофон недоступний: {error}\n")
            return np.zeros(0, dtype=np.float32)
        print("Слухаю...")
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(MAX_SECONDS):
                while await self._keys.get():
                    pass
        return self._microphone.stop()


async def run_voice(assistant: Assistant, config, store: Store) -> None:
    from jarvis.speech.hotkey import listen
    from jarvis.speech.microphone import Microphone
    from jarvis.speech.stt import SpeechToText
    from jarvis.speech.tts import TextToSpeech

    print("Завантажую розпізнавання й голос...")
    stt = await asyncio.to_thread(SpeechToText, config.stt, config.tts.pronounce)
    tts = await asyncio.to_thread(TextToSpeech, config.tts)
    channel = VoiceChannel(assistant, Microphone(), stt, tts)
    loop = asyncio.get_running_loop()
    hotkey = config.voice.hotkey
    listener = listen(
        hotkey,
        lambda: loop.call_soon_threadsafe(channel.key_down),
        lambda: loop.call_soon_threadsafe(channel.key_up),
    )
    shown = hotkey.replace("<", "").replace(">", "").title()
    print(f"Jarvis слухає. Утримуйте {shown}, говоріть, відпустіть. Ctrl+C закриває програму.\n")
    reminders = asyncio.create_task(watch(store, channel.announce))
    try:
        await channel.run()
    finally:
        reminders.cancel()
        listener.stop()

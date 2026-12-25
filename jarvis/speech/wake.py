"""Активація голосом: «Hey Jarvis» без клавіш.

Звук обробляє процесор цього ПК: нічого не зберігається й нікуди не надсилається.
Модель фрази: https://github.com/livekit/livekit-wakeword, ліцензія Apache-2.0.
"""

import difflib
import hashlib
import logging
import queue
import re
import threading
from collections import deque
from collections.abc import Callable
from pathlib import Path

import numpy as np

from jarvis.speech.stt import SAMPLE_RATE

_URL = "https://github.com/livekit/livekit-wakeword/releases/download/v2.2.0/hey_jarvis.onnx"
_SHA256 = "8b554c50809888ac14f67fa21acc3bd85e58f5678ee4f2be5d0041f9a2e62843"

BLOCK = 1280  # 80 мс: крок моделі фрази
# Поріг упевненості. Хибні спрацювання потім відсіює addressed.
THRESHOLDS = {"low": 0.5, "normal": 0.3, "high": 0.15}
# Скільки звуку до спрацювання лишаємо, щоб у записі була вся фраза.
_BEFORE_SECONDS = 1.6
# «Hey Jarvis», а потім пауза: стільки чекаємо на саму команду.
_WAIT_SECONDS = 5.0
_SILENCE_SECONDS = 0.9
# Модель інколи спрацьовує раніше, ніж договорено «Jarvis»: короткий залишок ще не команда.
_TAIL_SECONDS = 0.4
_TAIL_SILENCE_SECONDS = 0.3
# А після паузи командою може бути й коротке «стоп».
_MIN_SPEECH_SECONDS = 0.16
_SPEECH = 0.5
_REOPEN_SECONDS = 5
_STALLED_SECONDS = 2

log = logging.getLogger(__name__)


def addressed(text: str) -> str | None:
    """Команда після звертання або None, якщо «Джарвіс» у фразі немає."""
    words = list(re.finditer(r"[\w'’]+", text))
    for number, word in enumerate(words):
        # Розпізнавання інколи ділить ім'я на два слова: «Гейтжар віз».
        for last in words[number : number + 2]:
            if _is_name(re.sub(r"\W", "", text[word.start() : last.end()]).lower()):
                return text[last.end() :].lstrip(" ,.!?:;—–-")
    return None


def _is_name(heard: str) -> bool:
    """Порівнює кінець слова, бо «гей» часто склеюється з іменем: «гейтжарвіс»."""
    return any(
        difflib.SequenceMatcher(None, heard[-length:], name).ratio() >= 0.7
        for name in ("джарвіс", "jarvis")
        for length in range(5, 9)
    )


class PhraseCatcher:
    """Чекає на «Hey Jarvis», а тоді записує фразу, доки людина не замовкне."""

    def __init__(
        self,
        score: Callable[[np.ndarray], float],
        speech: Callable[[np.ndarray], float],
        threshold: float,
        max_seconds: float,
        on_wake: Callable[[], None],
        on_phrase: Callable[[np.ndarray | None], None],
        reset: Callable[[], None] = lambda: None,
    ) -> None:
        """reset: модель фрази має забути почуте звертання, щоб не впізнати його вдруге."""
        self._reset = reset
        self._score, self._speech, self._threshold = score, speech, threshold
        self._max_seconds = max_seconds
        self._on_wake, self._on_phrase = on_wake, on_phrase
        self._recent: deque[np.ndarray] = deque(maxlen=round(_BEFORE_SECONDS * SAMPLE_RATE / BLOCK))
        self._phrase: list[np.ndarray] | None = None
        self._elapsed = self._spoken = self._silent = 0.0
        self._paused = self._heard = False

    def feed(self, block: np.ndarray) -> None:
        if self._phrase is not None:
            self._phrase.append(block)
            self._follow(block)
            return
        self._recent.append(block)
        if self._score(block) >= self._threshold:
            self._phrase = list(self._recent)
            self._recent.clear()
            self._elapsed = self._spoken = self._silent = 0.0
            self._paused = self._heard = False
            self._reset()
            self._on_wake()

    def cancel(self) -> None:
        """Мікрофон вимкнено: незавершеної фрази не буде."""
        self._recent.clear()
        if self._phrase is not None:
            self._phrase = None
            self._on_phrase(None)

    def _follow(self, block: np.ndarray) -> None:
        seconds = len(block) / SAMPLE_RATE
        self._elapsed += seconds
        if self._speech(block) >= _SPEECH:
            self._spoken += seconds
            self._silent = 0.0
            self._heard = self._heard or self._spoken > _MIN_SPEECH_SECONDS - 0.01
        else:
            self._silent += seconds
            enough = _SILENCE_SECONDS if self._paused else _TAIL_SILENCE_SECONDS
            if self._silent >= enough and not self._started():
                self._paused, self._spoken = True, 0.0
        started = self._started()
        if (
            started
            and self._silent >= _SILENCE_SECONDS
            or not self._spoken
            and self._elapsed >= _WAIT_SECONDS
            or self._elapsed >= self._max_seconds
        ):
            phrase, self._phrase = self._phrase, None
            # «Hey Jarvis, стоп» без паузи коротке, як і залишок звертання: вирішить розпізнавання.
            self._on_phrase(np.concatenate(phrase) if self._heard else None)

    def _started(self) -> bool:
        # Невелика поправка: тривалість складено з дробових кроків.
        return self._spoken > (_MIN_SPEECH_SECONDS if self._paused else _TAIL_SECONDS) - 0.01


class _Speech:
    """Імовірність мовлення від Silero VAD, що входить до faster-whisper."""

    _STEP, _CONTEXT = 512, 64

    def __init__(self) -> None:
        import faster_whisper

        path = Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"
        self._session = _session(path)
        self._state = {name: np.zeros((1, 1, 128), np.float32) for name in "hc"}
        self._rest = np.zeros(self._CONTEXT, np.float32)

    def __call__(self, audio: np.ndarray) -> float:
        audio = np.concatenate([self._rest, audio])
        best, start = 0.0, 0
        while start + self._CONTEXT + self._STEP <= len(audio):
            window = audio[start : start + self._CONTEXT + self._STEP]
            speech, h, c = self._session.run(None, {"input": window[None], **self._state})
            self._state = {"h": h, "c": c}
            best = max(best, float(speech.reshape(-1)[0]))
            start += self._STEP
        self._rest = audio[start:]
        return best


class _Phrase:
    """Упевненість, що щойно прозвучало «Hey Jarvis»."""

    _WARM_UP = 25

    def __init__(self, path: Path) -> None:
        self._session = _session(path)
        self._names = [output.name.removesuffix("_out") for output in self._session.get_outputs()]
        self._state = {
            item.name: np.zeros(item.shape, np.int64 if "int64" in item.type else np.float32)
            for item in self._session.get_inputs()
            if item.name != "chunk"
        }
        # Модель навчено починати після двох секунд тиші.
        for _ in range(self._WARM_UP):
            self(np.zeros(BLOCK, np.float32))
        self._ready = self._state

    def reset(self) -> None:
        self._state = self._ready

    def __call__(self, block: np.ndarray) -> float:
        score, *state = self._session.run(None, {"chunk": block[None], **self._state})
        self._state = dict(zip(self._names[1:], state, strict=True))
        return float(score.reshape(-1)[0])


def _session(path: Path):
    import onnxruntime

    options = onnxruntime.SessionOptions()
    # Працює постійно, тому не займає більше одного ядра.
    options.intra_op_num_threads = options.inter_op_num_threads = 1
    return onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])


def _download(folder: Path) -> Path:
    path = folder / "hey_jarvis.onnx"
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == _SHA256:
        return path
    import httpx

    print("Завантажую модель «Hey Jarvis» (7 МБ), це один раз...", flush=True)
    data = httpx.get(_URL, follow_redirects=True, timeout=60).raise_for_status().content
    if hashlib.sha256(data).hexdigest() != _SHA256:
        raise ValueError("Модель «Hey Jarvis» завантажилася пошкодженою.")
    folder.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


class WakeListener:
    """Слухає мікрофон у власному потоці. on_wake і on_phrase викликаються з нього."""

    def __init__(
        self,
        folder: Path,
        sensitivity: str,
        max_seconds: float,
        device: str,
        paused: Callable[[], bool],
        on_wake: Callable[[], None],
        on_phrase: Callable[[np.ndarray | None], None],
    ) -> None:
        self._device, self._paused = device, paused
        phrase = _Phrase(_download(folder))
        self._catcher = PhraseCatcher(
            phrase,
            _Speech(),
            THRESHOLDS[sensitivity],
            max_seconds,
            on_wake,
            on_phrase,
            phrase.reset,
        )
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="wake", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        import sounddevice

        failed = False
        while not self._stop.is_set():
            if self._paused():
                self._stop.wait(0.2)
                continue
            try:
                self._listen()
                failed = False
            except (sounddevice.PortAudioError, queue.Empty) as error:
                # Мікрофон від'єднали або ПК прокинувся зі сну: пробуємо знову.
                if not failed:
                    log.warning("«Hey Jarvis»: мікрофон недоступний (%r)", error)
                failed = True
                self._stop.wait(_REOPEN_SECONDS)
            except Exception:
                log.exception("«Hey Jarvis» більше не працює")
                return
            finally:
                self._catcher.cancel()

    def _listen(self) -> None:
        """Слухає, доки не пауза. На паузі мікрофон звільнено."""
        import sounddevice

        from jarvis.speech.devices import find

        blocks: queue.SimpleQueue[np.ndarray] = queue.SimpleQueue()
        with sounddevice.InputStream(
            device=find(self._device, "input"),
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=BLOCK,
            callback=lambda data, frames, time, status: blocks.put(data[:, 0].copy()),
        ):
            while not self._stop.is_set() and not self._paused():
                self._catcher.feed(blocks.get(timeout=_STALLED_SECONDS))

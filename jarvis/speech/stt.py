"""Розпізнавання мовлення: faster-whisper."""

import logging
import os
import sys
from pathlib import Path

import numpy as np

from jarvis.config import STTConfig

SAMPLE_RATE = 16_000

# Без тиші на краях Whisper інколи губить перший і останній звук короткої команди.
_PAUSE = np.zeros(SAMPLE_RATE // 2, dtype=np.float32)

log = logging.getLogger(__name__)


def _add_cuda_libraries() -> None:
    """Додає до PATH бібліотеки NVIDIA, встановлені через pip."""
    if sys.platform != "win32":
        return
    try:
        import nvidia
    except ImportError:
        return
    folders = [str(path) for root in nvidia.__path__ for path in Path(root).glob("*/bin")]
    os.environ["PATH"] = os.pathsep.join([*folders, os.environ["PATH"]])


class SpeechToText:
    def __init__(self, config: STTConfig) -> None:
        self._config = config
        self.device = config.device
        try:
            self._load(config.device, config.compute_type)
        except (RuntimeError, ValueError) as error:
            if config.device == "cpu":
                raise
            log.warning("Відеокарта недоступна для розпізнавання (%s), працюю на процесорі.", error)
            self._load("cpu", "int8")

    def _load(self, device: str, compute_type: str) -> None:
        self.device = device
        _add_cuda_libraries()
        from faster_whisper import WhisperModel
        from huggingface_hub.errors import LocalEntryNotFoundError

        options = {"device": device, "compute_type": compute_type}
        try:
            # Спершу без мережі: так Jarvis запускається офлайн.
            self._model = WhisperModel(self._config.model, local_files_only=True, **options)
        except LocalEntryNotFoundError:
            print(f"Завантажую модель розпізнавання {self._config.model}, це один раз...")
            self._model = WhisperModel(self._config.model, **options)
        # Бібліотеки CUDA підвантажуються під час першого розпізнавання. Робимо його одразу,
        # щоб помилка з'явилася тут, а перша команда не чекала.
        self._run(np.zeros(SAMPLE_RATE, dtype=np.float32), vad=False)

    def transcribe(self, audio: np.ndarray) -> str:
        """Перетворює моно float32 16 кГц на текст. Порожній рядок, якщо мовлення немає."""
        return self._run(np.concatenate([_PAUSE, audio, _PAUSE]), vad=True)

    def _run(self, audio: np.ndarray, vad: bool) -> str:
        segments, _ = self._model.transcribe(
            audio,
            language=self._config.language,
            vad_filter=vad,
            condition_on_previous_text=False,
            initial_prompt=self._config.prompt or None,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()

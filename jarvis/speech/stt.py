"""Розпізнавання мовлення: Parakeet або faster-whisper."""

import logging
import os
import sys
from collections.abc import Mapping
from pathlib import Path

import numpy as np

from jarvis.config import STTConfig
from jarvis.speech.names import restore_names

SAMPLE_RATE = 16_000
PARAKEET = "parakeet-uk"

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


class _Parakeet:
    """Українська модель для процесора: відеопам'ять лишається мовній моделі.

    https://huggingface.co/byte24/parakeet-tdt-0.6b-v3-uk-int8-sherpa, ліцензія CC-BY-4.0.
    """

    _REPOSITORY = "byte24/parakeet-tdt-0.6b-v3-uk-int8-sherpa"
    _REVISION = "8edc8db756eda3cdb15093b86241d6eb6e1bf690"
    _FILES = ("encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx", "tokens.txt")

    def __init__(self) -> None:
        import sherpa_onnx

        encoder, decoder, joiner, tokens = (str(path) for path in self._download())
        self._recognizer = sherpa_onnx.OfflineRecognizer.from_transducer(
            encoder=encoder,
            decoder=decoder,
            joiner=joiner,
            tokens=tokens,
            model_type="nemo_transducer",
            num_threads=max(1, (os.cpu_count() or 2) // 2),
        )

    def _download(self) -> list[Path]:
        from huggingface_hub import hf_hub_download
        from huggingface_hub.errors import LocalEntryNotFoundError

        def fetch(**options) -> list[Path]:
            return [
                Path(hf_hub_download(self._REPOSITORY, name, revision=self._REVISION, **options))
                for name in self._FILES
            ]

        try:
            return fetch(local_files_only=True)
        except LocalEntryNotFoundError:
            print("Завантажую модель розпізнавання (670 МБ), це один раз...", flush=True)
            return fetch()

    def transcribe(self, audio: np.ndarray) -> str:
        stream = self._recognizer.create_stream()
        stream.accept_waveform(SAMPLE_RATE, audio)
        self._recognizer.decode_stream(stream)
        return stream.result.text.strip()


class SpeechToText:
    def __init__(self, config: STTConfig, names: Mapping[str, str] | None = None) -> None:
        """``names``: іноземні назви та їхня вимова, щоб упізнати їх у розпізнаному тексті."""
        self._config = config
        self._names = names or {}
        self._parakeet = None
        if config.model == PARAKEET:
            self.device = "cpu"
            self._parakeet = _Parakeet()
            return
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
        audio = np.concatenate([_PAUSE, audio, _PAUSE])
        if self._parakeet:
            return restore_names(self._parakeet.transcribe(audio), self._names)
        return self._run(audio, vad=True)

    def _run(self, audio: np.ndarray, vad: bool) -> str:
        segments, _ = self._model.transcribe(
            audio,
            language=self._config.language,
            vad_filter=vad,
            beam_size=self._config.beam_size,
            condition_on_previous_text=False,
            initial_prompt=self._config.prompt or None,
        )
        return " ".join(segment.text.strip() for segment in segments).strip()

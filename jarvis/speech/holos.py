"""HolosTTS: природний український голос на процесорі, без відеокарти й PyTorch.

Модель: https://huggingface.co/patriotyk/HolosTTS, ліцензія MIT.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path

import numpy as np

from jarvis.speech.intonation import clear_start, shape, stretch_pauses
from jarvis.speech.ipa_uk import ipa
from jarvis.speech.stress import Stress

_REPOSITORY = "patriotyk/HolosTTS"
_REVISION = "5d40fbaa99e55ebd3359a161bc86728ffdbd5c5f"
_FOLDER = "onnx-int8"
_STAGES = ("encoder.onnx", "prosody.onnx", "decoder.onnx")

# Автор моделі взяв готові голоси без згоди їхніх власників і радить змішувати кілька,
# щоб жодного не можна було впізнати. Тому Jarvis має лише суміші.
VOICES = {
    "holos-ostap": (84, 34, 21, 1),
    "holos-danylo": (34, 29, 21, 35),
    "holos-solomiia": (12, 37, 30, 78),
    "holos-daryna": (12, 17, 43, 37),
}
# Наскільки розширити мелодику, щоб усі голоси говорили однаково жваво.
_LIVELINESS = {"holos-ostap": 1.25, "holos-solomiia": 1.15}
# Стиснута модель не пускає висоту голосу вище 227 Гц, і жіночі голоси звучать пласко.
# Ширший крок квантування підіймає межу до 408 Гц. Значення стосуються саме _REVISION.
_WIDER_PITCH = {
    "encoder.onnx": {},
    "prosody.onnx": {"conv1d_22_scale": np.array(1.6, np.float32)},
    "decoder.onnx": {
        "unsqueeze_scale": np.array(1.6, np.float32),
        "conv1d_scale": np.array(0.2, np.float32),
        # Зсув цього шару залежить від кроку: 882 * 0.892 / 1.6.
        "decoder.F0_conv.bias_quantized": np.array([492], np.int32),
        "decoder.F0_conv.bias_quantized_scale": np.array([0.00142167], np.float32),
    },
}

_SENTENCE = re.compile(r"[^.!?…]+[.!?…]*")
_PAUSE_SECONDS = 0.12
_LOUDNESS, _PEAK = 0.1, 0.95


class HolosVoice:
    def __init__(self, voice: str) -> None:
        if voice not in VOICES:
            raise ValueError(f"Невідомий голос {voice}. Доступні: {', '.join(VOICES)}.")
        folder = _download()
        manifest = json.loads((folder / "holos_onnx.json").read_text("utf-8"))
        self.sample_rate = int(manifest["sample_rate"])
        self._tokens = {symbol: number for number, symbol in enumerate(manifest["vocab"])}
        with np.load(folder / "voices.npz") as presets:
            known = dict(zip(presets["names"].astype(str), presets["values"], strict=True))
        parts = [known[f"Speaker_{number}"] for number in VOICES[voice]]
        self._liveliness = _LIVELINESS.get(voice, 1.0)
        self._voice = np.mean(parts, axis=0, dtype=np.float32)[None]
        self._constants = []
        self._encoder, self._prosody, self._decoder = (
            self._session(folder / stage) for stage in _STAGES
        )
        self._stress = Stress()

    def _session(self, path: Path):
        import onnxruntime

        options = onnxruntime.SessionOptions()
        # Етапи працюють по черзі: потоки попереднього не мають заважати наступному.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        for name, number in _WIDER_PITCH[path.name].items():
            constant = onnxruntime.OrtValue.ortvalue_from_numpy(number)
            # Сеанс лише посилається на значення, тож їх треба зберегти.
            self._constants.append(constant)
            options.add_initializer(name, constant)
        return onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])

    def synthesize(self, text: str, speed: float) -> Iterator[np.ndarray]:
        """Моно float32 для кожного речення, щойно воно готове."""
        for sentence in _SENTENCE.findall(text):
            if re.search(r"\w", sentence):
                yield self._sentence(sentence.strip(), speed)

    def _sentence(self, sentence: str, speed: float) -> np.ndarray:
        phonemes = "".join(filter(self._tokens.__contains__, ipa(self._stress(sentence))))
        numbers = [self._tokens[symbol] for symbol in phonemes]
        acoustic, prosodic, durations = self._encoder.run(
            ["acoustic_tokens", "prosodic_tokens", "durations"],
            {
                "tokens": np.array([[0, *numbers, 0]], dtype=np.int64),
                "voice": self._voice,
                "speed": np.array([speed], dtype=np.float32),
            },
        )
        durations = durations[0]
        # Перший і останній знаки службові, у фонемах їх немає.
        durations[1:-1] = clear_start(phonemes, stretch_pauses(phonemes, durations[1:-1]))
        frames = np.repeat(np.arange(len(durations)), durations).astype(np.int64)
        pitch, energy = self._prosody.run(
            ["f0", "energy"],
            {"prosodic_tokens": prosodic, "frame_to_token": frames, "voice": self._voice},
        )
        scale = pitch.shape[-1] // len(frames)
        spans = durations[:-1] * scale
        spans[1] += spans[0]
        contour = shape(pitch.reshape(-1), phonemes, spans[1:], sentence, self._liveliness)
        pitch = contour.reshape(pitch.shape)
        audio = self._decoder.run(
            ["audio"],
            {
                "acoustic_tokens": acoustic,
                "frame_to_token": frames,
                "f0": pitch,
                "energy": energy,
                "voice": self._voice,
            },
        )[0].reshape(-1)
        # Модель говорить тихіше за Piper, а речення різняться гучністю.
        level, peak = np.sqrt(np.mean(audio**2)), np.abs(audio).max()
        audio = audio * min(_LOUDNESS / max(level, 1e-6), _PEAK / max(peak, 1e-6))
        return np.append(audio, np.zeros(int(self.sample_rate * _PAUSE_SECONDS), audio.dtype))


def _download() -> Path:
    from huggingface_hub import snapshot_download
    from huggingface_hub.errors import LocalEntryNotFoundError

    files = [f"{_FOLDER}/{name}" for name in ("holos_onnx.json", "voices.npz", *_STAGES)]
    options = {"revision": _REVISION, "allow_patterns": files}
    try:
        # Спершу без мережі: так Jarvis запускається офлайн.
        folder = Path(snapshot_download(_REPOSITORY, local_files_only=True, **options)) / _FOLDER
        if all((folder / Path(name).name).is_file() for name in files):
            return folder
    except LocalEntryNotFoundError:
        pass
    print("Завантажую голос (310 МБ), це один раз...", flush=True)
    return Path(snapshot_download(_REPOSITORY, **options)) / _FOLDER

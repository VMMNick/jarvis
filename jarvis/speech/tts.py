"""Озвучення відповідей: Piper."""

import re
import threading
from collections.abc import Iterator, Mapping
from pathlib import Path

import numpy as np

from jarvis.config import TTSConfig

# Piper читає скорочення по літерах або пропускає їх, тому розгортаємо найуживаніші.
_REPLACEMENTS = [
    (re.compile(r"https?://(www\.)?"), ""),
    (re.compile(r"(\d)\s*ГБ\b"), r"\1 гігабайт"),
    (re.compile(r"(\d)\s*МБ\b"), r"\1 мегабайт"),
    (re.compile(r"(\d)\s*мс\b"), r"\1 мілісекунд"),
    (re.compile(r"\s*°\s*[CС]\b"), " градусів"),
    (re.compile(r"(\d)\s*%"), r"\1 відсотків"),
    (re.compile(r"(\d)[.,](\d)"), r"\1 кома \2"),
    (re.compile(r"(?<=\w)\.(?=\w)"), " крапка "),
    (re.compile(r"[*_`#]+"), ""),
]


# Українські голоси мовчки пропускають латинські літери або читають їх нерозбірливо.
_LATIN = {
    "sch": "щ", "sh": "ш", "ch": "ч", "th": "т", "ph": "ф", "ck": "к", "oo": "у", "ee": "і",
    "a": "а", "b": "б", "c": "к", "d": "д", "e": "е", "f": "ф", "g": "г", "h": "г", "i": "і",
    "j": "дж", "k": "к", "l": "л", "m": "м", "n": "н", "o": "о", "p": "п", "q": "к", "r": "р",
    "s": "с", "t": "т", "u": "у", "v": "в", "w": "в", "x": "кс", "y": "і", "z": "з",
}  # fmt: skip
_LATIN_PART = re.compile("|".join(_LATIN))


def speakable(text: str, pronounce: Mapping[str, str] | None = None) -> str:
    """Готує текст до озвучення: розгортає скорочення й записує латиницю кирилицею."""
    for pattern, replacement in _REPLACEMENTS:
        text = pattern.sub(replacement, text)
    if pronounce:
        # Довші назви першими, щоб «Google Chrome» не розпалося на дві.
        names = sorted(pronounce, key=len, reverse=True)
        lookup = {name.lower(): spoken for name, spoken in pronounce.items()}
        text = re.sub(
            rf"\b({'|'.join(map(re.escape, names))})\b",
            lambda match: lookup[match[0].lower()],
            text,
            flags=re.IGNORECASE,
        )
    return re.sub(
        "[A-Za-z]+", lambda word: _LATIN_PART.sub(lambda m: _LATIN[m[0]], word[0].lower()), text
    )


class TextToSpeech:
    def __init__(self, config: TTSConfig) -> None:
        from piper_tts import PiperVoice, SynthesisConfig

        model = config.folder / f"{config.voice}.onnx"
        if not (model.is_file() and Path(f"{model}.json").is_file()):
            from piper_tts.download_voices import download_voice

            print(f"Завантажую голос {config.voice}, це один раз...")
            config.folder.mkdir(parents=True, exist_ok=True)
            download_voice(config.voice, config.folder)
        self._voice = PiperVoice.load(model)
        self._pronounce = config.pronounce
        self._options = SynthesisConfig(
            speaker_id=config.speaker, length_scale=1 / config.speed, volume=config.volume
        )

    def synthesize(self, text: str) -> Iterator[tuple[int, np.ndarray]]:
        """Частота й моно int16 для кожного речення, щойно воно готове."""
        for chunk in self._voice.synthesize(speakable(text, self._pronounce), self._options):
            yield chunk.sample_rate, chunk.audio_int16_array

    def speak(self, text: str, stop: threading.Event) -> None:
        """Озвучує текст; stop перериває його посеред речення."""
        import sounddevice

        stream = None
        try:
            for rate, audio in self.synthesize(text):
                if stream is None:
                    stream = sounddevice.OutputStream(samplerate=rate, channels=1, dtype="int16")
                    stream.start()
                block = rate // 20
                for start in range(0, len(audio), block):
                    if stop.is_set():
                        stream.abort()
                        return
                    stream.write(audio[start : start + block].reshape(-1, 1))
            if stream is not None:
                stream.stop()
        finally:
            if stream is not None:
                stream.close()

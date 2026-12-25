"""Озвучення відповідей: HolosTTS або Piper."""

import re
import threading
from collections.abc import Iterator, Mapping
from pathlib import Path

import numpy as np

from jarvis.config import TTSConfig
from jarvis.speech.numerals import spell_numbers

# Голос має звучати як людина, а не читати код: прибираємо розмітку, лапки, адреси й шляхи.
_REPLACEMENTS = [
    (re.compile(r"```.*?(```|$)", re.DOTALL), " "),
    (re.compile(r"https?://(?:www\.)?([^\s/?#,;]+)[^\s,;]*"), r"\1"),
    # Від шляху до файлу лишається назва без розширення.
    (re.compile(r"\b[A-Za-z]:\\(?:[^\\\s\"»]+\\)*([^\\\s\"».:]+)(?:\.\w+)?"), r"\1"),
    (re.compile(r"\b([A-Z]):\\?(?!\w):?"), lambda match: _DRIVES.get(match[1], match[1])),
    # Кожен рядок списку звучить окремим реченням.
    (re.compile(r"(?<![\s.!?…:;,])[ \t]*\n+"), ". "),
    (re.compile(r"\bт\.\s?д\."), "так далі"),
    (re.compile(r"\bт\.\s?п\."), "таке інше"),
    (re.compile(r"\bнапр\.", re.IGNORECASE), "наприклад"),
    (re.compile(r"(?<=\w)_(?=\w)"), " "),
    (re.compile(r"[«»„“”\"*_`#<>{}\[\]|\\]+"), ""),
    (re.compile(r"\s[-–—]\s"), ", "),
]
_DRIVES = {"C": "це", "D": "де", "E": "е", "F": "еф"}
# «На дисках C і D», але не «57 °C».
_DRIVE = re.compile(r"(?<![\w°+-])(?<!° )[C-F](?![\w+#-])")
_DOT = re.compile(r"(?<=\w)\.(?=\w)")

# Поширені іноземні слова, які побуквене читання спотворює. Розділ [tts.pronounce] важить більше.
_COMMON = {
    "wi-fi": "вай-фай", "wifi": "вай-фай", "bluetooth": "блютуз", "google": "гугл",
    "chrome": "хром", "windows": "віндовс", "youtube": "ютуб", "gmail": "джимейл",
    "microsoft": "майкрософт", "office": "офіс", "word": "ворд", "excel": "ексель",
    "powerpoint": "павер поінт", "outlook": "аутлук", "edge": "едж", "firefox": "файрфокс",
    "opera": "опера", "steam": "стім", "discord": "діскорд", "telegram": "телеграм",
    "viber": "вайбер", "whatsapp": "вотсап", "zoom": "зум", "skype": "скайп",
    "spotify": "спотіфай", "netflix": "нетфлікс", "facebook": "фейсбук", "instagram": "інстаграм",
    "tiktok": "тікток", "twitch": "твіч", "github": "гітхаб", "python": "пайтон",
    "c++": "сі плюс плюс",
    "java": "джава", "javascript": "джаваскрипт", "docker": "докер", "linux": "лінукс",
    "android": "андроїд", "apple": "епл", "iphone": "айфон", "samsung": "самсунг",
    "intel": "інтел", "nvidia": "енвідіа", "geforce": "джифорс", "radeon": "радеон",
    "jarvis": "джарвіс", "photoshop": "фотошоп", "minecraft": "майнкрафт", "ollama": "олама",
    "visual": "віжуал", "studio": "студіо", "code": "код", "drive": "драйв", "store": "стор",
    "online": "онлайн", "email": "імейл", "e-mail": "імейл", "ok": "окей", "gps": "джі пі ес",
    "usb": "ю ес бі", "cpu": "сі пі ю", "gpu": "джі пі ю", "ram": "рам", "ip": "ай пі",
    "ai": "ей ай", "url": "ю ар ел", "com": "ком", "org": "орг", "net": "нет", "ua": "ю ей",
    "пк": "пе ка", "нбу": "ен бе у", "сша": "се ше а", "ші": "ше і",
}  # fmt: skip
_KNOWN = re.compile(
    rf"(?<![\w-])(?:{'|'.join(sorted(map(re.escape, _COMMON), key=len, reverse=True))})(?![\w-])",
    re.IGNORECASE,
)
# Скорочення без голосних читаємо за назвами літер: SSD, HDMI, ВПН.
_ABBREVIATION = re.compile(r"\b(?:[B-DF-HJ-NP-TV-XZ]{2,5}|[БВГҐДЖЗЙКЛМНПРСТФХЦЧШЩ]{2,5})\b")
_LETTERS = {
    "B": "бі", "C": "сі", "D": "ді", "F": "еф", "G": "джі", "H": "ейч", "J": "джей", "K": "кей",
    "L": "ел", "M": "ем", "N": "ен", "P": "пі", "Q": "кю", "R": "ар", "S": "ес", "T": "ті",
    "V": "ві", "W": "дабл-ю", "X": "ікс", "Z": "зет",
    "Б": "бе", "В": "ве", "Г": "ге", "Ґ": "ґе", "Д": "де", "Ж": "же", "З": "зе", "Й": "йот",
    "К": "ка", "Л": "ел", "М": "ем", "Н": "ен", "П": "пе", "Р": "ер", "С": "ес", "Т": "те",
    "Ф": "еф", "Х": "ха", "Ц": "це", "Ч": "че", "Ш": "ша", "Щ": "ща",
}  # fmt: skip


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
    if "диск" in text.lower():
        text = _DRIVE.sub(lambda match: _DRIVES[match[0]], text)
    text = _KNOWN.sub(lambda match: _COMMON[match[0].lower()], text)
    text = _DOT.sub(" крапка ", spell_numbers(text))
    text = _ABBREVIATION.sub(lambda match: " ".join(_LETTERS[char] for char in match[0]), text)
    return re.sub(
        "[A-Za-z]+", lambda word: _LATIN_PART.sub(lambda m: _LATIN[m[0]], word[0].lower()), text
    )


class _Piper:
    def __init__(self, config: TTSConfig) -> None:
        from piper_tts import PiperVoice, SynthesisConfig

        model = config.folder / f"{config.voice}.onnx"
        if not (model.is_file() and Path(f"{model}.json").is_file()):
            from piper_tts.download_voices import download_voice

            print(f"Завантажую голос {config.voice}, це один раз...")
            config.folder.mkdir(parents=True, exist_ok=True)
            download_voice(config.voice, config.folder)
        self._voice = PiperVoice.load(model)
        self._options = SynthesisConfig(
            speaker_id=config.speaker, length_scale=1 / config.speed, volume=config.volume
        )

    def synthesize(self, text: str) -> Iterator[tuple[int, np.ndarray]]:
        for chunk in self._voice.synthesize(text, self._options):
            yield chunk.sample_rate, chunk.audio_int16_array


class _Holos:
    def __init__(self, config: TTSConfig) -> None:
        from jarvis.speech.holos import HolosVoice

        self._voice = HolosVoice(config.voice)
        self._speed, self._volume = config.speed, config.volume

    def synthesize(self, text: str) -> Iterator[tuple[int, np.ndarray]]:
        for audio in self._voice.synthesize(text, self._speed):
            yield self._voice.sample_rate, (audio * self._volume * 32767).astype(np.int16)


class TextToSpeech:
    def __init__(self, config: TTSConfig, speakers: str = "") -> None:
        self._speakers = speakers
        self._voice = (_Holos if config.voice.startswith("holos-") else _Piper)(config)
        self._pronounce = config.pronounce

    def synthesize(self, text: str) -> Iterator[tuple[int, np.ndarray]]:
        """Частота й моно int16 для кожного речення, щойно воно готове."""
        yield from self._voice.synthesize(speakable(text, self._pronounce))

    def speak(self, text: str, stop: threading.Event) -> None:
        """Озвучує текст; stop перериває його посеред речення."""
        import sounddevice

        from jarvis.speech.devices import find

        stream = None
        try:
            for rate, audio in self.synthesize(text):
                if stream is None:
                    stream = sounddevice.OutputStream(
                        device=find(self._speakers, "output"),
                        samplerate=rate,
                        channels=1,
                        dtype="int16",
                    )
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

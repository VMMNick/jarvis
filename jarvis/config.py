"""Читання й перевірка config.toml."""

import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Section(BaseModel):
    # Помилка в назві параметра має зупинити запуск, а не мовчки ігноруватися.
    model_config = ConfigDict(extra="forbid")


class LLMConfig(_Section):
    model: str
    host: str = "http://127.0.0.1:11434"
    context: int = Field(8192, ge=2048)
    think: bool = False
    temperature: float = Field(0.2, ge=0, le=2)
    timeout_seconds: float = Field(120, gt=0)


class MemoryConfig(_Section):
    path: Path = Path("data/jarvis.db")
    history_exchanges: int = Field(6, ge=0)


class WebConfig(_Section):
    timeout_seconds: float = Field(10, gt=0)
    allow_local: list[str] = []


class ProgramsConfig(_Section):
    start_menu: bool = True


class FilesConfig(_Section):
    folders: list[str] = ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]


class WeatherConfig(_Section):
    city: str = Field("Київ", min_length=1)


class VoiceConfig(_Section):
    hotkey: str = "<ctrl>+<shift>+<space>"


class WidgetConfig(_Section):
    # active: лише під час розмови, always: завжди на екрані, off: ніколи.
    show: Literal["active", "always", "off"] = "active"


class STTConfig(_Section):
    model: str = "parakeet-uk"
    language: str = "uk"
    device: Literal["cuda", "cpu"] = "cuda"
    compute_type: str = "int8_float32"
    prompt: str = ""


class TTSConfig(_Section):
    voice: str = "holos-ostap"
    speaker: int | None = None
    speed: float = Field(1.0, gt=0, le=3)
    volume: float = Field(1.0, ge=0, le=1)
    folder: Path = Path("data/voices")
    pronounce: dict[str, str] = {}


class AppConfig(_Section):
    title: str
    path: str
    args: list[str] = []


class Config(_Section):
    llm: LLMConfig
    memory: MemoryConfig = MemoryConfig()
    web: WebConfig = WebConfig()
    programs: ProgramsConfig = ProgramsConfig()
    files: FilesConfig = FilesConfig()
    weather: WeatherConfig = WeatherConfig()
    voice: VoiceConfig = VoiceConfig()
    widget: WidgetConfig = WidgetConfig()
    stt: STTConfig = STTConfig()
    tts: TTSConfig = TTSConfig()
    apps: dict[str, AppConfig] = {}


def load_config(path: Path) -> Config:
    with path.open("rb") as file:
        config = Config.model_validate(tomllib.load(file))
    # Відносні шляхи рахуємо від config.toml, а не від поточної папки.
    root = path.resolve().parent
    config.memory.path = root / config.memory.path
    config.tts.folder = root / config.tts.folder
    return config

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
    # Обмеження довжини відповіді в токенах; 0 означає без обмеження.
    max_tokens: int = Field(0, ge=0)
    # Скільки хвилин після запиту модель лишається в пам'яті відеокарти.
    keep_alive_minutes: int = Field(30, ge=0)
    # Для ПК без потужної відеокарти: див. jarvis/light.py.
    light: bool = False


class AssistantConfig(_Section):
    name: str = ""
    formal: bool = True
    length: Literal["short", "normal", "detailed"] = "normal"
    instructions: str = ""


class ToolsConfig(_Section):
    """Назви функцій, які вимкнено або які щоразу питають дозволу."""

    off: list[str] = []
    ask: list[str] = []


class UIConfig(_Section):
    theme: Literal["system", "light", "dark"] = "system"
    scale: float = Field(1.0, ge=0.7, le=2)


class MemoryConfig(_Section):
    path: Path = Path("data/jarvis.db")
    history_exchanges: int = Field(6, ge=0)
    # Старші записи видаляються під час запуску; 0 означає зберігати завжди.
    keep_days: int = Field(0, ge=0)
    # Запам'ятовувати факти про користувача й зважати на них у кожній розмові.
    about_user: bool = True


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
    # hold: утримувати клавіші, поки говорите; toggle: натиснути, сказати, натиснути ще раз.
    mode: Literal["hold", "toggle"] = "hold"
    max_seconds: int = Field(30, ge=3, le=300)
    speak: bool = True
    # Назви пристроїв; порожній рядок означає типовий пристрій Windows.
    microphone: str = ""
    speakers: str = ""
    # Відгукуватися на «Hey Jarvis» без клавіш. Мікрофон тоді ввімкнений постійно.
    wake: bool = False
    # high чує краще, але частіше спрацьовує випадково.
    wake_sensitivity: Literal["low", "normal", "high"] = "normal"


class WidgetConfig(_Section):
    # active: лише під час розмови, always: завжди на екрані, off: ніколи.
    show: Literal["active", "always", "off"] = "active"


class STTConfig(_Section):
    model: str = "parakeet-uk"
    language: str = "uk"
    device: Literal["cuda", "cpu"] = "cuda"
    compute_type: str = "int8_float32"
    beam_size: int = Field(5, ge=1, le=20)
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


class StepConfig(_Section):
    """Одна дія сценарію. Значення кожної описано в scenarios.ACTIONS."""

    model_config = ConfigDict(extra="forbid", coerce_numbers_to_str=True)

    do: Literal[
        "open_app",
        "open_website",
        "open_file",
        "close_app",
        "media",
        "volume",
        "brightness",
        "say",
        "weather",
        "reminders",
        "wait",
        "show_desktop",
        "bluetooth_on",
        "home_on",
        "home_off",
        "screen_off",
        "lock",
        "sleep",
        "shutdown",
    ]
    value: str = ""


class ScenarioConfig(_Section):
    name: str = Field(min_length=1)
    # Інші фрази, які його вмикають; назва працює завжди.
    phrases: list[str] = []
    steps: list[StepConfig] = []


class Config(_Section):
    llm: LLMConfig
    assistant: AssistantConfig = AssistantConfig()
    tools: ToolsConfig = ToolsConfig()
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
    scenarios: list[ScenarioConfig] = []
    ui: UIConfig = UIConfig()


def load_config(path: Path) -> Config:
    with path.open("rb") as file:
        config = Config.model_validate(tomllib.load(file))
    # Відносні шляхи рахуємо від config.toml, а не від поточної папки.
    root = path.resolve().parent
    config.memory.path = root / config.memory.path
    config.tts.folder = root / config.tts.folder
    return config

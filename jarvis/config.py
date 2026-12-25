"""Читання й перевірка config.toml."""

import tomllib
from pathlib import Path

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


class AppConfig(_Section):
    title: str
    path: str
    args: list[str] = []


class Config(_Section):
    llm: LLMConfig
    memory: MemoryConfig = MemoryConfig()
    web: WebConfig = WebConfig()
    apps: dict[str, AppConfig] = {}


def load_config(path: Path) -> Config:
    with path.open("rb") as file:
        config = Config.model_validate(tomllib.load(file))
    # Відносний шлях до бази рахуємо від config.toml, а не від поточної папки.
    config.memory.path = path.resolve().parent / config.memory.path
    return config

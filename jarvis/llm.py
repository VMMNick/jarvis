"""Клієнт Ollama."""

from typing import Any

import httpx
import ollama

from jarvis import server
from jarvis.config import LLMConfig
from jarvis.light import BATCH, PATIENCE_SECONDS


class LLMError(Exception):
    """Проблема з Ollama, текст якої можна показати користувачеві."""


class LLM:
    def __init__(self, config: LLMConfig) -> None:
        self.config = config
        self._timeout = config.timeout_seconds
        if config.light:
            self._timeout = max(self._timeout, PATIENCE_SECONDS)
        # trust_env=False: запити до моделі не мають іти через системний проксі.
        self._client = ollama.AsyncClient(host=config.host, timeout=self._timeout, trust_env=False)

    async def check(self) -> None:
        """Перевіряє, що Ollama працює й потрібну модель завантажено. Закриту Ollama запускає."""
        if not await self._responds():
            await self._start_server()
        try:
            models = (await self._client.list()).models
        except (ConnectionError, httpx.HTTPError, ollama.ResponseError) as error:
            raise LLMError(self._silent()) from error
        wanted = self.config.model if ":" in self.config.model else f"{self.config.model}:latest"
        if wanted not in {model.model for model in models}:
            raise LLMError(
                f"Модель {self.config.model} не завантажено. "
                f"Виконайте: ollama pull {self.config.model}"
            )

    async def _responds(self) -> bool:
        try:
            await self._client.list()
        except (ConnectionError, httpx.HTTPError):
            return False
        except ollama.ResponseError:
            pass  # сервер працює, а про саму помилку скаже наступний запит
        return True

    async def _start_server(self) -> None:
        if not server.is_ours(self.config.host):
            raise LLMError(self._silent())
        home = server.folder()
        if home is None:
            raise LLMError("Ollama не знайдено на цьому ПК. Встановіть її з ollama.com.")
        try:
            started = await server.start(home, self._responds)
        except OSError as error:
            raise LLMError(f"Не вдалося запустити Ollama: {error}") from error
        if not started:
            raise LLMError("Ollama не запустилася. Відкрийте її вручну або перезавантажте ПК.")

    def _silent(self) -> str:
        return f"Ollama не відповідає на {self.config.host}. Запустіть програму Ollama."

    async def gpu_share(self) -> float | None:
        """Яка частина завантаженої моделі лежить у відеопам'яті: від 0 до 1."""
        for model in (await self._client.ps()).models:
            if model.model == self.config.model and model.size:
                return (model.size_vram or 0) / model.size
        return None

    async def chat(self, messages: list[dict], tools: list[dict[str, Any]]) -> ollama.Message:
        # -1 в Ollama означає без обмеження.
        limit = self.config.max_tokens or -1
        return (await self._request(messages, tools, self.config.think, limit)).message

    async def read(self, messages: list[dict], tools: list[dict[str, Any]]) -> None:
        """Модель читає початок розмови наперед, щоб відповідь на нього не чекала."""
        await self._request(messages, tools, self.config.think, 1)

    async def write(self, messages: list[dict], max_tokens: int) -> str:
        """Текст без функцій, роздумів і вигадок. Обірваний на півслові текст є помилкою."""
        response = await self._request(messages, [], False, max_tokens, temperature=0)
        if response.done_reason == "length":
            raise LLMError("Модель не змогла дописати текст до кінця.")
        return (response.message.content or "").strip()

    async def _request(
        self,
        messages: list[dict],
        tools: list[dict[str, Any]],
        think: bool,
        max_tokens: int,
        temperature: float | None = None,
    ) -> ollama.ChatResponse:
        if temperature is None:
            temperature = self.config.temperature
        options = {
            "num_ctx": self.config.context,
            "temperature": temperature,
            "num_predict": max_tokens,
        }
        if self.config.light:
            options["num_batch"] = BATCH

        async def send() -> ollama.ChatResponse:
            # Без потокової передачі: у ній розбір викликів функцій Qwen менш надійний
            # (github.com/ollama/ollama/pull/19705).
            return await self._client.chat(
                model=self.config.model,
                messages=messages,
                tools=tools,
                think=think,
                stream=False,
                options=options,
                keep_alive=f"{self.config.keep_alive_minutes}m",
            )

        try:
            try:
                return await send()
            except ConnectionError:
                # Ollama закрили, поки Jarvis працював. Запит до неї не дійшов.
                await self._start_server()
                return await send()
        except httpx.TimeoutException as error:
            raise LLMError(f"Модель не відповіла за {self._timeout:g} с.") from error
        except (ConnectionError, httpx.HTTPError) as error:
            raise LLMError("Зв'язок з Ollama втрачено.") from error
        except ollama.ResponseError as error:
            raise LLMError(f"Помилка Ollama: {error.error}") from error

"""Текстовий чат у консолі."""

import asyncio
import threading

from jarvis.core import Assistant
from jarvis.executor import Tool, ToolArgs
from jarvis.llm import LLMError

_EXIT = {"/exit", "/вихід"}
_NEW = {"/new", "/нова"}


async def _read_line(prompt: str) -> str:
    """input() у фоновому потоці, який не заважає програмі завершитися за Ctrl+C."""
    loop = asyncio.get_running_loop()
    line: asyncio.Future[str] = loop.create_future()

    def finish(value: str | None) -> None:
        if line.done():
            return
        if value is None:
            line.set_exception(EOFError())
        else:
            line.set_result(value)

    def read() -> None:
        try:
            value = input(prompt)
        except (EOFError, KeyboardInterrupt):
            value = None
        if not loop.is_closed():
            loop.call_soon_threadsafe(finish, value)

    threading.Thread(target=read, daemon=True).start()
    return await line


async def _confirm(tool: Tool, args: ToolArgs) -> bool:
    print(f"\nJarvis хоче виконати небезпечну дію: {tool.name} {args.model_dump()}")
    answer = await _read_line("Дозволити? Введіть «так»: ")
    return answer.strip().lower() == "так"


async def run_console(assistant: Assistant) -> None:
    print("Jarvis готовий. /нова починає розмову спочатку, /вихід закриває програму.\n")
    while True:
        try:
            text = (await _read_line("Ви: ")).strip()
        except EOFError:
            return
        if not text:
            continue
        if text.lower() in _EXIT:
            return
        if text.lower() in _NEW:
            assistant.new_conversation()
            print("Почали нову розмову.\n")
            continue
        try:
            answer = await assistant.ask(text, "console", _confirm)
        except LLMError as error:
            answer = str(error)
        print(f"Jarvis: {answer}\n")

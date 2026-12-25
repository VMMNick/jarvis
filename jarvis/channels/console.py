"""Текстовий чат у консолі."""

import asyncio
import logging
import threading

from jarvis.core import Assistant
from jarvis.executor import Tool, ToolArgs
from jarvis.llm import LLMError
from jarvis.reminders import watch
from jarvis.store import Store

log = logging.getLogger(__name__)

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


async def confirm(tool: Tool, args: ToolArgs) -> bool:
    print(f"\n{tool.confirmation(args)}")
    answer = await _read_line("Щоб дозволити, введіть «так»: ")
    return answer.strip().lower() == "так"


async def _show(text: str) -> None:
    print(f"\nJarvis: {text}\nВи: ", end="", flush=True)


async def prepare(assistant: Assistant, spoken: bool) -> None:
    try:
        await assistant.prepare(spoken)
    except LLMError as error:
        # Не біда: те саме прочитає перший запит, лише довше.
        log.warning("Не вдалося підготувати модель: %s", error)


async def run_console(assistant: Assistant, store: Store, light: bool = False) -> None:
    tasks = [asyncio.create_task(watch(store, _show))]
    if light:
        tasks.append(asyncio.create_task(prepare(assistant, spoken=False)))
        print("Прості команди працюють одразу, а до розмови Jarvis ще кілька хвилин готується.")
    try:
        await _talk(assistant)
    finally:
        for task in tasks:
            task.cancel()


async def _talk(assistant: Assistant) -> None:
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
            answer = await assistant.ask(text, "console", confirm)
        except LLMError as error:
            answer = str(error)
        print(f"Jarvis: {answer}\n")

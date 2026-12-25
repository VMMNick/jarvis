"""Текстовий чат у консолі."""

import asyncio

from jarvis.core import Assistant
from jarvis.executor import Tool, ToolArgs
from jarvis.llm import LLMError

_EXIT = {"/exit", "/вихід"}
_NEW = {"/new", "/нова"}


async def _confirm(tool: Tool, args: ToolArgs) -> bool:
    print(f"\nJarvis хоче виконати небезпечну дію: {tool.name} {args.model_dump()}")
    answer = await asyncio.to_thread(input, "Дозволити? Введіть «так»: ")
    return answer.strip().lower() == "так"


async def run_console(assistant: Assistant) -> None:
    print("Jarvis готовий. /нова починає розмову спочатку, /вихід закриває програму.\n")
    while True:
        try:
            text = (await asyncio.to_thread(input, "Ви: ")).strip()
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

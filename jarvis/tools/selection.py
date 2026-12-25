"""Робота з текстом, який користувач виділив у будь-якій програмі."""

import asyncio
import re
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import Field

from jarvis import clipboard, editor, windows
from jarvis.config import LLMConfig
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.llm import LLM, LLMError

NAME = "selected_text"
MAX_LENGTH = 5000
# Довше слухати незручно, тож такий текст лише копіюється.
MAX_SPOKEN = 600

# Вставлений у термінал текст може виконатися як команда. У JetBrains і Visual Studio
# вбудований термінал не відрізнити від редактора.
_NO_PASTE = {
    "windowsterminal", "cmd", "powershell", "pwsh", "conhost", "openconsole", "wsl", "bash",
    "wezterm-gui", "alacritty", "mintty", "putty", "kitty", "tabby", "hyper", "mobaxterm",
    "idea64", "pycharm64", "webstorm64", "phpstorm64", "clion64", "goland64", "rider64",
    "rubymine64", "datagrip64", "studio64", "devenv",
}  # fmt: skip
# Тут редактор видно з даних у буфері.
_CODE_EDITORS = {"code", "code - insiders", "cursor", "windsurf", "vscodium"}


class SelectedTextArgs(ToolArgs):
    action: Literal["translate", "shorten", "fix", "rewrite", "explain"] = Field(
        description="fix: виправити помилки, rewrite: переписати за вказівкою, "
        "explain: розповісти, про що текст"
    )
    language: str | None = Field(None, max_length=40, description="Мова перекладу, якщо названа")
    instruction: str | None = Field(None, max_length=300, description="Вказівка для rewrite")
    replace: bool = Field(False, description="true, якщо переклад просять вставити замість тексту")


_LANGUAGES = (
    "англійськ|українськ|німецьк|польськ|французьк|іспанськ|італійськ|чеськ|словацьк|румунськ|"
    "португальськ|турецьк|литовськ|болгарськ|угорськ|японськ|китайськ|корейськ|російськ"
)
_VERBS = {
    "translate": r"переклад(?:и|іть|еш|ете)|перекласти",
    "shorten": r"скорот(?:и|іть|иш|ите|ити)|стисн(?:и|іть)",
    "fix": r"виправ(?:те|иш|ите|ити)?",
    "explain": r"поясн(?:и|іть|иш|ити)|про що|розка(?:жи|жіть)",
}
_SELECTED = re.compile(
    r"\bвиділен\w*|\b(?:цей|цього|цьому|цим)\s+(?:текст|абзац|лист|уривок|уривк)\w*|"
    r"\b(?:це|цьому|цього)\s+(?:речення|реченні|повідомлення|повідомленні)|\bтут написано",
    re.IGNORECASE,
)
# «Зроби цей текст ввічливішим», але не «зроби виділене жирним».
_REWRITE = re.compile(
    r"\b(?:перепи(?:ши|шіть)|перероби|зроби(?:ти)?)\b(?!.*\b(?:жирн|курсив|більшим|меншим|кольор))"
    r".*\b(?:\w+[иі]м|\w+іше|коротко|просто|офіційно|як\s+\w+.*)\W*$",
    re.IGNORECASE,
)
_THIS = re.compile(r"\b(?:це|оце)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Request:
    arguments: dict[str, Any]
    # «Переклади це» може стосуватися й попередньої розмови.
    certain: bool


def understand(text: str) -> Request | None:
    """Просте прохання про виділений текст: мала модель часто просить надіслати їй цей текст.

    Складніші, з кількома діями чи власною вказівкою, лишаються моделі.
    """
    if len(text.split()) > 9 or re.search(
        r"[«\"“:]|\b(?:і|й|та|а|потім|не)\b", text, re.IGNORECASE
    ):
        return None
    actions = [
        name for name, verb in _VERBS.items() if re.search(rf"\b(?:{verb})\b", text, re.IGNORECASE)
    ]
    certain = bool(_SELECTED.search(text))
    if certain and not actions and _REWRITE.search(_SELECTED.sub("текст", text)):
        return Request({"action": "rewrite", "instruction": text.strip()}, certain)
    if len(actions) != 1 or not (certain or actions[0] == "translate" and _THIS.search(text)):
        return None
    arguments: dict[str, Any] = {"action": actions[0]}
    if actions[0] == "translate":
        languages = re.findall(rf"\b(?:{_LANGUAGES})", text, re.IGNORECASE)
        if len(languages) > 1:
            return None
        if languages:
            arguments["language"] = languages[0].lower() + "а"
        if re.search(r"\b(?:замін|встав|постав)", text, re.IGNORECASE):
            arguments["replace"] = True
    return Request(arguments, certain)


def may_paste(window: windows.Window, selected: clipboard.Selection) -> bool:
    process = window.process.lower().removesuffix(".exe")
    return process not in _NO_PASTE and (process not in _CODE_EDITORS or selected.editor)


def selected_text_tool(config: LLMConfig) -> Tool:
    # Довший текст разом із відповіддю не вмістився б у контекст.
    limit = min(MAX_LENGTH, config.context - 500)

    def read() -> tuple[windows.Window, clipboard.Selection]:
        window = windows.active()
        if window is None:
            raise ToolError("Спершу виділіть текст у потрібній програмі.")
        selected = clipboard.copy_selection()
        if selected is None or selected.whole_line:
            raise ToolError("Нічого не виділено. Виділіть текст і повторіть.")
        if not selected.text.strip():
            raise ToolError("Виділено не текст.")
        if len(selected.text) > limit:
            raise ToolError(f"Тексту забагато. Виділіть частину, до {limit} символів.")
        return window, selected

    def write(window: windows.Window, selected: clipboard.Selection, result: str) -> str:
        if not may_paste(window, selected):
            clipboard.put(result)
            return "Сюди сам не вставляю, тож результат скопіював. Вставте його, де потрібно."
        # Поки модель думала, користувач міг перейти в інше місце.
        if windows.active() != window or clipboard.copy_selection() != selected:
            clipboard.put(result)
            return "Виділення вже інше, тож результат скопіював. Вставте його, де потрібно."
        # Chrome читає буфер і на сторінці, де змінити нічого не можна: там виділення лишається.
        if clipboard.paste(result) and clipboard.copy_selection() != selected:
            return "Замінив. Якщо не сподобається, натисніть Ctrl+Z."
        clipboard.put(result)
        answer = "Тут текст змінити не можна, тож результат скопіював."
        if editor.is_ukrainian(result) and len(result) <= MAX_SPOKEN:
            answer += f" Ось він: {result.strip()}"
        return answer

    async def run(args: SelectedTextArgs) -> str:
        try:
            window, selected = await asyncio.to_thread(read)
            result = await editor.process(
                LLM(config), args.action, selected.text, args.language, args.instruction
            )
            if args.action == "fix" and result == selected.text:
                return "Помилок не знайшов."
            # Українською перекладають, щоб прочитати, а іншою мовою, щоб надіслати.
            read_only = args.action == "explain" or (
                args.action == "translate" and editor.is_ukrainian(result) and not args.replace
            )
            if not read_only:
                return await asyncio.to_thread(write, window, selected, result)
            if len(result) > MAX_SPOKEN:
                await asyncio.to_thread(clipboard.put, result)
                return "Текст довгий, тож я його скопіював. Вставте, де зручно прочитати."
            return result.strip()
        except (LLMError, editor.EditError, clipboard.ClipboardError) as error:
            raise ToolError(str(error)) from error

    return Tool(
        name=NAME,
        title="Працювати з виділеним текстом",
        description="Змінює, перекладає або пояснює текст, який користувач виділив на екрані. "
        "Сама бере цей текст, не проси його.",
        args=SelectedTextArgs,
        run=run,
        direct=True,
    )

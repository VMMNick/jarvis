"""Виділений текст: правки моделі, вставлення й клавіші."""

import asyncio

import pytest

from jarvis import clipboard, editor, windows
from jarvis.clipboard import Selection
from jarvis.executor import Executor
from jarvis.llm import LLM
from jarvis.speech.hotkey import HoldDetector, KeyGuard
from jarvis.tools import selection

WORDS = set("він добрий гарна погода з'їли сьогодні обід чудова книжки ходив пішов".split())


def knows(word):
    return word.lower() in WORDS


@pytest.fixture
def desk(monkeypatch, fake_ollama):
    """Активне вікно й буфер обміну без Windows."""

    class Desk:
        window = windows.Window(1, "Лист", "notepad.exe", "Notepad")
        selected = Selection("Сьогодні гарна погода")
        editable = True
        pasted = kept = None

        def paste(self, text):
            if self.editable:
                self.pasted, self.selected = text, None
            else:
                self.kept = text
            return self.editable

        def run(self, **arguments):
            async def no(tool, args):
                raise AssertionError("підтвердження не очікувалося")

            tool = selection.selected_text_tool(fake_ollama.config)
            return asyncio.run(Executor([tool]).execute(tool.name, arguments, no))

    desk = Desk()
    monkeypatch.setattr(windows, "active", lambda: desk.window)
    monkeypatch.setattr(clipboard, "copy_selection", lambda: desk.selected)
    monkeypatch.setattr(clipboard, "paste", desk.paste)
    monkeypatch.setattr(clipboard, "put", lambda text: setattr(desk, "kept", text))
    monkeypatch.setattr(editor, "_dictionary", lambda: None)
    return desk


def test_translation_replaces_the_selection(desk, fake_ollama):
    desk.selected = Selection("  Гарна погода\n")
    fake_ollama.say("«Nice weather»")
    result = desk.run(action="translate", language="англійська")
    assert result.status == "ok" and result.text.startswith("Замінив")
    assert desk.pasted == "  Nice weather\n"
    request = fake_ollama.requests[0]
    assert not request.get("tools") and request["options"]["temperature"] == 0


def test_translation_to_ukrainian_is_read_aloud(desk, fake_ollama):
    desk.selected = Selection("Nice weather")
    fake_ollama.say("Гарна погода")
    assert desk.run(action="translate").text == "Гарна погода"
    assert desk.pasted is None and desk.kept is None
    desk.selected = Selection("Nice weather")
    fake_ollama.say("Гарна погода")
    desk.run(action="translate", replace=True)
    assert desk.pasted == "Гарна погода"


def test_long_translation_is_copied(desk, fake_ollama):
    desk.selected = Selection("Nice weather")
    fake_ollama.say("Гарна погода. " * 60)
    assert "скопіював" in desk.run(action="translate").text
    assert desk.kept.startswith("Гарна погода.")


@pytest.mark.parametrize(
    ("process", "selected", "pasted"),
    [
        ("WindowsTerminal.exe", {}, False),
        ("Code.exe", {}, False),
        ("Code.exe", {"editor": True}, True),
        ("chrome.exe", {}, True),
    ],
)
def test_terminals_never_get_text(desk, fake_ollama, process, selected, pasted):
    desk.window = windows.Window(1, "", process, "")
    desk.selected = Selection("Гарна погода", **selected)
    fake_ollama.say("Nice weather")
    desk.run(action="translate", language="англійська")
    assert (desk.pasted, desk.kept)[not pasted] == "Nice weather"
    assert (desk.pasted, desk.kept)[pasted] is None


def test_read_only_page_leaves_the_result_in_the_clipboard(desk, fake_ollama):
    desk.editable = False
    fake_ollama.say("Гарна погода")
    result = desk.run(action="shorten")
    assert "змінити не можна" in result.text and "Гарна погода" in result.text
    assert desk.kept == "Гарна погода"


def test_page_that_takes_the_text_but_does_not_change(desk, fake_ollama, monkeypatch):
    monkeypatch.setattr(clipboard, "paste", lambda text: True)
    fake_ollama.say("Гарна погода")
    assert "змінити не можна" in desk.run(action="shorten").text
    assert desk.kept == "Гарна погода"


def test_moved_selection_is_not_overwritten(desk, fake_ollama, monkeypatch):
    copies = iter([Selection("Гарна погода"), Selection("інше")])
    monkeypatch.setattr(clipboard, "copy_selection", lambda: next(copies))
    fake_ollama.say("Nice weather")
    assert "вже інше" in desk.run(action="translate").text
    assert desk.pasted is None and desk.kept == "Nice weather"


@pytest.mark.parametrize(
    ("selected", "text"),
    [
        (None, "Нічого не виділено"),
        (Selection("рядок", whole_line=True), "Нічого не виділено"),
        (Selection(" \n"), "не текст"),
        (Selection("а" * 5001), "забагато"),
    ],
)
def test_nothing_to_work_on(desk, fake_ollama, selected, text):
    desk.selected = selected
    result = desk.run(action="fix")
    assert result.status == "error" and text in result.text
    assert fake_ollama.requests == []


def test_answer_instead_of_a_correction_is_not_used(desk, fake_ollama):
    fake_ollama.say(
        "Звісно! Ось виправлений текст, у якому я нічого не знайшов і нічого не змінив."
    )
    assert desk.run(action="fix").text == "Помилок не знайшов."
    assert desk.pasted is None


def test_longer_or_translated_result_is_refused(desk, fake_ollama):
    fake_ollama.say("Сьогодні надзвичайно гарна погода")
    assert desk.run(action="shorten").status == "error"
    fake_ollama.say("Nice weather")
    assert desk.run(action="shorten").status == "error"
    assert desk.run(action="rewrite").status == "error"
    assert desk.pasted is None


def test_cut_off_text_is_an_error(desk, fake_ollama, monkeypatch):
    from jarvis.llm import LLMError

    async def cut(*args):
        raise LLMError("не змогла дописати")

    monkeypatch.setattr(LLM, "write", cut)
    assert desk.run(action="fix").status == "error"
    assert desk.pasted is None


def test_fix_keeps_paragraphs_and_lines(fake_ollama):
    text = "Перший рядок\nдругий рядок\n\n---\n\nТретій"
    # Модель злила два рядки, тому кожен виправляється окремо.
    for answer in ("Перший рядок другий рядок", "Перший рядок.", "Другий рядок", "Третій."):
        fake_ollama.say(answer)
    result = asyncio.run(editor.fix(LLM(fake_ollama.config), text, None))
    assert result == "Перший рядок.\nДругий рядок\n\n---\n\nТретій."


def test_invented_words_are_rewritten(fake_ollama):
    fake_ollama.say("Він добрий недовіга")
    fake_ollama.say("Він добрий обід")
    llm = LLM(fake_ollama.config)
    result = asyncio.run(editor.translate(llm, "He is good lunch", "українська", knows))
    assert result == "Він добрий обід"
    assert "недовіга" in fake_ollama.requests[1]["messages"][-1]["content"]


def test_synonyms_are_undone():
    assert editor.keep_words("Гарна погода", "Чудова погода", knows) == "Гарна погода"
    assert editor.keep_words("він ходив, вкусний", "Він пішов, смачний", knows) == (
        "Він ходив, смачний"
    )


def test_missing_apostrophe():
    assert editor.with_apostrophes("Ми зїли, буряк", knows) == "Ми з'їли, буряк"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Дякую за швидку відповідь", True),
        ("Привет, напомни мне о встрече, она в среду", False),
        ("Thanks", False),
        ("Відкрий Chrome", True),
    ],
)
def test_language(text, expected):
    assert editor.is_ukrainian(text) is expected


def test_hotkey_does_not_reach_the_window():
    events = []
    detector = HoldDetector(
        ["ctrl", "shift", " "], lambda: events.append("down"), lambda: events.append("up")
    )
    guard = KeyGuard(detector, " ")
    assert not guard.takes(True) and not guard.takes(False)  # звичайний пробіл
    detector.press("ctrl")
    detector.press("shift")
    assert guard.takes(True) and guard.takes(True)
    detector.release("ctrl")
    assert guard.takes(True) and guard.takes(False)
    assert events == ["down", "up"]
    assert not guard.takes(True)


@pytest.mark.parametrize(
    ("text", "arguments"),
    [
        (
            "Переклади виділений текст англійською",
            {"action": "translate", "language": "англійська"},
        ),
        ("Джарвіс, переклади цей текст", {"action": "translate"}),
        (
            "Заміни виділене, переклади німецькою",
            {"action": "translate", "language": "німецька", "replace": True},
        ),
        ("Можеш виправити помилки у виділеному тексті?", {"action": "fix"}),
        ("Скороти цей текст", {"action": "shorten"}),
        ("Про що тут написано?", {"action": "explain"}),
        (
            "Зроби цей текст ввічливішим",
            {"action": "rewrite", "instruction": "Зроби цей текст ввічливішим"},
        ),
        (
            "Перепиши виділене як офіційний лист",
            {"action": "rewrite", "instruction": "Перепиши виділене як офіційний лист"},
        ),
        ("Поясни виділене", {"action": "explain"}),
    ],
)
def test_simple_requests_need_no_model(text, arguments):
    request = selection.understand(text)
    assert request.arguments == arguments and request.certain


@pytest.mark.parametrize(
    "text",
    [
        "Переклади «доброго ранку» англійською",
        "Як перекласти слово яблуко?",
        "Переклади виділене і запиши в нотатки",
        "Не перекладай цей текст",
        "Зроби виділене жирним",
        "Зроби скриншот цього вікна",
        "Перепиши цей текст",
        "Поясни, що це таке",
        "Про що фільм Матриця?",
        "Відкрий хром",
    ],
)
def test_other_requests_go_to_the_model(text):
    assert selection.understand(text) is None


def ask(fake_ollama, text):
    from jarvis.core import Assistant
    from jarvis.memory import Memory

    async def no(tool, args):
        return False

    tool = selection.selected_text_tool(fake_ollama.config)
    memory = Memory(":memory:")
    assistant = Assistant(LLM(fake_ollama.config), Executor([tool]), memory, 6)
    return asyncio.run(assistant.ask(text, "voice", no, spoken=True))


def test_assistant_works_on_the_selection_at_once(desk, fake_ollama):
    fake_ollama.say("Nice weather")
    assert ask(fake_ollama, "Переклади виділене англійською").startswith("Замінив")
    assert len(fake_ollama.requests) == 1
    desk.selected = None
    assert "Нічого не виділено" in ask(fake_ollama, "Скороти цей текст")
    assert len(fake_ollama.requests) == 1


def test_this_may_mean_the_conversation(desk, fake_ollama):
    desk.selected = None
    fake_ollama.say("Good morning")
    assert ask(fake_ollama, "Переклади це англійською") == "Good morning"

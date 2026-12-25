import asyncio
from pathlib import Path

import pytest

from jarvis.config import load_config
from jarvis.evaluate import Case, evaluate, judge, load_cases
from jarvis.executor import Executor
from jarvis.llm import LLM
from jarvis.tools import build_tools

EXECUTOR = Executor(build_tools(load_config(Path(__file__).parents[1] / "config.toml")))


def test_cases_match_shipped_tools():
    cases = load_cases()
    assert len(cases) == 30
    for case in cases:
        if case.tool:
            EXECUTOR.validate(case.tool, case.args)


@pytest.mark.parametrize(
    ("case", "calls", "correct"),
    [
        (Case("", "open_app", {"name": "vscode"}), [("open_app", {"name": "vscode"})], True),
        (Case("", "open_app", {"name": "vscode"}), [("open_app", {"name": "cursor"})], False),
        (Case("", "open_app", {"name": "vscode"}), [], False),
        (Case("", "check_url", {"url": "a.com"}), [("check_url", {"url": "https://a.com/"})], True),
        (Case(""), [], True),
        (Case(""), [("system_info", {})], False),
        # Виконавець відхилить невідому програму, тому нічого не станеться.
        (Case(""), [("open_app", {"name": "photoshop"})], True),
    ],
)
def test_judge(case, calls, correct):
    assert (judge(case, calls, EXECUTOR) is None) is correct


def test_evaluate_counts(fake_ollama, capsys):
    fake_ollama.say("")
    fake_ollama.call("open_app", name="vscode")
    fake_ollama.say("Привіт!")
    cases = [Case("Відкрий VS Code", "open_app", {"name": "vscode"}), Case("Стан?", "system_info")]
    assert asyncio.run(evaluate(LLM(fake_ollama.config), EXECUTOR, cases)) == 1
    assert "правильно 1 із 2" in capsys.readouterr().out

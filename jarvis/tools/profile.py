"""Пам'ять про користувача: уподобання й звички, які Jarvis знає в кожній розмові.

Факти зберігаються окремо від історії розмов і потрапляють у підказку моделі з номерами,
щоб вона могла забути саме потрібний.
"""

import re
from collections.abc import Iterable

from pydantic import Field

from jarvis.executor import Tool, ToolArgs, ToolError, ToolResult
from jarvis.memory import Memory
from jarvis.store import Fact, Store
from jarvis.text import similarity, words
from jarvis.tools.notes import choose

REMEMBER = "remember"
FORGET = "forget"
MAX_LENGTH = 200
# Усі факти разом: приблизно 700 із 8192 токенів контексту.
MAX_TOTAL = 2000

_SECRET = re.compile(
    r"парол|пін-?код|\bpin\b|\bcvv\b|password|(?:\d[ -]?){13,}",
    re.IGNORECASE,
)

# «Як звати мою дівчину?» нічого про неї не розповідає.
_QUESTION = re.compile(
    r"\W*(?:а |і |о |в |у )?(?:як|що|хто|де|куди|коли|скільки|чому|чи|котр|яка|який|яке|які)\w*\b.*\?",
    re.IGNORECASE | re.DOTALL,
)
_FILLER = r"(?:(?:ти|ви|вже|ще|взагалі)\s+)*"
_KNOW = r"(?:знає(?:ш|те)|пам['’ʼ]ятає(?:ш|те)|запам['’ʼ]ята(?:в|ли))"
_RECALL = re.compile(
    rf"\W*(?:(?:джарвіс|а|ну|скажи|розкажи|нагадай)\W+)*що\s+{_FILLER}"
    rf"(?:про\s+мене\s+{_FILLER}{_KNOW}|{_KNOW}\s+про\s+мене)\W*",
    re.IGNORECASE,
)
# Жити, звати, прокидатися, пробудження, лягати, народитися: за звучанням, як у text.words.
_SINGLE = tuple(words("жив зват прокид пробуд ляга народ"))
_LIVES = words("живете")[0]
_MOVED = words("переїха")[0]
_NOW = set(words("тепер зараз вже уже"))
_EVERYTHING = re.compile(r"\b(?:все|усе|всі|усі|всього)\b", re.IGNORECASE)
_ABOUT_SELF = re.compile(
    r"\b(?:я|мені|мене|мою|моя|мій|моє|моїх|моєму)\b.*\b(?:люблю|обожнюю|ненавиджу|подоба\w+|живу|"
    r"переїхав|переїхала|працюю|навчаюся|вчуся|прокидаюс[яь]|встаю|лягаю|звати|алергія|"
    r"вегетаріан\w+|веган\w*|народи\w+|день народження)\b",
    re.IGNORECASE,
)
_ABOUT_MEMORY = re.compile(r"\bзапам['’ʼ]ята[йв]|\bзабу(?:дь|в|то)\b", re.IGNORECASE)


def describe(facts: list[Fact], programs: Iterable[str] = ()) -> str:
    """Доповнення до підказки; порожнє, поки Jarvis нічого не знає."""
    lines = [f"{fact.id}. {fact.text}" for fact in facts]
    if programs := ", ".join(programs):
        lines.append(f"Найчастіше відкриває програми: {programs}")
    if not lines:
        return ""
    return (
        "\n\nЩо ти знаєш про користувача з попередніх розмов:\n"
        + "\n".join(lines)
        + "\nПорада не має суперечити жодному з цих фактів. Вегетаріанцю не "
        "радь м'яса й риби, при алергії не радь її причини. Погоду без назви міста питають для "
        "міста, де користувач живе. Якщо факт не стосується запитання, не згадуй його. Відповідай реченнями, без списків."
    )


def known(store: Store, memory: Memory) -> str:
    return describe(store.facts(), memory.usual_programs())


def recall(text: str, store: Store, memory: Memory) -> str | None:
    """Відповідь на «Що ти про мене знаєш?». Мала модель додавала б до неї вигадане."""
    if not _RECALL.fullmatch(text):
        return None
    lines = [fact.text for fact in store.facts()]
    if programs := memory.usual_programs():
        lines.append(f"Найчастіше ви відкриваєте {', '.join(programs)}")
    if not lines:
        return "Поки нічого. Розкажіть щось про себе, і я запам'ятаю."
    return "Ось що я знаю. " + ". ".join(line[0].upper() + line[1:] for line in lines) + "."


def _words(text: str) -> list[str]:
    """«Ви переїхали до Одеси» теж про те, де людина живе."""
    return [_LIVES if word.startswith(_MOVED) else word for word in words(text)]


def _subject(fact: str) -> list[str]:
    """«Ви живете» для «Ви живете в Одесі»: значення тут одне, тому нове замінює старе."""
    known = [word for word in _words(fact) if word not in _NOW]
    ends = [place for place, word in enumerate(known) if word.startswith(_SINGLE)]
    return [word[:4] for word in known[: ends[0] + 1]] if ends else []


def said_by_user(facts: object, texts: Iterable[str]) -> list[str]:
    """Факти зі слів користувача: без вигаданих і вичитаних на сайті.

    Досить одного спільного слова: «Я переїхав до Одеси» модель запише як «Живе в Одесі».
    Аргумент ще не перевірено, тому модель могла дати що завгодно.
    """
    sentences = [part for text in texts for part in re.split(r"(?<=[.!?])\s+", text)]
    said = {
        word[:3]
        for sentence in sentences
        if not _QUESTION.match(sentence)
        for word in words(sentence)
        if len(word) > 2
    }
    return [
        fact
        for fact in (facts if isinstance(facts, list) else [facts])
        if isinstance(fact, str)
        and any(word[:3] in said for word in words(fact) if not word.startswith("koristuvach"))
    ]


def tells_about_self(text: str) -> bool:
    """«Я прокидаюся о сьомій»: мала модель інколи лише відповідає, нічого не запам'ятавши."""
    return "?" not in text and bool(_ABOUT_SELF.search(text))


def false_claim(asked: str, answer: str, failures: list[ToolResult]) -> str | None:
    """Відповідь замість слів моделі, якщо пам'ять не змінилася, а йшлося саме про це."""
    if not failures or not (_ABOUT_MEMORY.search(asked) or _ABOUT_MEMORY.search(answer)):
        return None
    result = failures[-1]
    return result.text if result.status == "error" else "Не вдалося це запам'ятати. Скажіть інакше."


def problem(text: str) -> str | None:
    """Чому такий факт не можна зберегти або None."""
    if len(text) > MAX_LENGTH:
        return f"Запис задовгий, вистачить {MAX_LENGTH} символів."
    if _SECRET.search(text):
        return "Паролів, кодів і номерів карток не запам'ятовую: пам'ять не зашифрована."
    return None


class RememberArgs(ToolArgs):
    facts: list[str] = Field(
        min_length=1,
        max_length=5,
        description="Кожен факт окремим реченням, на «ви»: «Ви живете в ...», «Вашу сестру звати ...»",
    )


def remember_tool(store: Store) -> Tool:
    async def run(args: RememberArgs) -> str:
        texts = [text for fact in args.facts if (text := " ".join(fact.split()).rstrip("."))]
        for text in texts:
            if wrong := problem(text):
                raise ToolError(wrong)
        facts = store.facts()
        new = [
            text for text in texts if not any(similarity(text, fact.text) == 1 for fact in facts)
        ]
        if not new:
            return "Це вже відомо."
        subjects = [subject for text in new if (subject := _subject(text))]
        old = [fact for fact in facts if _subject(fact.text) in subjects]
        size = sum(len(fact.text) for fact in facts if fact not in old)
        if size + sum(map(len, new)) > MAX_TOTAL:
            raise ToolError(
                "Пам'ять про вас заповнена. Зайве можна прибрати в налаштуваннях, "
                "на сторінці «Пам'ять»."
            )
        for text in new:
            store.add_fact(text)
        for fact in old:
            store.delete_fact(fact.id)
        return "Запам'ятав."

    return Tool(
        name=REMEMBER,
        title="Запам'ятовувати про вас",
        description="Запам'ятовує факт про користувача: ім'я, місто, смаки, звички, робота, близькі. "
        "Коли просять запам'ятати або розповідають про себе. Не для запитань, справ і списків.",
        args=RememberArgs,
        run=run,
    )


class ForgetArgs(ToolArgs):
    query: str = Field(max_length=200, description="Номер потрібного факту; усі: all")


def forgets_too_much(query: object, asked: str) -> bool:
    """На «Забудь, де я живу» мала модель інколи просить забути все."""
    text = str(query).strip().lower()
    return (text == "all" or bool(_EVERYTHING.search(text))) and not _EVERYTHING.search(asked)


def _chosen(facts: list[Fact], query: str) -> list[Fact]:
    """Факт за номером або словами: «де я живу» підходить до «Ви живете в Одесі»."""
    asked = {word[:4] for word in _words(query) if len(word) > 3}
    scores = [len(asked & {word[:4] for word in _words(fact.text)}) for fact in facts]
    if scores and (best := max(scores)) and scores.count(best) == 1:
        return [facts[scores.index(best)]]
    return choose(facts, query, "Я ще нічого про вас не запам'ятав.")


def forget_tool(store: Store) -> Tool:
    async def run(args: ForgetArgs) -> str:
        chosen = _chosen(store.facts(), args.query)
        for fact in chosen:
            store.delete_fact(fact.id)
        return "Забув: " + "; ".join(fact.text for fact in chosen) + "."

    def everything(args: ForgetArgs) -> bool:
        try:
            return len(_chosen(store.facts(), args.query)) > 1
        except ToolError:
            return False

    return Tool(
        name=FORGET,
        title="Забувати про вас",
        description="Забуває відомий факт про користувача, коли кажуть «забудь».",
        args=ForgetArgs,
        run=run,
        dangerous=everything,
        question=lambda args: "Забути все, що Jarvis про вас знає?",
        direct=True,
    )

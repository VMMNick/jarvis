"""Ядро: запит -> модель -> функція -> відповідь."""

import re
from datetime import datetime

from jarvis.executor import Confirm, Executor
from jarvis.llm import LLM
from jarvis.memory import Memory

MAX_STEPS = 5

_WEEKDAYS = ("понеділок", "вівторок", "середа", "четвер", "п'ятниця", "субота", "неділя")

_PROMPT = """\
Ти Jarvis, помічник на комп'ютері користувача. Відповідай грамотною українською, коротко й по суті, \
звертайся на «ви». Пиши звичайним текстом без Markdown, LaTeX та емодзі.

Правила:
- Якщо для відповіді потрібна дія або поточні дані, виклич відповідну функцію. Не вигадуй результат.
- Якщо потрібної функції або програми немає, прямо скажи, що не вмієш цього. Не підміняй її іншою.
- Ти вмієш лише те, що описано у функціях. Для решти дій не проси підтвердження чи уточнень: одразу скажи, що не вмієш.
- Кажи, що дію виконано, лише якщо функція це підтвердила. Якщо вона повернула помилку, передай її.
- Відкривай програму, лише якщо користувач просить саме її відкрити. Не відкривай програму замість дії, якої не вмієш.
- На прості запитання, обчислення й розмову відповідай без функцій.

Зараз {now}."""


# Мала модель інколи пише «Відкриваю...», але функцію не викликає.
# Лише на початку відповіді: «Я відкриваю програми й шукаю файли» є розповіддю про вміння.
_EMPTY_PROMISE = re.compile(
    r"^\W*(?:(?:гаразд|добре|звісно|звичайно|так|окей|зараз|вже|уже)\W+)*"
    r"(?:відкриваю|запускаю|перевіряю|закриваю|вмикаю|увімкнув|вимикаю|вимкнув|ставлю|поставив|"
    r"нагадаю|нагадуватиму|записую|записав|шукаю|скасовую|скасував|блокую|перезавантажую)\b",
    re.IGNORECASE,
)

_REMINDER = (
    "Ти не викликав функцію, тому нічого не відбулося. "
    "Виклич потрібну функцію зараз або скажи, що не вмієш цього."
)

_SPOKEN = """

Відповідь буде озвучено: скажи найважливіше одним або двома короткими реченнями, без списків. \
Запит розпізнано з голосу, тому в ньому можливі помилки: зважай на схожі за звучанням слова."""


def system_prompt(now: datetime | None = None, spoken: bool = False) -> str:
    now = now or datetime.now()
    prompt = _PROMPT.format(now=f"{_WEEKDAYS[now.weekday()]}, {now:%d.%m.%Y, %H:%M}")
    return prompt + _SPOKEN if spoken else prompt


class Assistant:
    def __init__(
        self, llm: LLM, executor: Executor, memory: Memory, history_exchanges: int
    ) -> None:
        self._llm = llm
        self._executor = executor
        self._memory = memory
        self._history_exchanges = history_exchanges
        self._context_start = 0

    def new_conversation(self) -> None:
        """Модель забуває попередню розмову; записи в базі лишаються."""
        self._context_start = self._memory.last_id()

    async def ask(self, text: str, channel: str, confirm: Confirm, spoken: bool = False) -> str:
        context = [
            {"role": "system", "content": system_prompt(spoken=spoken)},
            *self._memory.history(channel, self._history_exchanges, self._context_start),
        ]
        exchange: list[dict] = [{"role": "user", "content": text}]
        answer = "Не вдалося завершити запит: модель викликала забагато функцій поспіль."
        reminder: list[dict] = []
        for _ in range(MAX_STEPS):
            reply = await self._llm.chat(context + exchange + reminder, self._executor.schemas())
            if not reply.tool_calls:
                answer = (reply.content or "").strip() or "Модель повернула порожню відповідь."
                if len(exchange) > 1 or not _EMPTY_PROMISE.search(answer):
                    break
                if reminder:
                    answer = "Не вдалося виконати команду. Спробуйте сказати її інакше."
                    break
                reminder = [
                    {"role": "assistant", "content": answer},
                    {"role": "user", "content": _REMINDER},
                ]
                continue
            reminder = []
            exchange.append(reply.model_dump(exclude_none=True, exclude={"thinking"}))
            results = []
            for call in reply.tool_calls:
                name, arguments = call.function.name, call.function.arguments
                result = await self._executor.execute(name, arguments, confirm)
                results.append((name, result))
                self._memory.log_tool(channel, name, arguments, result.status, result.text)
                exchange.append(
                    {
                        "role": "tool",
                        "tool_name": name,
                        "content": f"[{result.status}] {result.text}",
                    }
                )
            if spoken and all(r.status == "ok" and self._executor.is_direct(n) for n, r in results):
                answer = " ".join(result.text for _, result in results)
                break
        exchange.append({"role": "assistant", "content": answer})
        self._memory.add_exchange(channel, exchange)
        return answer

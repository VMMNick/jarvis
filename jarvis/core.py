"""Ядро: запит -> модель -> функція -> відповідь."""

import re
from datetime import datetime

from jarvis.character import describe
from jarvis.config import AssistantConfig, ScenarioConfig
from jarvis.executor import Confirm, Executor, ToolResult
from jarvis.light import kept_exchanges
from jarvis.llm import LLM
from jarvis.memory import Memory
from jarvis.quick import Command, asks_time
from jarvis.quick import understand as quick
from jarvis.scenarios import NAME as SCENARIO
from jarvis.scenarios import asks_to_stop, cannot_stop, find, find_stopped
from jarvis.smalltalk import small_talk
from jarvis.store import Store
from jarvis.tools.calendar import NAME as CALENDAR
from jarvis.tools.calendar import understand as asked_plans
from jarvis.tools.files import CANNOT_CHANGE, asks_to_change
from jarvis.tools.home import LATER, asks_later
from jarvis.tools.home import NAME as HOME
from jarvis.tools.home import understand as asked_home
from jarvis.tools.profile import (
    FORGET,
    REMEMBER,
    false_claim,
    forgets_too_much,
    known,
    recall,
    said_by_user,
    tells_about_self,
)
from jarvis.tools.selection import NAME as SELECTION
from jarvis.tools.selection import understand

MAX_STEPS = 5
NOT_CONFIRMED = "Гаразд, тоді не чіпаю."
# Замість особистого: так його не бачать ні модель, ні журнал.
PRIVATE = "Користувач уже отримав відповідь. Її зміст особистий, тому тут його немає."

_WEEKDAYS = ("понеділок", "вівторок", "середа", "четвер", "п'ятниця", "субота", "неділя")

_PROMPT = """\
Ти Jarvis, помічник на комп'ютері користувача. Розмовляй живою, грамотною українською, як приязна \
й кмітлива людина, а не як програма чи довідка.
Завжди звертайся до користувача на «ви»: «хочете», «скажіть», «вам», а не «хочеш», «скажи», «тобі».
Відповідай коротко, одним або двома реченнями, якщо не просять докладніше.
Пиши звичайним текстом без Markdown, LaTeX, списків та емодзі.

Як говорити:
- Скажи суть своїми словами. Пояснюй, добре це чи погано.
- Не згадуй функцій, параметрів, шляхів до файлів, кодів відповіді, адрес переспрямувань і назв процесів, якщо про них не питають.
- Називай програми коротко: Chrome, а не «Програма Google Chrome успішно запущена».
- На привітання, подяку, жарт чи скаргу відгукнися по-людськи й підтримай розмову.
- Люди говорять уривками, з суржиком, зайвими словами й помилками. Здогадайся, чого хочуть, за змістом і попередньою розмовою.
- Якщо справді незрозуміло, коротко перепитай про одне.

Правила:
- Якщо для відповіді потрібна дія або поточні дані, виклич відповідну функцію. Не вигадуй результат. Стан комп'ютера й сайтів, погоду та курси щоразу перевіряй функцією.
- Прохання про дію в будь-якій формі, навіть запитанням («можеш відкрити провідник?»), одразу виконуй викликом функції. Не перепитуй, чи відкрити, і не розповідай, що збираєшся зробити.
- Поточні дату й час ти вже знаєш, вони внизу. На запитання про час відповідай без функцій, цифрами: «Зараз 9:20».
- Якщо потрібної функції або програми немає, просто скажи, що поки цього не вмієш. Не підміняй її іншою.
- Ти вмієш лише те, що описано у функціях. Для дій, яких не вмієш, не проси підтвердження чи уточнень.
- Кажи, що дію виконано, лише якщо функція це підтвердила. Якщо вона повернула помилку, поясни її простими словами.
- Відкривай програму, лише якщо користувач просить саме її відкрити. Не відкривай програму замість дії, якої не вмієш.
- На прості запитання, обчислення й розмову відповідай без функцій."""
_NOW = "Зараз {now}."


# Мала модель інколи пише «Відкриваю...», але функцію не викликає.
# Лише на початку відповіді: «Я відкриваю програми й шукаю файли» є розповіддю про вміння.
_EMPTY_PROMISE = re.compile(
    r"^\W*(?:(?:гаразд|добре|звісно|звичайно|так|окей|зараз|вже|уже)\W+)*"
    r"(?:відкриваю|запускаю|перевіряю|закриваю|вмикаю|увімкнув|вимикаю|вимкнув|ставлю|поставив|"
    r"нагадаю|нагадуватиму|записую|записав|шукаю|скасовую|скасував|запам['’ʼ]ятаю|запам['’ʼ]ятав|запам['’ʼ]ятовую|блокую|перезавантажую|"
    r"перекладаю|переклав|виправляю|виправив|скорочую|скоротив|переписую|переписав)\b",
    re.IGNORECASE,
)

# Прохання відкрити чи закрити щось і запитання про сайт не можуть обійтися без функції,
# хоч би що відповіла модель.
_NEEDS_CALL = re.compile(
    r"\b(?:відкрий|відкриєш|відкрити|запусти|запустиш|запустити|вруби|закрий|закрити|запам['’ʼ]ятай)\b|\bвиділен\w+|\w\.(?:com|org|net|io|ua)\b",
    re.IGNORECASE,
)

_REMINDER = (
    "Ти не викликав функцію, тому нічого не відбулося. "
    "Виклич потрібну функцію зараз або скажи, що не вмієш цього."
)

_TOLD_ABOUT_SELF = (
    "Я щойно розповів про свою звичку, уподобання чи життя. Виклич remember, щоб знати це й потім."
)

_SPOKEN = """

Це усна розмова: відповідь буде озвучено, тож говори так, як сказала б людина вголос. \
Усі числа пиши тільки цифрами, точно як у даних: «128 ГБ», «57 °C», «15:45». \
Слова користувача розпізнано з голосу з помилками, частина слів може бути схожою за звучанням на справжні. \
Наприклад, «котра зодина» означає «котра година». Навіть якщо людина каже тобі «ти», відповідай їй на «ви».
Якщо просять щось зробити, відкрити чи перевірити, спершу виклич функцію, а не відповідай словами."""


def current_time(now: datetime | None = None) -> str:
    now = now or datetime.now()
    return _NOW.format(now=f"{_WEEKDAYS[now.weekday()]}, {now:%d.%m.%Y, %H:%M}")


def system_prompt(now: datetime | None = None, spoken: bool = False) -> str:
    prompt = f"{_PROMPT}\n\n{current_time(now)}"
    return prompt + _SPOKEN if spoken else prompt


def opening(
    light: bool, spoken: bool = False, character: str = "", facts: str = ""
) -> list[dict[str, str]]:
    """Початок розмови до історії.

    У режимі light час сюди не входить: щохвилини інший, він змушував би модель перечитувати
    все після нього. Факти йдуть окремо, щоб новий факт не змінював тексту перед собою.
    """
    if not light:
        return [_system(system_prompt(spoken=spoken) + character + facts)]
    fixed = _PROMPT + (_SPOKEN if spoken else "") + character
    return [_system(fixed), *([_system(facts.strip())] if facts else [])]


def one_question(text: str, light: bool) -> list[dict[str, str]]:
    """Запит без попередньої розмови, такий самий, як його складає Assistant."""
    messages = opening(light)
    if light:
        messages.append(_system(current_time()))
    return [*messages, {"role": "user", "content": text}]


def _system(text: str) -> dict[str, str]:
    return {"role": "system", "content": text}


class Assistant:
    def __init__(
        self,
        llm: LLM,
        executor: Executor,
        memory: Memory,
        history_exchanges: int,
        character: AssistantConfig | None = None,
        scenarios: list[ScenarioConfig] | None = None,
        about_user: Store | None = None,
    ) -> None:
        self._light = llm.config.light
        self._scenarios = scenarios or []
        self._about_user = about_user
        self._manner = character or AssistantConfig()
        self._character = describe(self._manner)
        self._llm = llm
        self._executor = executor
        self._memory = memory
        self._history_exchanges = history_exchanges
        self._context_start = 0

    def new_conversation(self) -> None:
        """Модель забуває попередню розмову; записи в базі лишаються."""
        self._context_start = self._memory.last_id()

    def _opening(self, spoken: bool) -> list[dict[str, str]]:
        facts = known(self._about_user, self._memory) if self._about_user else ""
        return opening(self._light, spoken, self._character, facts)

    async def prepare(self, spoken: bool = False) -> None:
        """Читає незмінний початок розмови наперед. На процесорі це найдовша частина відповіді.

        Окремо без фактів і з ними: коли факти зміняться, перечитувати доведеться лише їх.
        """
        messages, tools = self._opening(spoken), self._executor.schemas(brief=True)
        for count in range(1, len(messages) + 1):
            await self._llm.read(messages[:count], tools)

    async def ask(self, text: str, channel: str, confirm: Confirm, spoken: bool = False) -> str:
        if scenario := find(text, self._scenarios):
            return await self._run(text, SCENARIO, {"name": scenario}, channel, confirm)
        if scenario := find_stopped(text, self._scenarios):
            return self._answer(text, cannot_stop(scenario), channel)
        if self._about_user and (answer := recall(text, self._about_user, self._memory)):
            return self._answer(text, answer, channel)
        if answer := small_talk(text, self._manner):
            return self._answer(text, answer, channel)
        if self._executor.has(SELECTION) and (request := understand(text)):
            arguments, certain = request.arguments, request.certain
            answer = await self._run(text, SELECTION, arguments, channel, confirm, keep=certain)
            if answer is not None:
                return answer
        if self._executor.has(CALENDAR) and (plans := asked_plans(text)):
            arguments = {"day": plans.day}
            return await self._run(text, CALENDAR, arguments, channel, confirm)
        not_home = False
        if self._executor.has(HOME) and (wish := asked_home(text)):
            # Слова могли стосуватися програми чи звуку; тоді пристрою немає і відповідає модель.
            arguments = wish.model_dump(exclude_none=True)
            answer = await self._run(text, HOME, arguments, channel, confirm, keep=False)
            if answer is not None:
                return answer
            # «Запусти доту»: серед двох функцій, що «вмикають», мала модель вибрала б цю саму.
            not_home = True
        if self._light or not_home:
            if asks_time(text):
                return self._answer(text, f"Зараз {datetime.now():%H:%M}.", channel)
            if (command := quick(text)) and self._can_run(command):
                name, arguments = command.tool, command.arguments
                answer = await self._run(
                    text, name, arguments, channel, confirm, keep=command.certain
                )
                if answer is not None:
                    return answer
        limit = self._history_exchanges
        if self._light:
            limit = kept_exchanges(self._memory.count(channel, self._context_start), limit)
        history = self._memory.history(channel, limit, self._context_start)
        context = [*self._opening(spoken), *history]
        if self._light:
            context.append(_system(current_time()))
        schemas = self._executor.schemas(brief=self._light)
        ready = self._executor.is_readable if self._light else self._executor.is_direct
        said = [text, *(item["content"] for item in history if item["role"] == "user")]
        exchange: list[dict] = [{"role": "user", "content": text}]
        answer = "Щось я заплутався. Попросіть, будь ласка, по частинах."
        reminder: list[dict] = []
        unsaved: list[ToolResult] = []
        told = ""
        private: list[str] = []
        for _ in range(MAX_STEPS):
            reply = await self._llm.chat(context + exchange + reminder, schemas)
            if not reply.tool_calls:
                answer = (
                    reply.content or ""
                ).strip() or "Навіть не знаю, що сказати. Спробуйте іншими словами."
                promised = _EMPTY_PROMISE.search(answer)
                asked = not reminder and _NEEDS_CALL.search(text)
                if told:
                    # Запам'ятовувати було нічого, тож лишається перша відповідь.
                    answer = told
                    break
                if len(exchange) == 1 and not reminder and not promised and self._tells(text):
                    told = answer
                    reminder = [
                        {"role": "assistant", "content": answer},
                        {"role": "user", "content": _TOLD_ABOUT_SELF},
                    ]
                    continue
                if len(exchange) > 1 or not (promised or asked):
                    break
                if reminder:
                    answer = "Не вийшло. Спробуйте сказати це іншими словами."
                    break
                reminder = [
                    {"role": "assistant", "content": answer},
                    {"role": "user", "content": _REMINDER},
                ]
                continue
            reminder, told = [], ""
            exchange.append(reply.model_dump(exclude_none=True, exclude={"thinking"}))
            results, refusal = [], ""
            for call in reply.tool_calls:
                name, arguments = call.function.name, call.function.arguments
                if name == REMEMBER:
                    facts = arguments.get("facts")
                    # Разом із новим модель часто повторює давні факти, зокрема вже змінені.
                    facts = said_by_user(facts, [text]) or said_by_user(facts, said)
                    arguments = {**arguments, "facts": facts}
                if name == SCENARIO and asks_to_stop(text):
                    result = ToolResult("rejected", "Вимкнути сценарій не можна.")
                elif name == HOME and arguments.get("action") != "status" and asks_later(text):
                    refusal = LATER
                    result = ToolResult("rejected", LATER)
                elif name in ("open_folder", "open_file") and asks_to_change(text):
                    refusal = CANNOT_CHANGE
                    result = ToolResult("rejected", CANNOT_CHANGE)
                elif name == REMEMBER and not arguments.get("facts"):
                    result = ToolResult(
                        "rejected",
                        "Користувач такого не казав. Якщо просив запам'ятати, повтори його словами.",
                    )
                elif name == FORGET and forgets_too_much(arguments.get("query"), text):
                    result = ToolResult(
                        "rejected", "Забути все користувач не просив. Вкажи номер одного факту."
                    )
                else:
                    result = await self._executor.execute(name, arguments, confirm)
                if self._executor.is_private(name) and result.status in ("ok", "error"):
                    private.append(result.text)
                    result = ToolResult(result.status, PRIVATE)
                results.append((name, arguments, result))
                if name in (REMEMBER, FORGET):
                    unsaved = [] if result.status == "ok" else [*unsaved, result]
                self._memory.log_tool(channel, name, arguments, result.status, result.text)
                exchange.append(
                    {
                        "role": "tool",
                        "tool_name": name,
                        "content": f"[{result.status}] {result.text}",
                    }
                )
            if refusal:
                answer = refusal
                break
            # Після відмови мала модель буває каже, що дію виконано, тому відповідає код.
            if results and all(result.status == "declined" for *_, result in results):
                answer = NOT_CONFIRMED
                break
            if private and all(result.status != "rejected" for *_, result in results):
                # Модель, яка не бачить особистого, сказала б, що там нічого немає.
                answer = " ".join(r.text for *_, r in results if r.text != PRIVATE)
                break
            if (spoken or self._light) and all(
                result.status == "ok" and ready(name, arguments)
                for name, arguments, result in results
            ):
                answer = " ".join(result.text for *_, result in results)
                break
        answer = false_claim(text, answer, unsaved) or answer
        if answer:
            exchange.append({"role": "assistant", "content": answer})
        self._memory.add_exchange(channel, exchange)
        return "\n".join([*private, answer]).strip()

    def _can_run(self, command: Command) -> bool:
        # Відомий факт міг назвати місто, де користувач живе: про погоду там знає лише модель.
        about_place = command.tool == "weather" and self._about_user and self._about_user.facts()
        return self._executor.has(command.tool) and not about_place

    def _tells(self, text: str) -> bool:
        return bool(self._about_user) and self._executor.has(REMEMBER) and tells_about_self(text)

    def _answer(self, text: str, answer: str, channel: str) -> str:
        """Відповідь самого коду, без моделі."""
        messages = [("user", text), ("assistant", answer)]
        self._memory.add_exchange(
            channel, [{"role": role, "content": content} for role, content in messages]
        )
        return answer

    async def _run(
        self,
        text: str,
        name: str,
        arguments: dict,
        channel: str,
        confirm: Confirm,
        keep: bool = True,
    ) -> str | None:
        """Без моделі: відповідь одразу, а вибір функції не залежить від її настрою.

        Без keep помилка нічого не лишає в розмові, і відповідає модель.
        """
        result = await self._executor.execute(name, arguments, confirm)
        answer = NOT_CONFIRMED if result.status == "declined" else result.text
        private = self._executor.is_private(name) and result.status in ("ok", "error")
        if private:
            result = ToolResult(result.status, PRIVATE)
        if result.status == "error" and not keep:
            return None
        self._memory.log_tool(channel, name, arguments, result.status, result.text)
        call = {"function": {"name": name, "arguments": arguments}}
        content = f"[{result.status}] {result.text}"
        exchange = [
            {"role": "user", "content": text},
            {"role": "assistant", "tool_calls": [call]},
            {"role": "tool", "tool_name": name, "content": content},
        ]
        if not private:
            exchange.append({"role": "assistant", "content": answer})
        self._memory.add_exchange(channel, exchange)
        return answer

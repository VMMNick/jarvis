"""Ядро: запит -> модель -> функція -> відповідь."""

import re
from datetime import datetime

from jarvis.character import describe
from jarvis.config import AssistantConfig, ScenarioConfig
from jarvis.executor import Confirm, Executor, ToolResult
from jarvis.light import kept_exchanges
from jarvis.llm import LLM
from jarvis.memory import Memory
from jarvis.quick import asks_time
from jarvis.quick import understand as quick
from jarvis.scenarios import NAME as SCENARIO
from jarvis.scenarios import asks_to_stop, cannot_stop, find, find_stopped
from jarvis.tools.calendar import NAME as CALENDAR
from jarvis.tools.calendar import understand as asked_plans

MAX_STEPS = 5
NOT_CONFIRMED = "Без вашого підтвердження нічого не роблю."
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
    r"нагадаю|нагадуватиму|записую|записав|шукаю|скасовую|скасував|блокую|перезавантажую)\b",
    re.IGNORECASE,
)

# Прохання відкрити чи закрити щось і запитання про сайт не можуть обійтися без функції,
# хоч би що відповіла модель.
_NEEDS_CALL = re.compile(
    r"\b(?:відкрий|відкриєш|відкрити|запусти|запустиш|запустити|вруби|закрий|закрити)\b|\w\.(?:com|org|net|io|ua)\b",
    re.IGNORECASE,
)

_REMINDER = (
    "Ти не викликав функцію, тому нічого не відбулося. "
    "Виклич потрібну функцію зараз або скажи, що не вмієш цього."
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


def opening(light: bool, spoken: bool = False, character: str = "") -> list[dict[str, str]]:
    """Початок розмови до історії.

    У режимі light час сюди не входить: щохвилини інший, він змушував би модель перечитувати
    все після нього.
    """
    if not light:
        return [_system(system_prompt(spoken=spoken) + character)]
    return [_system(_PROMPT + (_SPOKEN if spoken else "") + character)]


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
    ) -> None:
        self._light = llm.config.light
        self._scenarios = scenarios or []
        self._character = describe(character or AssistantConfig())
        self._llm = llm
        self._executor = executor
        self._memory = memory
        self._history_exchanges = history_exchanges
        self._context_start = 0

    def new_conversation(self) -> None:
        """Модель забуває попередню розмову; записи в базі лишаються."""
        self._context_start = self._memory.last_id()

    async def prepare(self, spoken: bool = False) -> None:
        """Читає незмінний початок розмови наперед. На процесорі це найдовша частина відповіді."""
        messages = opening(self._light, spoken, self._character)
        await self._llm.read(messages, self._executor.schemas(brief=self._light))

    async def ask(self, text: str, channel: str, confirm: Confirm, spoken: bool = False) -> str:
        if scenario := find(text, self._scenarios):
            return await self._run(text, SCENARIO, {"name": scenario}, channel, confirm)
        if scenario := find_stopped(text, self._scenarios):
            return self._answer(text, cannot_stop(scenario), channel)
        if self._executor.has(CALENDAR) and (plans := asked_plans(text)):
            arguments = {"day": plans.day}
            return await self._run(text, CALENDAR, arguments, channel, confirm)
        if self._light:
            if asks_time(text):
                return self._answer(text, f"Зараз {datetime.now():%H:%M}.", channel)
            if (command := quick(text)) and self._executor.has(command.tool):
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
        context = [*opening(self._light, spoken, self._character), *history]
        if self._light:
            context.append(_system(current_time()))
        schemas = self._executor.schemas(brief=self._light)
        ready = self._executor.is_readable if self._light else self._executor.is_direct
        exchange: list[dict] = [{"role": "user", "content": text}]
        answer = "Не вдалося завершити запит: модель викликала забагато функцій поспіль."
        reminder: list[dict] = []
        private: list[str] = []
        for _ in range(MAX_STEPS):
            reply = await self._llm.chat(context + exchange + reminder, schemas)
            if not reply.tool_calls:
                answer = (reply.content or "").strip() or "Модель повернула порожню відповідь."
                promised = _EMPTY_PROMISE.search(answer)
                asked = not reminder and _NEEDS_CALL.search(text)
                if len(exchange) > 1 or not (promised or asked):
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
                if name == SCENARIO and asks_to_stop(text):
                    result = ToolResult("rejected", "Вимкнути сценарій не можна.")
                else:
                    result = await self._executor.execute(name, arguments, confirm)
                if self._executor.is_private(name) and result.status in ("ok", "error"):
                    private.append(result.text)
                    result = ToolResult(result.status, PRIVATE)
                results.append((name, arguments, result))
                self._memory.log_tool(channel, name, arguments, result.status, result.text)
                exchange.append(
                    {
                        "role": "tool",
                        "tool_name": name,
                        "content": f"[{result.status}] {result.text}",
                    }
                )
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
        if answer:
            exchange.append({"role": "assistant", "content": answer})
        self._memory.add_exchange(channel, exchange)
        return "\n".join([*private, answer]).strip()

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
        self._memory.log_tool(channel, name, arguments, result.status, result.text)
        if result.status == "error" and not keep:
            return None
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

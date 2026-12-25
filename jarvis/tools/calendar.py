"""Події з календарів за їхніми таємними адресами iCal. Лише читання: такі адреси іншого не вміють."""

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field

from jarvis import vault
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.text import mentions, plural

NAME = "calendar"
NOT_CONNECTED = (
    "Календар ще не підключено. Це можна зробити в налаштуваннях, на сторінці «Календар і пошта»."
)
MAX_BYTES = 30_000_000
# Стільки подій ще зручно слухати.
_SHOWN = 8
_AHEAD = timedelta(days=366)

_DAYS = ("понеділок", "вівторок", "середа", "четвер", "п'ятниця", "субота", "неділя")
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS = (
    "січня лютого березня квітня травня червня липня серпня вересня жовтня листопада грудня"
).split()


@dataclass(frozen=True)
class Event:
    start: datetime
    end: datetime
    title: str
    place: str = ""
    # Подія на цілий день; тоді end вже наступного дня.
    whole_day: bool = False


def clean_address(text: str) -> str:
    """Адреса, готова до завантаження, або ToolError з поясненням, чого бракує."""
    address = re.sub(r"^webcals?://", "https://", text.strip(), flags=re.IGNORECASE)
    parts = urlsplit(address)
    if parts.scheme != "https" or not parts.hostname:
        raise ToolError("Вставте повну адресу, яка починається з https://")
    if parts.hostname.endswith("google.com") and not parts.path.endswith(".ics"):
        raise ToolError(
            "Це адреса сторінки, а не календаря. Потрібна «Таємна адреса у форматі iCal»: "
            "вона закінчується на .ics."
        )
    return address


class Calendars:
    """Завантажує календарі заново для кожного запитання."""

    def __init__(self, timeout: float, transport: httpx.AsyncBaseTransport | None = None):
        self._timeout, self._transport = timeout, transport

    async def _download(self, address: str) -> bytes:
        async def only_https(request: httpx.Request) -> None:
            if request.url.scheme != "https":
                raise ToolError("Календар переспрямував на незахищену адресу.")

        # Адреса таємна, тож помилки httpx, у яких вона є, далі не передаємо.
        try:
            async with (
                httpx.AsyncClient(
                    timeout=self._timeout,
                    trust_env=False,
                    transport=self._transport,
                    follow_redirects=True,
                    event_hooks={"request": [only_https]},
                    headers={"User-Agent": "desktop-assistant/1.0"},
                ) as client,
                client.stream("GET", address) as response,
            ):
                if response.status_code in (401, 403, 404, 410):
                    raise ToolError("Адреса календаря не діє. Скопіюйте її ще раз.")
                if response.status_code != 200:
                    raise ToolError("Календар не відповів. Спробуйте пізніше.")
                data = bytearray()
                async for part in response.aiter_bytes():
                    data += part
                    if len(data) > MAX_BYTES:
                        raise ToolError("Календар завеликий.")
        except httpx.HTTPError:
            raise ToolError("Календар не відповів. Перевірте інтернет.") from None
        return bytes(data)

    async def name(self, address: str) -> str:
        """Назва календаря; так вікно налаштувань перевіряє адресу."""
        data = await self._download(address)
        calendar = await asyncio.to_thread(_parse, data)
        return str(calendar.get("X-WR-CALNAME") or urlsplit(address).hostname)

    async def events(self, address: str, start: datetime, end: datetime) -> list[Event]:
        data = await self._download(address)
        return await asyncio.to_thread(lambda: _between(_parse(data), start, end))


def _parse(data: bytes) -> Any:
    from icalendar import Calendar

    if b"BEGIN:VCALENDAR" not in data[:2000]:
        raise ToolError("За цією адресою немає календаря. Потрібна адреса у форматі iCal.")
    try:
        return Calendar.from_ical(data)
    except (ValueError, IndexError, KeyError) as error:
        raise ToolError("Не вдалося прочитати календар: файл пошкоджений.") from error


def _between(calendar: Any, start: datetime, end: datetime) -> list[Event]:
    """Події, які хоч частково потрапляють між start і end, разом із повторюваними."""
    import recurring_ical_events

    found = recurring_ical_events.of(calendar, skip_bad_series=True).between(start, end)
    events = {_event(item) for item in found if str(item.get("STATUS", "")) != "CANCELLED"}
    return sorted(
        (event for event in events if _within(event, start, end)),
        key=lambda event: (event.start, not event.whole_day, event.title),
    )


def _within(event: Event, start: datetime, end: datetime) -> bool:
    """Подія, що закінчилася рівно опівночі, до наступного дня вже не належить."""
    return event.start < end and (event.end > start or event.start >= start)


def _event(item: Any) -> Event:
    start, end = item.start, item.end
    return Event(
        _local(start),
        _local(end),
        " ".join(str(item.get("SUMMARY") or "без назви").split())[:150],
        " ".join(str(item.get("LOCATION") or "").split())[:150],
        not isinstance(start, datetime),
    )


def _local(moment: date) -> datetime:
    """Час цього ПК із поясом; подія на цілий день починається опівночі."""
    if not isinstance(moment, datetime):
        moment = datetime.combine(moment, time())
    return moment.astimezone()


class CalendarArgs(ToolArgs):
    day: Literal["today", "tomorrow", "week", "weekend", "next", *_WEEKDAYS] = Field(
        "today", description="next: найближча подія"
    )
    date: str | None = Field(
        None, pattern=r"^\d{4}-\d{2}-\d{2}$", description="Коли назвали число: 2026-05-31"
    )
    query: str | None = Field(
        None, max_length=100, description="Назва події, якщо питають про конкретну"
    )


# «Що в мене сьогодні?» не містить слова «календар», і мала модель відповідає погодою.
_DAY_NAMES = {
    r"сьогодні": "today",
    r"завтра": "tomorrow",
    r"(?:(?:цей|цьому|найближчий)\s+)?тиж(?:день|ні)": "week",
    r"(?:ці\s+|цих\s+)?вихідн(?:і|их)": "weekend",
    r"понеділок": "monday",
    r"вівторок": "tuesday",
    r"середу": "wednesday",
    r"четвер": "thursday",
    r"п['’ʼ]?ятницю": "friday",
    r"суботу": "saturday",
    r"неділю": "sunday",
}
_ASKED = re.compile(
    r"\W*(?:(?:джарвіс|а|ну|слухай|скажи|підкажи|нагадай)\W+)*"
    r"(?:що\s+(?:(?:там|ще)\s+)?[ву]\s+мене(?:\s+(?:там|ще|є|заплановано|запланованого|за плани))*"
    r"|(?:які|яка|який)\s+(?:[ву]\s+мене\s+)?(?:є\s+)?(?:плани|події|зустрічі|розклад)"
    r"|(?:чи\s+)?я\s+(?:вільн(?:ий|а)|зайнят(?:ий|а)))"
    rf"\s+(?:(?:на|в|у)\s+)?(?P<day>{'|'.join(_DAY_NAMES)})\W*",
    re.IGNORECASE,
)


_NEXT = re.compile(
    r"\W*(?:(?:джарвіс|а|ну|слухай|скажи|підкажи|нагадай)\W+)*"
    r"(?:коли|яка|що\s+за)\s+(?:[ву]\s+мене\s+)?(?:наступна|найближча)\s+(?:зустріч|подія)"
    r"(?:\s+[ву]\s+мене)?\W*",
    re.IGNORECASE,
)


def understand(text: str) -> CalendarArgs | None:
    """Просте запитання про плани на день, яке не потребує моделі."""
    if _NEXT.fullmatch(text):
        return CalendarArgs(day="next")
    if not (found := _ASKED.fullmatch(text)):
        return None
    for name, day in _DAY_NAMES.items():
        if re.fullmatch(name, found["day"], re.IGNORECASE):
            return CalendarArgs(day=day)
    return None


def period(args: CalendarArgs, now: datetime) -> tuple[datetime, datetime]:
    today = now.date()
    if args.date:
        try:
            first = date.fromisoformat(args.date)
            # У грудні про «5 січня» модель інколи питає в минулому році.
            if (today - first).days > 180:
                first = first.replace(year=today.year)
                if first < today:
                    first = first.replace(year=today.year + 1)
        except ValueError as error:
            raise ToolError("Такої дати не існує.") from error
        days = 1
    elif args.query or args.day == "next":
        return now, now + _AHEAD
    elif args.day == "week":
        first, days = today, 7
    elif args.day == "weekend":
        first = today + timedelta(days=max(0, 5 - today.weekday()))
        days = 7 - first.weekday()
    else:
        first, days = today + timedelta(days=args.day == "tomorrow"), 1
        if args.day in _WEEKDAYS:
            first += timedelta(days=(_WEEKDAYS.index(args.day) - today.weekday()) % 7)
    return _midnight(first), _midnight(first + timedelta(days=days))


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time()).astimezone()


def _day(day: date, today: date) -> str:
    name = {0: "сьогодні", 1: "завтра"}.get((day - today).days)
    return name or f"{_DAYS[day.weekday()]}, {day.day} {_MONTHS[day.month - 1]}"


def _when(event: Event, day: date) -> str:
    """Час події в межах дня day: багатоденна не починається щодня заново."""
    if event.whole_day:
        return "весь день"
    if event.start.date() < day:
        return "триває" if event.end.date() > day else f"до {event.end:%H:%M}"
    return f"о {event.start:%H:%M}"


def _list(events: list[Event], day: date) -> str:
    lines = [f"{_when(event, day)} {event.title}" for event in events[:_SHOWN]]
    if len(events) > _SHOWN:
        lines.append(f"і ще {len(events) - _SHOWN}")
    return "; ".join(lines)


def describe(args: CalendarArgs, events: list[Event], start: datetime, end: datetime) -> str:
    """Готова відповідь; start для сьогодні вже дорівнює поточному часу."""
    today = datetime.now().date()
    if args.query or args.day == "next" and not args.date:
        return _nearest(args.query, events, today)
    first, days = start.date(), round((end - _midnight(start.date())) / timedelta(days=1))
    if days == 1:
        name = _day(first, today)
        name = name[0].upper() + name[1:]
        if not events:
            more = " більше" if first == today and datetime.now().hour >= 12 else ""
            colon = "" if first <= today + timedelta(days=1) else ":"
            return f"{name}{more}{colon} нічого не заплановано."
        count = len(events)
        return f"{name} {count} {plural(count, 'подія', 'події', 'подій')}: {_list(events, first)}."
    lines = []
    for number in range(days):
        day = first + timedelta(days=number)
        limits = _midnight(day), _midnight(day + timedelta(days=1))
        chosen = [event for event in events if _within(event, *limits)]
        if chosen:
            name = _day(day, today)
            lines.append(f"{name[0].upper()}{name[1:]}: {_list(chosen, day)}.")
    if not lines:
        return ("На вихідних" if args.day == "weekend" else "На найближчі 7 днів") + (
            " нічого не заплановано."
        )
    return "\n".join(lines)


def _nearest(query: str | None, events: list[Event], today: date) -> str:
    # Те, що вже триває, не є наступним; про названу подію цікаво й це.
    if query:
        events = [event for event in events if mentions(query, event.title)]
        if not events:
            return f"Подій зі словом «{query}» на найближчий рік не знайдено."
    else:
        now = datetime.now().astimezone()
        events = [event for event in events if event.start > now and not event.whole_day]
        if not events:
            return "Попереду нічого не заплановано."
    event = events[0]
    day = _day(event.start.date(), today)
    place = f". Місце: {event.place}" if event.place and "://" not in event.place else ""
    if event.start.date() < today:
        return f"{event.title}: уже триває{place}."
    return f"{event.title}: {day}, {_when(event, event.start.date())}{place}."


def calendar_tool(calendars: Calendars, read: Callable[[str], Any] = vault.read) -> Tool:
    async def run(args: CalendarArgs) -> str:
        try:
            known = await asyncio.to_thread(read, vault.CALENDARS)
        except vault.VaultError as error:
            raise ToolError(str(error)) from error
        if not known:
            raise ToolError(NOT_CONNECTED)
        now = datetime.now().astimezone()
        start, end = period(args, now)
        if start <= now < end:
            start = now
        results = await asyncio.gather(
            *(calendars.events(item["address"], start, end) for item in known),
            return_exceptions=True,
        )
        failed = []
        events: set[Event] = set()
        for item, result in zip(known, results, strict=True):
            if isinstance(result, ToolError):
                failed.append((item["name"], result))
            elif isinstance(result, BaseException):
                raise result
            else:
                events.update(result)
        if len(failed) == len(known):
            raise failed[0][1]
        ordered = sorted(events, key=lambda event: (event.start, not event.whole_day, event.title))
        answer = describe(args, ordered, start, end)
        if failed:
            names = ", ".join(f"«{name}»" for name, _ in failed)
            answer += f" Не вдалося прочитати календар {names}, тому це не все."
        return answer

    return Tool(
        name=NAME,
        title="Календар",
        description="Календар користувача: плани, події, зустрічі, чи вільний.",
        args=CalendarArgs,
        run=run,
        private=True,
    )

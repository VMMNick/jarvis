"""Погода, курси валют і довідка з Вікіпедії. Безкоштовні сервіси без ключів."""

from datetime import date
from typing import Any, Literal

import httpx
from pydantic import Field

from jarvis.config import WeatherConfig, WebConfig
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.text import number, plural

_GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST = "https://api.open-meteo.com/v1/forecast"
_RATES = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json"
_WIKIPEDIA = "https://uk.wikipedia.org/w/api.php"


class Fetcher:
    """GET-запити до сервісів, адреси яких записано в цьому файлі."""

    def __init__(self, config: WebConfig, transport: httpx.AsyncBaseTransport | None = None):
        self._timeout, self._transport = config.timeout_seconds, transport

    async def __call__(self, url: str, **params: Any) -> Any:
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                trust_env=False,
                transport=self._transport,
                headers={"User-Agent": "desktop-assistant/1.0"},
            ) as client:
                response = await client.get(url, params=params or None)
                response.raise_for_status()
                return response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise ToolError("Сервіс не відповів. Перевірте інтернет і спробуйте ще раз.") from error


_SKY = {
    0: "ясно", 1: "переважно ясно", 2: "мінлива хмарність", 3: "хмарно", 45: "туман",
    48: "туман з памороззю", 51: "легка мряка", 53: "мряка", 55: "сильна мряка",
    56: "крижана мряка", 57: "крижана мряка", 61: "невеликий дощ", 63: "дощ", 65: "сильний дощ",
    66: "крижаний дощ", 67: "крижаний дощ", 71: "невеликий сніг", 73: "сніг", 75: "сильний сніг",
    77: "сніжна крупа", 80: "короткочасний дощ", 81: "злива", 82: "сильна злива",
    85: "короткочасний сніг", 86: "сильний снігопад", 95: "гроза", 96: "гроза з градом",
    99: "гроза з градом",
}  # fmt: skip
_DAYS = ("понеділок", "вівторок", "середа", "четвер", "п'ятниця", "субота", "неділя")


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


class WeatherArgs(ToolArgs):
    city: str | None = Field(
        None,
        max_length=100,
        description="Місто в називному відмінку, лише якщо користувач його назвав",
    )
    day: Literal["today", "tomorrow", "week", *_WEEKDAYS] = Field(
        "today",
        description="today: зараз і сьогодні, tomorrow: завтра, week: увесь тиждень, "
        "або названий день тижня",
    )


def weather_tool(config: WeatherConfig, fetch: Fetcher) -> Tool:
    async def run(args: WeatherArgs) -> str:
        city = args.city or config.city
        places = (await fetch(_GEOCODING, name=city, count=1, language="uk")).get("results")
        if not places:
            raise ToolError(f"Міста {city} не знайдено.")
        place = places[0]
        data = await fetch(
            _FORECAST,
            latitude=place["latitude"],
            longitude=place["longitude"],
            current="temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            daily="weather_code,temperature_2m_max,temperature_2m_min,"
            "precipitation_probability_max",
            wind_speed_unit="ms",
            timezone="auto",
            forecast_days=7,
        )
        return describe_weather(place["name"], data, args.day)

    return Tool(
        name="weather",
        title="Погода",
        description=f"Погода зараз і прогноз на сім днів. Без міста показує {config.city}.",
        args=WeatherArgs,
        run=run,
        readable=lambda args: args.day != "week",
    )


def describe_weather(place: str, data: dict[str, Any], when: str) -> str:
    daily = data["daily"]

    def forecast(index: int) -> str:
        chance = daily["precipitation_probability_max"][index]
        rain = f", імовірність опадів {chance}%" if chance is not None else ""
        return (
            f"{_sky(daily['weather_code'][index])}, "
            f"від {daily['temperature_2m_min'][index]:.0f} "
            f"до {daily['temperature_2m_max'][index]:.0f} °C{rain}"
        )

    dates = [date.fromisoformat(text) for text in daily["time"]]
    if when == "week":
        lines = [
            f"{_DAYS[item.weekday()]} {item:%d.%m}: {forecast(index)}"
            for index, item in enumerate(dates)
        ]
        return f"{place}:\n" + "\n".join(lines)
    if when == "tomorrow":
        return f"{place}, завтра: {forecast(1)}."
    if when in _WEEKDAYS:
        # Сім днів прогнозу містять кожен день тижня рівно один раз.
        index = [item.weekday() for item in dates].index(_WEEKDAYS.index(when))
        return f"{place}, {_DAYS[dates[index].weekday()]} {dates[index]:%d.%m}: {forecast(index)}."
    now = data["current"]
    return (
        f"{place}, зараз {now['temperature_2m']:.0f} °C, "
        f"відчувається як {now['apparent_temperature']:.0f} °C, {_sky(now['weather_code'])}, "
        f"вітер {now['wind_speed_10m']:.0f} м/с. Протягом дня: {forecast(0)}."
    )


def _sky(code: int | None) -> str:
    return _SKY.get(code, "без опису")


_CURRENCIES = {
    "UAH": ("гривня", "гривні", "гривень"),
    "USD": ("долар", "долари", "доларів"),
    "EUR": ("євро", "євро", "євро"),
    "PLN": ("злотий", "злоті", "злотих"),
    "GBP": ("фунт", "фунти", "фунтів"),
    "CHF": ("франк", "франки", "франків"),
}
# «44,82 долара»: дробові числа вимагають родового відмінка однини.
_PARTS = {"USD": "долара", "PLN": "злотого", "GBP": "фунта", "CHF": "франка"}


class CurrencyArgs(ToolArgs):
    amount: float = Field(1, gt=0, le=1e12, description="Сума")
    source: str = Field(
        pattern=r"^[A-Z]{3}$", description="Код валюти, з якої переводимо: USD, EUR, PLN, UAH"
    )
    target: str = Field("UAH", pattern=r"^[A-Z]{3}$", description="Код валюти, у яку переводимо")


def money(amount: float, code: str) -> str:
    amount = round(amount, 2)
    if code not in _CURRENCIES:
        return f"{number(amount)} {code}"
    one, few, many = _CURRENCIES[code]
    word = _PARTS.get(code, few) if amount != int(amount) else plural(amount, one, few, many)
    return f"{number(amount)} {word}"


def currency_tool(fetch: Fetcher) -> Tool:
    async def run(args: CurrencyArgs) -> str:
        rows = await fetch(_RATES)
        rates = {row["cc"]: row["rate"] for row in rows} | {"UAH": 1}
        for code in (args.source, args.target):
            if code not in rates:
                raise ToolError(f"Національний банк не дає курсу {code}.")
        result = args.amount * rates[args.source] / rates[args.target]
        return (
            f"{money(args.amount, args.source)} це {money(result, args.target)} "
            f"за курсом Національного банку на {rows[0]['exchangedate']}."
        )

    return Tool(
        name="currency",
        title="Курси валют",
        description="Офіційний курс валют НБУ й переведення суми з однієї валюти в іншу.",
        args=CurrencyArgs,
        run=run,
        readable=True,
    )


class WikipediaArgs(ToolArgs):
    topic: str = Field(min_length=1, max_length=200, description="Тема: людина, місце, поняття")


def wikipedia_tool(fetch: Fetcher) -> Tool:
    async def run(args: WikipediaArgs) -> str:
        data = await fetch(
            _WIKIPEDIA,
            action="query",
            generator="search",
            gsrsearch=args.topic,
            gsrlimit=1,
            prop="extracts",
            exintro=1,
            explaintext=1,
            exsentences=5,
            format="json",
            formatversion=2,
        )
        pages = data.get("query", {}).get("pages", [])
        if not pages or not pages[0].get("extract"):
            raise ToolError(f"У Вікіпедії немає статті про «{args.topic}».")
        page = pages[0]
        return f"Вікіпедія, стаття «{page['title']}»: {page['extract'][:1500]}"

    return Tool(
        name="wikipedia",
        title="Вікіпедія",
        description="Довідка з Вікіпедії: хто це, що це, коли й де сталося. "
        "Для фактів про людей, місця, події.",
        args=WikipediaArgs,
        run=run,
    )

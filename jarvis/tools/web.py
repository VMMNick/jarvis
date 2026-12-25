"""Відкриття, пошук і перевірка сайтів."""

import asyncio
import ipaddress
import socket
import time
import webbrowser
from typing import Literal
from urllib.parse import quote

import httpx
from pydantic import Field

from jarvis.config import WebConfig
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.text import similarity


class CheckUrlArgs(ToolArgs):
    url: str = Field(max_length=2000, description="Адреса сайту, наприклад https://example.com")


def check_url_tool(config: WebConfig, transport: httpx.AsyncBaseTransport | None = None) -> Tool:
    async def run(args: CheckUrlArgs) -> str:
        url = _parse(args.url)
        await _reject_local(url, config.allow_local)
        started = time.perf_counter()
        try:
            # Переспрямування не виконуємо: нова адреса не пройшла перевірку.
            # trust_env=False, щоб проксі із середовища не обходив перевірку адреси.
            async with (
                httpx.AsyncClient(
                    timeout=config.timeout_seconds,
                    follow_redirects=False,
                    trust_env=False,
                    transport=transport,
                ) as client,
                client.stream("GET", url) as response,
            ):
                elapsed = (time.perf_counter() - started) * 1000
        except httpx.TimeoutException:
            return f"{url} не відповів за {config.timeout_seconds:g} с."
        except httpx.HTTPError as error:
            return f"{url} недоступний: {type(error).__name__}."
        text = f"{url} відповів кодом {response.status_code} за {elapsed:.0f} мс. "
        text += _explain(response.status_code)
        if response.has_redirect_location:
            text += f" Переспрямовує на {response.headers['location'][:200]}."
        return text

    return Tool(
        name="check_url",
        title="Перевіряти сайти",
        description="Перевіряє (пінгує), чи працює сайт: код відповіді та час. Нічого не відкриває.",
        args=CheckUrlArgs,
        run=run,
    )


class OpenWebsiteArgs(ToolArgs):
    url: str = Field(max_length=2000, description="Адреса сайту, наприклад https://youtube.com")


def open_website_tool(config: WebConfig) -> Tool:
    async def run(args: OpenWebsiteArgs) -> str:
        url = _parse(args.url)
        await _reject_local(url, config.allow_local)
        return await open_site(str(url))

    return Tool(
        name="open_website",
        title="Відкривати сайти",
        description="Відкриває сайт у браузері: YouTube, Gmail, GitHub, Facebook та інші.",
        args=OpenWebsiteArgs,
        run=run,
        direct=True,
    )


# Лише для випадку, коли модель просить відкрити сайт як програму.
_SITES = {
    "YouTube": "https://www.youtube.com",
    "Ютуб": "https://www.youtube.com",
    "Gmail": "https://mail.google.com",
    "Google": "https://www.google.com",
    "Google Drive": "https://drive.google.com",
    "GitHub": "https://github.com",
    "Facebook": "https://www.facebook.com",
    "Instagram": "https://www.instagram.com",
    "TikTok": "https://www.tiktok.com",
    "Netflix": "https://www.netflix.com",
    "Telegram": "https://web.telegram.org",
    "ChatGPT": "https://chatgpt.com",
}


def known_site(name: str) -> str | None:
    return next((url for title, url in _SITES.items() if similarity(name, title) >= 0.9), None)


async def open_site(url: str) -> str:
    await _browse(url)
    return f"Відкриваю {httpx.URL(url).host.removeprefix('www.')}."


_SEARCH = {
    "google": ("https://www.google.com/search?q=", "Шукаю в інтернеті."),
    "youtube": ("https://www.youtube.com/results?search_query=", "Шукаю на ютубі."),
    "maps": ("https://www.google.com/maps/search/", "Шукаю на карті."),
    "images": ("https://www.google.com/search?udm=2&q=", "Шукаю зображення."),
}


class WebSearchArgs(ToolArgs):
    query: str = Field(min_length=1, max_length=300, description="Що шукати")
    place: Literal["google", "youtube", "maps", "images"] = Field(
        "google", description="youtube: музика й відео, maps: місця на карті, images: картинки"
    )


def web_search_tool() -> Tool:
    async def run(args: WebSearchArgs) -> str:
        address, answer = _SEARCH[args.place]
        await _browse(address + quote(args.query, safe=""))
        return answer

    return Tool(
        name="web_search",
        title="Шукати в інтернеті",
        description="Відкриває в браузері пошук: у Google, на YouTube, на карті чи серед картинок. "
        "Також коли просять увімкнути пісню або відео.",
        args=WebSearchArgs,
        run=run,
        direct=True,
    )


async def _browse(url: str) -> None:
    if not await asyncio.to_thread(webbrowser.open, url):
        raise ToolError("Не вдалося відкрити браузер.")


def _explain(status: int) -> str:
    if status >= 500:
        return "Сервер доступний, але на сайті помилка."
    if status == 404:
        return "Сервер працює, але такої сторінки немає."
    if status in (401, 403, 429):
        return (
            "Сервер працює, але відхилив автоматичну перевірку. У браузері сайт може відкриватися."
        )
    if status >= 400:
        return "Сервер працює, але не прийняв запит."
    return "Сайт працює."


def _parse(raw: str) -> httpx.URL:
    raw = raw.strip()
    if "://" not in raw:
        raw = f"https://{raw}"
    try:
        url = httpx.URL(raw)
    except httpx.InvalidURL as error:
        raise ToolError(f"Некоректна адреса: {raw}") from error
    if url.scheme not in ("http", "https") or not url.host:
        raise ToolError("Дозволені лише адреси http і https.")
    if url.userinfo:
        raise ToolError("Адреси з логіном і паролем заборонені.")
    return url


async def _reject_local(url: httpx.URL, allowed: list[str]) -> None:
    port = url.port or (443 if url.scheme == "https" else 80)
    if f"{url.host}:{port}" in allowed:
        return
    try:
        records = await asyncio.get_running_loop().getaddrinfo(
            url.host, port, type=socket.SOCK_STREAM
        )
    except (OSError, UnicodeError) as error:
        raise ToolError(f"Не вдалося знайти сайт {url.host}.") from error
    for record in records:
        address = ipaddress.ip_address(record[4][0].split("%")[0])
        if not address.is_global or address.is_multicast:
            raise ToolError(f"{url.host} веде в локальну мережу, такі адреси заблоковані.")

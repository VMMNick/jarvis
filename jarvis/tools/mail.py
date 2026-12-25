"""Нові листи через IMAP: лише від кого, тема й час.

Скринька відкривається тільки для читання, тож листи лишаються непрочитаними, а текст листів
Jarvis не завантажує.
"""

import asyncio
import imaplib
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any, Literal, Self

from pydantic import Field

from jarvis import vault
from jarvis.executor import Tool, ToolArgs, ToolError
from jarvis.text import mentions, plural

NAME = "mail"
NOT_CONNECTED = (
    "Пошту ще не підключено. Це можна зробити в налаштуваннях, на сторінці «Календар і пошта»."
)
DAYS = 7
SEARCH_DAYS = 30
TIMEOUT = 20
# Стільки листів зручно слухати й стільки найновіших переглядаємо.
_SHOWN = 5
_SCANNED = 300

_SERVERS = {
    "gmail.com": "imap.gmail.com",
    "googlemail.com": "imap.gmail.com",
    "ukr.net": "imap.ukr.net",
    "icloud.com": "imap.mail.me.com",
    "me.com": "imap.mail.me.com",
    "mac.com": "imap.mail.me.com",
}
_MICROSOFT = {"outlook.com", "hotmail.com", "live.com", "msn.com"}
_FIELDS = "FROM SUBJECT LIST-ID LIST-UNSUBSCRIBE PRECEDENCE AUTO-SUBMITTED"
_ROBOT = re.compile(
    r"no-?reply|do-?not-?reply|newsletter|mailer-daemon|notifications?@", re.IGNORECASE
)
_MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


@dataclass(frozen=True)
class Account:
    address: str
    password: str
    server: str


@dataclass(frozen=True)
class Letter:
    sender: str
    subject: str
    received: datetime
    unread: bool
    # Розсилка або автоматичний лист, а не лист від людини.
    bulk: bool


@dataclass(frozen=True)
class Inbox:
    """Листи від найновіших. important є лише в Gmail, який сам позначає важливі."""

    letters: list[Letter]
    important: list[Letter] | None = None


def account(address: str, password: str, server: str = "") -> Account:
    """Перевіряє введене й підбирає сервер за адресою."""
    address, server = address.strip(), server.strip()
    name, _, domain = address.rpartition("@")
    domain = domain.lower()
    if not name or "." not in domain or re.search(r"\s", address):
        raise ToolError("Введіть повну адресу пошти, наприклад name@gmail.com.")
    if not server and domain in _MICROSOFT:
        raise ToolError("Outlook і Hotmail не пускають програми за паролем, тому не підтримуються.")
    if server and not re.fullmatch(r"[\w-]+(\.[\w-]+)+", server):
        raise ToolError("Сервер IMAP має вигляд imap.example.com.")
    server = server or _SERVERS.get(domain, f"imap.{domain}")
    if server == "imap.gmail.com":
        # Google показує пароль чотирма групами з пробілами.
        password = re.sub(r"\s", "", password)
        if not re.fullmatch(r"[a-z]{16}", password):
            raise ToolError("Потрібен пароль програми з 16 літер, а не звичайний пароль від пошти.")
    if not password:
        raise ToolError("Введіть пароль програми.")
    return Account(address, password, server)


def _connect(who: Account) -> imaplib.IMAP4:
    return imaplib.IMAP4_SSL(
        who.server, 993, ssl_context=ssl.create_default_context(), timeout=TIMEOUT
    )


class Mailbox:
    def __init__(self, who: Account, connect: Callable[[Account], imaplib.IMAP4] = _connect):
        self._who, self._connect = who, connect
        self._imap: imaplib.IMAP4 | None = None

    def __enter__(self) -> Self:
        try:
            self._imap = self._connect(self._who)
        except (OSError, imaplib.IMAP4.error) as error:
            raise ToolError(
                f"Поштовий сервер {self._who.server} не відповів. Перевірте інтернет і адресу."
            ) from error
        try:
            self._imap.login(self._who.address, self._who.password)
            # EXAMINE: сервер не дасть нічого змінити.
            status, _ = self._imap.select("INBOX", readonly=True)
        except (imaplib.IMAP4.abort, OSError) as error:
            self.__exit__()
            raise ToolError("Зв'язок із поштою обірвався. Спробуйте ще раз.") from error
        except (imaplib.IMAP4.error, UnicodeError):
            self.__exit__()
            raise ToolError(
                "Пошта не прийняла адресу або пароль програми. Перевірте їх у налаштуваннях."
            ) from None
        if status != "OK":
            self.__exit__()
            raise ToolError("Не вдалося відкрити вхідні листи.")
        return self

    def __exit__(self, *_: object) -> None:
        try:
            self._imap.logout()
        except (OSError, imaplib.IMAP4.error):
            pass

    def read(self, days: int, unread: bool, now: datetime) -> Inbox:
        # Назва місяця має бути англійською за будь-якої мови Windows.
        first = now - timedelta(days=days)
        since = f"{first.day}-{_MONTHS[first.month - 1]}-{first.year}"
        found = self._search("SINCE", since, *(["UNSEEN"] if unread else []))
        important = None
        if unread and "X-GM-EXT-1" in self._imap.capabilities:
            chosen = self._search("SINCE", since, "UNSEEN", "X-GM-RAW", '"is:important"')
            important = self._letters(chosen)
        return Inbox(self._letters(found), important)

    def _search(self, *criteria: str) -> list[bytes]:
        status, data = self._imap.uid("SEARCH", *criteria)
        if status != "OK":
            raise ToolError("Пошта не змогла знайти листи.")
        return data[0].split() if data and data[0] else []

    def _letters(self, numbers: list[bytes]) -> list[Letter]:
        numbers = sorted(numbers, key=int)[-_SCANNED:]
        if not numbers:
            return []
        # PEEK не позначає листи прочитаними.
        status, data = self._imap.uid(
            "FETCH",
            b",".join(numbers).decode(),
            f"(FLAGS INTERNALDATE BODY.PEEK[HEADER.FIELDS ({_FIELDS})])",
        )
        if status != "OK":
            raise ToolError("Пошта не змогла показати листи.")
        letters = []
        for place, item in enumerate(data):
            if isinstance(item, tuple):
                # Ознаки можуть стояти й після заголовків.
                after = data[place + 1] if place + 1 < len(data) else b""
                extra = after if isinstance(after, bytes) else b""
                letters.append(_letter(item[0] + b" " + extra, item[1]))
        return sorted(letters, key=lambda letter: letter.received, reverse=True)


def _letter(info: bytes, headers: bytes) -> Letter:
    message = message_from_bytes(headers, _class=EmailMessage, policy=policy.default)
    name, address = parseaddr(_header(message, "From"))
    received = imaplib.Internaldate2tuple(info)
    robot = _header(message, "Precedence").lower() in ("bulk", "list", "junk")
    robot = robot or _header(message, "Auto-Submitted").lower() not in ("", "no")
    robot = robot or any(_header(message, field) for field in ("List-Id", "List-Unsubscribe"))
    return Letter(
        (name or address or "невідомо від кого")[:80],
        _header(message, "Subject")[:120] or "без теми",
        datetime(*received[:6]) if received else datetime.min,
        b"\\Seen" not in info,
        robot or bool(_ROBOT.search(address)),
    )


def _header(message: EmailMessage, name: str) -> str:
    try:
        value = str(message.get(name, ""))
    except (ValueError, IndexError, LookupError, AttributeError):
        # Зіпсований заголовок не має ховати решту листів.
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())


class MailArgs(ToolArgs):
    show: Literal["new", "important"] = Field(
        "new", description="important: коли питають про важливі"
    )
    sender: str | None = Field(None, max_length=100, description="Від кого, якщо назвали")


def _when(moment: datetime, now: datetime) -> str:
    days = (now.date() - moment.date()).days
    return {0: f"сьогодні о {moment:%H:%M}", 1: f"вчора о {moment:%H:%M}"}.get(
        days, f"{moment:%d.%m}"
    )


def _list(letters: list[Letter]) -> str:
    return "; ".join(f"{letter.sender}, «{letter.subject}»" for letter in letters[:_SHOWN])


def _count(number: int) -> str:
    return f"{number}{'+' if number == _SCANNED else ''} " + plural(
        number, "лист", "листи", "листів"
    )


def _unread(number: int) -> str:
    return f"{number}{'+' if number == _SCANNED else ''} " + plural(
        number, "непрочитаний лист", "непрочитані листи", "непрочитаних листів"
    )


def describe(args: MailArgs, inbox: Inbox, now: datetime) -> str:
    letters = inbox.letters
    if args.sender:
        found = [item for item in letters if mentions(args.sender, f"{item.sender} {item.subject}")]
        if not found:
            return f"За останній місяць листів за словом «{args.sender}» немає."
        last = found[0]
        read = "ще не прочитаний" if last.unread else "вже прочитаний"
        more = f" Усього за місяць {_count(len(found))}." if len(found) > 1 else ""
        return (
            f"Останній лист: {last.sender}, «{last.subject}», {_when(last.received, now)}, "
            f"{read}.{more}"
        )
    if not letters:
        return "За останній тиждень непрочитаних листів немає."
    total = f"За останній тиждень {_unread(len(letters))}"
    if args.show == "new":
        intro = "" if len(letters) <= _SHOWN else " Найновіші"
        return f"{total}.{intro or ' Ось вони'}: {_list(letters)}."
    important = inbox.important
    if important is None:
        important = [letter for letter in letters if not letter.bulk]
    if not important:
        return f"{total}, важливих серед них немає."
    intro = "Найновіші важливі" if len(important) > _SHOWN else "Важливі"
    return f"{total}, важливих {len(important)}. {intro}: {_list(important)}."


def check(who: Account) -> None:
    """Пробний вхід із вікна налаштувань."""
    with Mailbox(who):
        pass


def mail_tool(
    read: Callable[[str], Any] = vault.read,
    connect: Callable[[Account], imaplib.IMAP4] = _connect,
) -> Tool:
    def load(args: MailArgs) -> str:
        try:
            saved = read(vault.MAIL)
        except vault.VaultError as error:
            raise ToolError(str(error)) from error
        if not saved:
            raise ToolError(NOT_CONNECTED)
        now = datetime.now()
        try:
            with Mailbox(Account(**saved), connect) as mailbox:
                days = SEARCH_DAYS if args.sender else DAYS
                inbox = mailbox.read(days, not args.sender, now)
        except (OSError, imaplib.IMAP4.error) as error:
            raise ToolError("Зв'язок із поштою обірвався. Спробуйте ще раз.") from error
        return describe(args, inbox, now)

    async def run(args: MailArgs) -> str:
        return await asyncio.to_thread(load, args)

    return Tool(
        name=NAME,
        title="Пошта",
        description="Перевіряє пошту: нові й важливі листи, чи писав хтось. Не надсилає.",
        args=MailArgs,
        run=run,
        private=True,
    )

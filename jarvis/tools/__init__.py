"""Набір дозволених функцій."""

from dataclasses import replace

from jarvis.config import Config, ToolsConfig
from jarvis.executor import Tool
from jarvis.store import Store
from jarvis.tools.calculator import calculate_tool
from jarvis.tools.calendar import Calendars, calendar_tool
from jarvis.tools.computer import computer_tool, media_tool, volume_tool
from jarvis.tools.device import (
    brightness_tool,
    type_text_tool,
    window_tool,
    windows_settings_tool,
    wireless_tool,
)
from jarvis.tools.files import allowed_folders, find_files_tool, open_file_tool, open_folder_tool
from jarvis.tools.home import Home, connected, home_tool
from jarvis.tools.mail import mail_tool
from jarvis.tools.notes import add_note_tool, notes_tool, reminders_tool, set_reminder_tool
from jarvis.tools.online import Fetcher, currency_tool, weather_tool, wikipedia_tool
from jarvis.tools.profile import FORGET, REMEMBER, forget_tool, remember_tool
from jarvis.tools.programs import Catalog, close_app_tool, open_app_tool
from jarvis.tools.selection import selected_text_tool
from jarvis.tools.system import system_info_tool
from jarvis.tools.web import check_url_tool, open_website_tool, web_search_tool


def build_tools(config: Config, store: Store | None = None) -> list[Tool]:
    """Функції, доступні моделі: без вимкнених і з підтвердженням там, де його вимагають."""
    # Імпорт тут, бо сценарії самі складаються з цих функцій.
    from jarvis.scenarios import scenario_tool

    tools = apply_policy(all_tools(config, store), config.tools)
    if not config.memory.about_user:
        tools = [tool for tool in tools if tool.name not in (REMEMBER, FORGET)]
    if config.scenarios:
        tools.append(scenario_tool(config.scenarios, tools))
    return tools


def apply_policy(tools: list[Tool], policy: ToolsConfig) -> list[Tool]:
    return [
        replace(tool, dangerous=True) if tool.name in policy.ask else tool
        for tool in tools
        if tool.name not in policy.off
    ]


def all_tools(config: Config, store: Store | None = None) -> list[Tool]:
    store = store or Store(config.memory.path)
    catalog = Catalog(config.apps, config.programs.start_menu)
    folders = allowed_folders(config.files)
    fetch = Fetcher(config.web)
    return [
        open_app_tool(catalog),
        close_app_tool(catalog),
        open_website_tool(config.web),
        web_search_tool(),
        open_folder_tool(),
        find_files_tool(folders),
        open_file_tool(folders),
        volume_tool(),
        media_tool(),
        computer_tool(),
        window_tool(catalog),
        brightness_tool(),
        wireless_tool(),
        windows_settings_tool(),
        type_text_tool(),
        system_info_tool(),
        set_reminder_tool(store),
        reminders_tool(store),
        add_note_tool(store),
        notes_tool(store),
        remember_tool(store),
        forget_tool(store),
        calendar_tool(Calendars(config.web.timeout_seconds)),
        mail_tool(),
        weather_tool(config.weather, fetch),
        currency_tool(fetch),
        wikipedia_tool(fetch),
        calculate_tool(),
        check_url_tool(config.web),
        # Лише в тих, хто щось підключив: решті зайвий опис тільки забирав би час моделі.
        *([home_tool(Home())] if connected() else []),
        # Остання: посередині списку вона збивала модель на сусідніх функціях.
        selected_text_tool(config.llm),
    ]

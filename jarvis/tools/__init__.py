"""Набір дозволених функцій."""

from jarvis.config import Config
from jarvis.executor import Tool
from jarvis.store import Store
from jarvis.tools.calculator import calculate_tool
from jarvis.tools.computer import computer_tool, media_tool, volume_tool
from jarvis.tools.device import (
    brightness_tool,
    type_text_tool,
    window_tool,
    windows_settings_tool,
    wireless_tool,
)
from jarvis.tools.files import allowed_folders, find_files_tool, open_file_tool, open_folder_tool
from jarvis.tools.notes import add_note_tool, notes_tool, reminders_tool, set_reminder_tool
from jarvis.tools.online import Fetcher, currency_tool, weather_tool, wikipedia_tool
from jarvis.tools.programs import Catalog, close_app_tool, open_app_tool
from jarvis.tools.system import system_info_tool
from jarvis.tools.web import check_url_tool, open_website_tool, web_search_tool


def build_tools(config: Config, store: Store | None = None) -> list[Tool]:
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
        weather_tool(config.weather, fetch),
        currency_tool(fetch),
        wikipedia_tool(fetch),
        calculate_tool(),
        check_url_tool(config.web),
    ]

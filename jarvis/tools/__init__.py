"""Набір дозволених функцій."""

from jarvis.config import Config
from jarvis.executor import Tool
from jarvis.tools.system import open_app_tool, system_info_tool
from jarvis.tools.web import check_url_tool


def build_tools(config: Config) -> list[Tool]:
    tools = [system_info_tool(), check_url_tool(config.web)]
    if config.apps:
        tools.insert(0, open_app_tool(config.apps))
    return tools

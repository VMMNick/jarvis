import asyncio
import socket
import sys
from pathlib import Path

import httpx
import pytest

from jarvis.config import AppConfig, WebConfig, load_config
from jarvis.executor import Executor
from jarvis.tools import build_tools, programs
from jarvis.tools.programs import Catalog
from jarvis.tools.system import system_info_tool
from jarvis.tools.web import check_url_tool

ROOT = Path(__file__).parents[1]


def open_app_tool(apps):
    return programs.open_app_tool(Catalog(apps, start_menu=False))


async def never(tool, args):
    raise AssertionError("підтвердження не очікувалося")


def run(tool, **arguments):
    return asyncio.run(Executor([tool]).execute(tool.name, arguments, never))


@pytest.fixture
def launched(monkeypatch):
    calls = []
    monkeypatch.setattr(programs.subprocess, "Popen", lambda args, **kw: calls.append((args, kw)))
    return calls


def test_open_app_starts_only_configured_program(launched):
    tool = open_app_tool({"py": AppConfig(title="Python", path=sys.executable, args=["-V"])})
    assert run(tool, name="py").status == "ok"
    args, options = launched[0]
    assert args == [sys.executable, "-V"]
    assert "shell" not in options


@pytest.mark.parametrize("name", ["cmd", "powershell.exe", "calc", "", "C:\\x.exe"])
def test_open_app_rejects_everything_else(launched, name):
    tool = open_app_tool({"py": AppConfig(title="Python", path=sys.executable)})
    assert run(tool, name=name).status in ("rejected", "error")
    assert launched == []


def test_open_app_rejects_extra_arguments(launched):
    tool = open_app_tool({"py": AppConfig(title="Python", path=sys.executable)})
    assert run(tool, name="py", args=["-c", "x"]).status == "rejected"
    assert launched == []


@pytest.mark.parametrize("path", ["code", "/немає/такого.exe"])
def test_open_app_reports_wrong_path(launched, path):
    result = run(open_app_tool({"a": AppConfig(title="A", path=path)}), name="a")
    assert result.status == "error" and "config.toml" in result.text
    assert launched == []


def test_system_info():
    result = run(system_info_tool())
    assert result.status == "ok"
    assert "Процесор" in result.text and "Диск" in result.text


def fake_dns(monkeypatch, address):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET

    async def getaddrinfo(self, host, port, **kwargs):
        return [(family, socket.SOCK_STREAM, 6, "", (address, port))]

    monkeypatch.setattr(asyncio.BaseEventLoop, "getaddrinfo", getaddrinfo)


def web_tool(handler=lambda request: httpx.Response(200), **config):
    return check_url_tool(WebConfig(**config), httpx.MockTransport(handler))


def forbidden(request):
    raise AssertionError(f"запит не мав піти: {request.url}")


def test_check_url_reports_status(monkeypatch):
    fake_dns(monkeypatch, "93.184.215.14")
    result = run(web_tool(), url="example.com")
    assert result.status == "ok"
    assert "https://example.com" in result.text and "200" in result.text


@pytest.mark.parametrize(
    "url", ["file:///C:/Windows/win.ini", "ftp://example.com", "https://a:b@example.com", "http://"]
)
def test_check_url_rejects_bad_addresses(url):
    assert run(web_tool(forbidden), url=url).status == "error"


@pytest.mark.parametrize(
    "address",
    ["127.0.0.1", "192.168.0.1", "10.0.0.5", "169.254.1.1", "::1", "::ffff:127.0.0.1", "0.0.0.0"],
)
def test_check_url_blocks_local_network(monkeypatch, address):
    fake_dns(monkeypatch, address)
    result = run(web_tool(forbidden), url="http://router.example")
    assert result.status == "error" and "локальну мережу" in result.text


def test_check_url_allows_listed_local_address(monkeypatch):
    fake_dns(monkeypatch, "127.0.0.1")
    tool = web_tool(allow_local=["localhost:3000"])
    assert run(tool, url="http://localhost:3000").status == "ok"
    assert run(tool, url="http://localhost:3001").status == "error"


@pytest.mark.parametrize(
    ("status", "text"), [(200, "Сайт працює"), (403, "відхилив автоматичну"), (502, "помилка")]
)
def test_check_url_explains_status(monkeypatch, status, text):
    fake_dns(monkeypatch, "93.184.215.14")
    result = run(web_tool(lambda request: httpx.Response(status)), url="https://example.com")
    assert text in result.text


def test_check_url_does_not_follow_redirects(monkeypatch):
    fake_dns(monkeypatch, "93.184.215.14")
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"location": "http://192.168.0.1/"})

    result = run(web_tool(handler), url="https://example.com")
    assert len(seen) == 1
    assert "302" in result.text and "192.168.0.1" in result.text


def test_shipped_config_and_tools():
    config = load_config(ROOT / "config.toml")
    assert config.memory.path == ROOT / "data" / "jarvis.db"
    tools = build_tools(config)
    assert len({tool.name for tool in tools}) == len(tools) == 27
    assert all(tool.title for tool in tools)
    for schema in Executor(tools).schemas():
        # Малій моделі потрібні прості схеми без варіантів із null.
        assert "anyOf" not in str(schema) and "$ref" not in str(schema)
    # Опис функцій не створює базу: її відкриває лише перше звернення.
    assert not any(tool.needs_confirmation(None) for tool in tools if tool.dangerous is False)

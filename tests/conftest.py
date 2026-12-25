"""Підставний сервер Ollama: справжній HTTP, але відповіді задає тест."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from jarvis.config import LLMConfig


class FakeOllama:
    def __init__(self) -> None:
        self.replies: list[dict] = []
        self.requests: list[dict] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self._send(200, {"models": [{"model": "test:4b", "size": 100, "size_vram": 100}]})

            def do_POST(self):
                length = int(self.headers["Content-Length"])
                fake.requests.append(json.loads(self.rfile.read(length)))
                if not fake.replies:
                    return self._send(500, {"error": "немає відповіді"})
                message = {"role": "assistant", "content": "", **fake.replies.pop(0)}
                self._send(200, {"model": "test:4b", "message": message, "done": True})

            def log_message(self, *args):
                pass

        self._server = HTTPServer(("127.0.0.1", 0), Handler)
        self.config = LLMConfig(
            model="test:4b", host=f"http://127.0.0.1:{self._server.server_port}"
        )
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def say(self, text: str) -> None:
        self.replies.append({"content": text})

    def call(self, name: str, /, **arguments) -> None:
        self.replies.append({"tool_calls": [{"function": {"name": name, "arguments": arguments}}]})

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def fake_ollama():
    fake = FakeOllama()
    yield fake
    fake.close()

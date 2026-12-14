"""SPEC §6.1 — talking to the aishell bridge, against an in-process fake of its HTTP gate."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from web_ai_agent.adapters.bridge import Bridge
from web_ai_agent.ports import BridgeUnreachable, ChatError, NoBrowserChosen, TabMissing


class FakeGate:
    def __init__(self) -> None:
        self.received: list[dict[str, Any]] = []
        self.headers: list[dict[str, str]] = []
        self.answer: dict[str, Any] = {"ok": True}


@pytest.fixture
def gate() -> Iterator[tuple[FakeGate, int]]:
    fake = FakeGate()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            fake.received.append(body)
            fake.headers.append({k.lower(): v for k, v in self.headers.items()})
            data = json.dumps(fake.answer).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield fake, server.server_address[1]
    server.shutdown()


def test_a_command_carries_the_header_browser_tab_and_say(gate: tuple[FakeGate, int]) -> None:
    fake, port = gate
    fake.answer = {"ok": True, "value": "hi"}
    result = Bridge(port=port, browser="vivaldi").cmd("text", tab=7, say="[t1] read", selector="p")
    assert result == {"ok": True, "value": "hi"}
    assert fake.received[0] == {
        "cmd": "text",
        "tab": 7,
        "say": "[t1] read",
        "selector": "p",
        "browser": "vivaldi",
        "bridgeTimeout": 120,
    }
    assert fake.headers[0]["x-aishell"] == "1"


@pytest.mark.parametrize("text", ["No tab with id: 5.", "Invalid tab ID: 5"])
def test_a_missing_tab_raises_tab_missing(gate: tuple[FakeGate, int], text: str) -> None:
    fake, port = gate
    fake.answer = {"error": text}
    with pytest.raises(TabMissing):
        Bridge(port=port).cmd("text", tab=5)


@pytest.mark.parametrize(
    "text",
    [
        "browser nope is not connected; connected: firefox",
        "timeout: is the port switched on?",
        "several browsers are connected (a, b): say which one with browser",
    ],
)
def test_an_absent_browser_raises_unreachable(gate: tuple[FakeGate, int], text: str) -> None:
    fake, port = gate
    fake.answer = {"error": text}
    with pytest.raises(BridgeUnreachable):
        Bridge(port=port).cmd("tabs")


def test_any_other_error_raises_chat_error(gate: tuple[FakeGate, int]) -> None:
    fake, port = gate
    fake.answer = {"error": "not found: #composer"}
    with pytest.raises(ChatError, match="not found"):
        Bridge(port=port).cmd("click", selector="#composer")


def test_a_closed_port_raises_unreachable() -> None:
    with pytest.raises(BridgeUnreachable):
        Bridge(port=1).cmd("tabs")


def test_several_browsers_without_a_choice_raise_no_browser_chosen_S5_9a(
    gate: tuple[FakeGate, int],
) -> None:
    fake, port = gate
    fake.answer = {"error": "several browsers are connected (a, b): say which one with browser"}
    with pytest.raises(NoBrowserChosen):
        Bridge(port=port).cmd("tabs")

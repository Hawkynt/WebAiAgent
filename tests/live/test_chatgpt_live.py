"""SPEC §6.2 live tier: the selector table against the real chatgpt.com, through the real bridge.

Opt-in only, never in CI: `pytest -m live` (WEBAIAGENT_BROWSER names the signed-in browser,
default vivaldi). It opens one new chat in the background, attaches the GitHub connector, reads
the chat, empties the composer and closes the tab. It sends nothing, so no chat is created.
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator

import pytest

from web_ai_agent.adapters.bridge import Bridge
from web_ai_agent.adapters.chatgpt import SELECTORS, ChatGpt
from web_ai_agent.ports import BridgeUnreachable, ChatError

pytestmark = pytest.mark.live
SAY = "WebAiAgent live check: reading a new chat, sending nothing"


@pytest.fixture
def chat() -> Iterator[tuple[ChatGpt, int]]:
    bridge = Bridge(browser=os.environ.get("WEBAIAGENT_BROWSER", "vivaldi"))
    try:
        bridge.cmd("tabs", say=SAY)
    except BridgeUnreachable as e:
        pytest.skip(f"no bridge: {e}")
    gpt = ChatGpt(bridge)
    tab = gpt.open(None, SAY)
    try:
        yield gpt, tab
    finally:
        with contextlib.suppress(ChatError):
            bridge.cmd(
                "type", tab=tab, selector=SELECTORS["composer"], value="", clear=True, say=SAY
            )
        with contextlib.suppress(ChatError):
            gpt.close(tab, SAY)


def test_a_new_chat_is_idle_with_an_empty_composer_live(chat: tuple[ChatGpt, int]) -> None:
    gpt, tab = chat
    o = gpt.observe(tab, SAY)
    assert o.look.value in ("idle", "rate-limited"), o


def test_the_github_connector_attaches_live(chat: tuple[ChatGpt, int]) -> None:
    gpt, tab = chat
    gpt.attach_connector(tab, SAY)
    found = gpt.bridge.cmd(
        "outline", tab=tab, selector=SELECTORS["github_attached"], depth=1, say=SAY
    )
    assert found.get("value"), "the GitHub chip is not in the composer"


def test_the_send_control_and_the_model_picker_are_there_live(chat: tuple[ChatGpt, int]) -> None:
    gpt, tab = chat
    gpt.bridge.cmd("type", tab=tab, selector=SELECTORS["composer"], value="x", say=SAY)
    for role in ("send", "picker"):
        found = gpt.bridge.cmd("outline", tab=tab, selector=SELECTORS[role], depth=0, say=SAY)
        assert found.get("value"), f"{role} not found"

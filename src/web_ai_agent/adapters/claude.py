"""Claude through the aishell bridge (SPEC §6.8). Selectors checked 2026-12-20."""

from __future__ import annotations

import contextlib
from typing import ClassVar

from ..ports import ChatError
from .chatgpt import nodes
from .webchat import WebChat

_ROW = '[data-testid="transcript-row"][data-index="{k}"]'


class Claude(WebChat):
    name = "Claude"
    new_chat_url = "https://claude.ai/new"
    SELECTORS: ClassVar[dict[str, str]] = {
        "composer": '[data-testid="chat-input"]',
        "send": '[data-testid="chat-input-send"]',
        "stop": '[data-testid="assistant-message"][data-is-streaming="true"]',
        "prompt": '[data-testid="user-message"]',
        "answer": '[data-testid="assistant-message"]',
        "row": _ROW,
        "retry": '[data-testid="action-bar-retry"]',
        "rows": '[data-testid="transcript-list"]',
    }

    def _newest_answer(self, tab: int, say: str) -> tuple[str, str]:
        """§6.8: the answer in the highest-numbered row; `data-last-message` comes late."""
        try:
            tree = self.bridge.cmd(
                "outline", tab=tab, selector=self._sel("rows"), depth=6, limit=4000, say=say
            )["value"]
        except ChatError:
            return "", ""
        best, key = -1, ""
        for n in nodes(tree):
            index = self._attr(n, "data-index")
            if self._attr(n, "data-testid") != "transcript-row" or not index.isdigit():
                continue
            for m in nodes(n):
                if self._attr(m, "data-testid") == "assistant-message" and int(index) > best:
                    best, key = int(index), self._attr(m, "data-turn-key") or f"row-{index}"
        if best < 0:
            return "", ""
        # The whole answer: it comes in several [data-reply-words] parts around its code blocks.
        return key, self._sel("row").format(k=best) + " " + self._sel("answer")

    def send(self, tab: int, text: str, say: str, *, clear: bool = True) -> None:
        """§6.8: the first message of a new chat can leave the page without its conversation
        (2026-12-20, until reloaded): wait for it, reload once when it does not come."""
        super().send(tab, text, say, clear=clear)
        try:
            self._wait(tab, "rows", 10_000, say)
        except ChatError:
            self.reload(tab, say)
            with contextlib.suppress(ChatError):
                self._wait(tab, "rows", 20_000, say)

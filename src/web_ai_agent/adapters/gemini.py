"""Gemini through the aishell bridge (SPEC §6.7). Selectors checked 2026-12-20."""

from __future__ import annotations

import contextlib
from typing import ClassVar

from ..ports import ChatError
from .webchat import WebChat

_MENU = '[role="menu"]:not([data-nested])'
_NESTED = '[role="menu"][data-nested]'
_DIALOG_URL = '[role="dialog"] form input[type="url"]'


class Gemini(WebChat):
    name = "Gemini"
    new_chat_url = "https://gemini.google.com/app"
    SELECTORS: ClassVar[dict[str, str]] = {
        "composer": '[data-test-id="prompt-input"]',
        "send": '[data-test-id="send-button"]',
        "stop": '[data-test-id="stop-button"]',
        "prompt": '[data-test-id="user-query"]',
        "answer": '[data-test-id="model-response"]',
        "answer_text": "[data-model-response-turn-id]",
        "last_answer": '[data-testid="latest-turn-exchange"] [data-model-response-turn-id]',
        "retry": '[data-testid="response-regenerate-button"]',
        "upload_menu": 'button[aria-label^="Eingabemenü"]',
        "menu": _MENU,
        "more_uploads": f'{_MENU} > [role="menuitem"]:nth-child(3)',
        "nested": _NESTED,
        "import_code": f'{_NESTED} > [role="menuitem"]:nth-child(3)',
        "import_url": _DIALOG_URL,
        "import_button": '[role="dialog"] form > button',
    }

    def _newest_answer(self, tab: int, say: str) -> tuple[str, str]:
        node = self._present(tab, "last_answer", say)
        return self._attr(node, "data-model-response-turn-id"), self._sel("last_answer")

    def attach_connector(self, tab: int, say: str, repo: str = "") -> None:
        """§6.7: the repository imported into the new chat with *Code importieren*."""
        if not repo:
            raise ChatError("Gemini needs the repository to import")
        with self._front(tab, say):
            try:
                self.bridge.cmd("click", tab=tab, selector=self._sel("upload_menu"), say=say)
                self._wait(tab, "menu", 5000, say)
                self.bridge.cmd("click", tab=tab, selector=self._sel("more_uploads"), say=say)
                self._wait(tab, "nested", 5000, say)
                self.bridge.cmd("click", tab=tab, selector=self._sel("import_code"), say=say)
                self._wait(tab, "import_url", 5000, say)
            except ChatError as e:
                with contextlib.suppress(ChatError):
                    self.bridge.cmd("press", tab=tab, key="Escape", say=say)
                raise ChatError(f"Gemini's code import did not open: {e}") from e
            self.bridge.cmd(
                "fill",
                tab=tab,
                selector=self._sel("import_url"),
                value=f"https://github.com/{repo}",
                say=say,
            )
            self.bridge.cmd("click", tab=tab, selector=self._sel("import_button"), say=say)
            for _ in range(20):
                self.sleep(0.5)
                if "Mit GitHub verknüpfen?" in self._text(tab, "body", say)[-3000:]:
                    with contextlib.suppress(ChatError):
                        self.bridge.cmd("press", tab=tab, key="Escape", say=say)
                    raise ChatError("Gemini asks to link GitHub: answer it once in the browser")
                if self._present(tab, "import_url", say) is None:
                    return
            with contextlib.suppress(ChatError):
                self.bridge.cmd("press", tab=tab, key="Escape", say=say)
            raise ChatError(f"Gemini did not import {repo}")

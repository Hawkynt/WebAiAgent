"""Client of the aishell bridge's HTTP gate (SPEC §6.1; AiShellExtension SPEC §4)."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any

from ..ports import BridgeUnreachable, ChatError, NoBrowserChosen, TabMissing

_TAB_MISSING = re.compile(r"no tab with id|invalid tab id", re.IGNORECASE)
_UNREACHABLE = re.compile(
    r"is not connected|is the port switched on|port closed",
    re.IGNORECASE,
)


class Bridge:
    def __init__(self, port: int = 8765, browser: str | None = None, timeout: int = 120) -> None:
        self.port = port
        self.browser = browser
        self.timeout = timeout

    def cmd(self, name: str, **args: Any) -> dict[str, Any]:
        """Run one command; its result, or TabMissing / BridgeUnreachable / ChatError."""
        body: dict[str, Any] = {"cmd": name, **{k: v for k, v in args.items() if v is not None}}
        if self.browser:
            body["browser"] = self.browser
        body["bridgeTimeout"] = self.timeout
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/cmd",
            data=json.dumps(body).encode(),
            headers={"X-AiShell": "1", "Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout + 10) as response:
                result: dict[str, Any] = json.loads(response.read() or b"{}")
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise BridgeUnreachable(f"bridge not reachable on port {self.port}: {e}") from e
        error = result.get("error")
        if error:
            text = str(error)
            if _TAB_MISSING.search(text):
                raise TabMissing(text)
            if "several browsers are connected" in text.lower():
                raise NoBrowserChosen(text)
            if _UNREACHABLE.search(text):
                raise BridgeUnreachable(text)
            raise ChatError(text)
        return result

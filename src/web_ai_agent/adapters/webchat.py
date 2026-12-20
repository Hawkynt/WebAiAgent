"""What Gemini and Claude have in common (SPEC §6.1a, §6.7, §6.8).

Both ignore input to a tab in the background: typing and menus happen with the tab in front for a
moment, then the owner's tab is brought back. Reading and observing stay in the background. Every
selector is a hypothesis about a third-party page, kept in each provider's one table.
"""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable, Iterator
from typing import Any, ClassVar

from ..domain.supervision import Look, Observation
from ..domain.transcript import Block, Entry, Kind, Role
from ..ports import BridgeUnreachable, ChatError, TabMissing
from .chatgpt import CommandRunner, _all, _attrs, _path

_LIMIT_TEXT = re.compile(
    r"usage limit|limit reached|too many requests|try again later|limit erreicht"
    r"|kontingent|später noch einmal",
    re.IGNORECASE,
)


_ICONS = re.compile(r"^[a-z]+(?:_[a-z]+)+$", re.MULTILINE)  # icon names such as content_copy


class WebChat:
    """The `Chat` port for a provider driven with its tab in front for input (S6.1a)."""

    name = ""
    new_chat_url = ""
    SELECTORS: ClassVar[dict[str, str]] = {}

    def __init__(self, bridge: CommandRunner, sleep: Callable[[float], None] = time.sleep) -> None:
        self.bridge = bridge
        self.sleep = sleep

    # -- helpers ------------------------------------------------------------------------------

    def _sel(self, key: str) -> str:
        return self.SELECTORS[key]

    def _present(self, tab: int, key: str, say: str) -> dict[str, Any] | None:
        try:
            r = self.bridge.cmd("outline", tab=tab, selector=self._sel(key), depth=0, say=say)
        except ChatError as e:
            if str(e).startswith("not found"):
                return None
            raise
        value: dict[str, Any] | None = r.get("value")
        return value

    def _text(self, tab: int, selector: str, say: str) -> str:
        try:
            return str(
                self.bridge.cmd("text", tab=tab, selector=selector, say=say).get("value", "")
            )
        except ChatError:
            return ""

    def _wait(self, tab: int, key: str, ms: int, say: str) -> None:
        self.bridge.cmd("wait", tab=tab, selector=self._sel(key), timeout=ms, say=say)

    def _tabs(self) -> list[dict[str, Any]]:
        return list(self.bridge.cmd("tabs", say="").get("tabs", []))

    def _url(self, tab: int) -> str:
        return next((str(t.get("url", "")) for t in self._tabs() if t.get("id") == tab), "")

    @contextlib.contextmanager
    def _front(self, tab: int, say: str) -> Iterator[None]:
        """S6.1a: the tab in front while the block runs, then the owner's tab again."""
        before = next((t.get("id") for t in self._tabs() if t.get("active")), None)
        self.bridge.cmd("activate", tab=tab, say=say)
        self.sleep(0.3)
        try:
            yield
        finally:
            if before is not None and before != tab:
                with contextlib.suppress(Exception):
                    self.bridge.cmd("activate", tab=before, say=say)

    # -- the port -----------------------------------------------------------------------------

    def open(self, url: str | None, say: str) -> int:
        tab = int(
            self.bridge.cmd("open", url=url or self.new_chat_url, background=True, say=say)["tab"]
        )
        try:
            self._wait(tab, "composer", 30000, say)
        except ChatError as e:
            with contextlib.suppress(ChatError):  # never leave a tab behind (S6.4)
                self.bridge.cmd("close", tab=tab, say=say)
            raise ChatError(f"composer not found: {e}") from e
        return tab

    def enter_project(self, tab: int, project: str, say: str) -> None:
        raise ChatError(f"{self.name} has no projects (S3.3g)")

    def choose(self, tab: int, model: str | None, thinking: str | None, say: str) -> None:
        if model or thinking:
            raise ChatError(f"{self.name}: choosing a model is not supported (S3.3g)")

    def attach_connector(self, tab: int, say: str, repo: str = "") -> None:
        """Nothing to attach unless the provider says otherwise."""

    def remove(self, tab: int, how: str, say: str) -> None:
        raise ChatError(f"{how} is not supported for {self.name} yet (§6.8)")

    def projects(self, say: str) -> list[str]:
        return []

    def send(self, tab: int, text: str, say: str, *, clear: bool = True) -> None:
        composer = self._sel("composer")
        with self._front(tab, say):
            self.bridge.cmd("type", tab=tab, selector=composer, value="", clear=True, say=say)
            self.bridge.cmd("type", tab=tab, selector=composer, value=text, clear=False, say=say)
            got = "".join(self._text(tab, composer, say).split())
            if "".join(text.split()) not in got:
                raise ChatError("could not enter the text into the composer")
            try:
                self._wait(tab, "send", 10000, say)
            except ChatError as e:
                raise ChatError("the send button never became ready") from e
            self.bridge.cmd("click", tab=tab, selector=self._sel("send"), say=say)
            self.sleep(1)

    def observe(self, tab: int, say: str) -> Observation:
        try:
            return self._observe(tab, say)
        except TabMissing as e:
            return Observation(Look.TAB_MISSING, detail=str(e))
        except BridgeUnreachable as e:
            return Observation(Look.UNREACHABLE, detail=str(e))

    def _observe(self, tab: int, say: str) -> Observation:
        url = self._url(tab)
        if self._present(tab, "composer", say) is None:
            return Observation(Look.LOADING, url=url, detail="composer not found")
        aid, where = self._newest_answer(tab, say)
        if self._generating(tab, say):
            return Observation(Look.GENERATING, answer_id=aid, url=url)
        answer = self._text(tab, where, say).strip() if aid else ""
        if aid and not answer:
            return Observation(Look.GENERATING, answer_id=aid, url=url)
        if not aid and _LIMIT_TEXT.search(self._text(tab, "main", say)[-600:]):
            return Observation(Look.RATE_LIMITED, url=url, detail="usage limit")
        return Observation(Look.IDLE, answer_id=aid, last_answer=answer, url=url)

    def _generating(self, tab: int, say: str) -> bool:
        return self._present(tab, "stop", say) is not None

    def _newest_answer(self, tab: int, say: str) -> tuple[str, str]:
        """The newest answer's id ('' when there is none) and a selector for its text."""
        raise NotImplementedError

    def retry(self, tab: int, say: str) -> bool:
        try:
            with self._front(tab, say):
                retry = self._sel("retry")
                self.bridge.cmd("click", tab=tab, selector=retry, timeout=2000, say=say)
        except ChatError:
            return False
        return True

    def reload(self, tab: int, say: str) -> None:
        self.bridge.cmd("reload", tab=tab, say=say)

    def reopen(self, url: str, say: str) -> int:
        return self.open(url, say)

    def wait_shown(self, tab: int, say: str) -> None:
        self._wait(tab, "answer", 90_000, say)

    def close(self, tab: int, say: str) -> None:
        self.bridge.cmd("close", tab=tab, say=say)

    def transcript(self, tab: int, say: str) -> list[Entry]:
        """Prompts and answers in page order (S3.3d), found by their markers in one outline."""
        tree = self.bridge.cmd("outline", tab=tab, selector="main", depth=200, limit=20000, say=say)
        root = tree.get("value") or {}
        prompt, answer = self._mark("prompt"), self._mark("answer")

        def good(n: dict[str, Any]) -> bool:
            return any(a in (prompt, answer) for a in n.get("attrs", ()))

        entries: list[Entry] = []
        for steps in _all(root, good):
            node = root
            for i in steps:
                node = node["kids"][i - 1]
            sel = _path("main", steps)
            if prompt in node.get("attrs", ()):
                text = _ICONS.sub("", self._text(tab, sel, say)).strip()
                if text:
                    entries.append(Entry(Role.PROMPT, (Block(Kind.TEXT, text),)))
            else:
                text = self._text(tab, f"{sel} {self._sel('answer_text')}", say).strip()
                blocks = [Block(Kind.TEXT, text or self._text(tab, sel, say).strip())]
                for to_pre in _all(node, lambda n: n.get("tag") == "pre"):  # S3.8: a patch
                    code = self._text(tab, _path(sel, to_pre), say)
                    if code.strip():
                        blocks.append(Block(Kind.CODE, code.rstrip("\n") + "\n"))
                blocks = [b for b in blocks if b.text]
                if blocks:
                    entries.append(Entry(Role.ANSWER, tuple(blocks)))
        return entries

    def _mark(self, key: str) -> str:
        """The `attr=value` that marks a prompt or an answer node in an outline."""
        m = re.fullmatch(r'\[([\w-]+)="([^"]+)"\]', self._sel(key))
        if not m:
            raise ValueError(f"{key} is not a plain attribute selector")
        return f"{m.group(1)}={m.group(2)}"

    @staticmethod
    def _attr(node: dict[str, Any] | None, name: str) -> str:
        return _attrs(node).get(name, "")

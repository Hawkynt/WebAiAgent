"""ChatGPT through the aishell bridge (SPEC §6.2, §6.3).

The page is not a published interface: every selector here is a hypothesis checked against
chatgpt.com (date in SPEC §6.2). They live in this one table; a mismatch fails loudly.
`eval` is never used: chatgpt.com forbids it by its content security policy.
"""

from __future__ import annotations

import contextlib
import re
import time
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import Any, Protocol

from ..domain.supervision import Look, Observation
from ..domain.transcript import Block, Entry, Kind, Role, strip_code_chrome
from ..ports import BridgeUnreachable, ChatError, TabMissing, UsageLimited

NEW_CHAT_URL = "https://chatgpt.com/"

SELECTORS = {
    # 2026-12-20: data-chatgpt-composer gone, see SPEC §6.2 note 2
    "form": "form[data-chatgpt-composer], form[data-thread-find-composer]",
    # S5.10: holds the limit in place of a composer; since 2026-12-20 also the ordinary composer
    "usage_limit": "form[data-composer-placement]",
    "composer": "div.ProseMirror[data-composer-markdown], #prompt-textarea",
    "add_menu": 'button[data-composer-navigation-target="add-context"]',
    "github_item": '[data-mention-section-id="plugins"] '
    'button[data-plugin-impression-id^="connector_76869538009648d5b282a4bb21c3d1"]',
    "github_attached": 'div.ProseMirror [data-prompt-link-label="$github"]',
    "send": 'button[data-testid="send-button"], button[aria-label="Send"], '
    "button#composer-submit-button",
    "stop": 'button[data-testid="stop-button"], button[aria-label="Stop streaming"], '
    'button[aria-label="Stop"]',
    "last_turn": "[data-virtualized-turn]:last-child",
    "last_answer": "[data-virtualized-turn]:last-child [data-final-response]",
    "retry": 'button[data-testid="regenerate-thread-error-button"], button[aria-label="Retry"]',
    "turn_retry": "[data-virtualized-turn]:last-child "
    'button[data-testid="regenerate-thread-error-button"], '
    '[data-virtualized-turn]:last-child button[aria-label="Retry"]',
    "picker": 'button[data-composer-navigation-target="reasoning"]',
    "thinking_slider": '[role="menu"][data-state="open"] [data-reasoning-slider]',
    "picker_status": '[role="menu"][data-state="open"] [role="status"]',
    "picker_menu": '[role="menu"][data-state="open"]',
    "model_list": '[role="menu"][data-state="open"] [data-model-picker-view-toggle]',
    "model_items": '[role="menu"][data-state="open"] [data-model-picker-list]',
    "model_item": '[role="menu"][data-state="open"] [data-model-picker-list] > :nth-child({k})',
    "sidebar_expand": 'button[data-initial-home-action="app-shell-sidebar:expand"]',
    "chat_menu": 'header button[data-chat-title-menu="true"]',
    "chat_menu_item": '[role="menu"] > [role="menuitem"]:nth-of-type({k})',
    "delete_dialog": 'div[role="dialog"][data-state="open"] form',
    "delete_confirm": 'div[role="dialog"][data-state="open"] form '
    "button:not([role]):nth-of-type(2)",
    "project_label": "data-app-action-sidebar-project-label",
    "project_create": "button[data-app-action-sidebar-project-create]",
    "project_name": '[role="dialog"] #chatgpt-project-name',
    "project_submit": '[role="dialog"] form footer button:nth-of-type(2)',
    "turn": "[data-virtualized-turn]:nth-of-type({k})",
    "conversation": "[data-chatgpt-conversation-selection-target]",
    "turn_entries": "[data-turn-transcript]",
    "mermaid": "[data-chatgpt-mermaid-preview]",
    "mermaid_options": 'button[aria-label="Diagram options"]',
    "signed_out": 'textarea#mobile-composer-prompt, button[data-testid="login-button"]',
    "scroll_bottom": 'button[aria-label="Scroll to bottom"]',
}

COMPOSER_MARKS = ("data-composer-markdown=",)

_ERROR_TEXT = re.compile(
    r"something went wrong|network error|error in (the )?message stream|an error occurred"
    r"|something seems to have gone wrong|etwas ist schiefgelaufen|netzwerkfehler",
    re.IGNORECASE,
)
_REPLY_MARK = "ChatGPT said:"
_OUT_OF_USAGE = re.compile(  # S5.10, chatgpt.com 2026-12-17
    r"out of usage until\s+(\d{1,2}):(\d{2})\s*([AP]M)?", re.IGNORECASE
)
_FULL_TEXT = re.compile(  # S5.14, chatgpt.com 2026-12-16
    r"reached the maximum length for this conversation",
    re.IGNORECASE,
)
_LIMIT_TEXT = re.compile(
    # Not a bare "usage limit": the model switch notice says "you may reach your usage limits".
    r"you'?ve (hit|reached) (the|your)[^.\n]*limit|usage cap|too many requests"
    r"|limit erreicht",
    re.IGNORECASE,
)


class CommandRunner(Protocol):
    def cmd(self, name: str, **args: Any) -> dict[str, Any]: ...


def nodes(tree: dict[str, Any] | None) -> Iterator[dict[str, Any]]:
    """Every node of an `outline` tree, depth first."""
    if not tree:
        return
    yield tree
    for kid in tree.get("kids", ()):
        yield from nodes(kid)


def has_mark(tree: dict[str, Any] | None, marks: tuple[str, ...]) -> bool:
    return any(a in marks for n in nodes(tree) for a in n.get("attrs", ()))


def _attrs(node: dict[str, Any] | None) -> dict[str, str]:
    return dict(a.split("=", 1) for a in (node or {}).get("attrs", ()) if "=" in a)


def answer_id(final: dict[str, Any] | None, turn: dict[str, Any] | None) -> str:
    """The newest final answer's id: its first message id, else its turn's key, else ''.

    Both nodes come from their own `outline` (depth 1), never from a walk of the whole turn: a
    long turn of tool activity can exhaust the outline's element limit before the answer."""
    if final is None:
        return ""
    ids = _attrs(final).get("data-chatgpt-search-message-ids", "").split()
    if ids:
        return ids[0]
    key = next((_attrs(k).get("data-turn-key") for k in (turn or {}).get("kids", ())), None)
    return key or _attrs(turn).get("data-turn-key") or "answer"


def begun_answer(turn: dict[str, Any] | None, text: str) -> str:
    """S5.5a: the last turn's key and how many answers it has begun; '' without one."""
    count = text.count(_REPLY_MARK)
    if not count:
        return ""
    key = next((_attrs(k).get("data-turn-key") for k in (turn or {}).get("kids", ())), None)
    return f"{key or ''}#{count}"


def _path(root: str, steps: list[int]) -> str:
    return root + "".join(f" > :nth-child({i})" for i in steps)


def _find(node: dict[str, Any], good: Callable[[dict[str, Any]], bool]) -> list[int] | None:
    """The child positions (1-based) leading from `node` to the first node that is `good`."""
    if good(node):
        return []
    for i, kid in enumerate(node.get("kids", ()) or (), 1):
        rest = _find(kid, good)
        if rest is not None:
            return [i, *rest]
    return None


def _has(attr: str) -> Callable[[dict[str, Any]], bool]:
    return lambda n: any(a == attr or a.startswith(attr + "=") for a in n.get("attrs", ()))


def _all(node: dict[str, Any], good: Callable[[dict[str, Any]], bool]) -> list[list[int]]:
    """The child positions leading to every node that is `good`, in document order."""
    found: list[list[int]] = []
    for i, kid in enumerate(node.get("kids", ()) or (), 1):
        if good(kid):
            found.append([i])
        else:
            found.extend([i, *rest] for rest in _all(kid, good))
    return found


def _at(node: dict[str, Any], steps: list[int]) -> dict[str, Any]:
    for i in steps:
        node = node["kids"][i - 1]
    return node


def _kind(node: dict[str, Any]) -> Kind:
    a = _attrs(node)
    component = a.get("data-d-component", "")
    tag = node.get("tag", "")
    if _find(node, _has("data-code-block")) is not None:
        return Kind.CODE
    if component == "title" or tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return Kind.HEADING
    if component == "table" or tag == "table":
        return Kind.TABLE
    if component == "list" or tag in ("ul", "ol"):
        return Kind.LIST
    if tag == "blockquote" or component == "blockquote":
        return Kind.QUOTE
    return Kind.TEXT


class ChatGpt:
    """The `Chat` port for chatgpt.com."""

    def __init__(
        self,
        bridge: CommandRunner,
        new_chat_url: str = NEW_CHAT_URL,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.bridge = bridge
        self.new_chat_url = new_chat_url
        self.sleep = sleep
        self.now = now

    # -- helpers ------------------------------------------------------------------------------

    def _outline(self, tab: int, key: str, say: str, depth: int = 24) -> dict[str, Any] | None:
        try:
            r = self.bridge.cmd(
                "outline", tab=tab, selector=SELECTORS[key], depth=depth, limit=600, say=say
            )
        except ChatError as e:
            if str(e).startswith("not found"):
                return None
            raise
        value: dict[str, Any] = r.get("value") or {}
        return value

    def _text(self, tab: int, selector: str, say: str) -> str:
        try:
            return str(
                self.bridge.cmd("text", tab=tab, selector=selector, say=say).get("value", "")
            )
        except ChatError:
            return ""

    def _url(self, tab: int) -> str:
        tabs = self.bridge.cmd("tabs", say="").get("tabs", [])
        return next((str(t.get("url", "")) for t in tabs if t.get("id") == tab), "")

    def _wait(self, tab: int, key: str, ms: int, say: str) -> None:
        self.bridge.cmd("wait", tab=tab, selector=SELECTORS[key], timeout=ms, say=say)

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

    def _empty_composer(self, tab: int, say: str) -> None:
        # Its own step: `type` with clear=True empties the editor and drops the value
        # (chatgpt.com 2026-12-13).
        self.bridge.cmd(
            "type", tab=tab, selector=SELECTORS["composer"], value="", clear=True, say=say
        )

    def attach_connector(self, tab: int, say: str, repo: str = "") -> None:
        # A new chat can open holding the draft shared by every new-chat composer (SPEC §6.3).
        self._empty_composer(tab, say)
        if self._outline(tab, "github_attached", say, depth=1) is not None:
            return
        self.bridge.cmd("click", tab=tab, selector=SELECTORS["add_menu"], say=say)
        try:
            self._wait(tab, "github_item", 5000, say)
            self.bridge.cmd("click", tab=tab, selector=SELECTORS["github_item"], say=say)
            self._wait(tab, "github_attached", 5000, say)
        except ChatError as e:
            self.bridge.cmd("press", tab=tab, key="Escape", say=say)
            raise ChatError(
                "GitHub connector not found: is the GitHub app connected in ChatGPT?"
            ) from e

    def choose(self, tab: int, model: str | None, thinking: str | None, say: str) -> None:
        """Pick the model and thinking effort in the composer's picker (SPEC §6.4)."""
        if not model and not thinking:
            return
        # The model first: picking one closes the menu and can change the slider's steps
        # (`Extra High` only with GPT-6.3, 2026-12-17).
        if model:

            def pick() -> None:
                self.bridge.cmd("click", tab=tab, selector=SELECTORS["model_list"], say=say)
                self._click_model(tab, model, say)

            self._in_menu(tab, pick, say)
            self.sleep(1)  # the switch re-renders the picker; a menu opened at once may close
        if thinking:
            self._in_menu(tab, lambda: self._step_thinking(tab, thinking, say), say)

    def _in_menu(self, tab: int, act: Callable[[], None], say: str) -> None:
        """Do `act` in the open picker; a menu that closes on its own meanwhile is opened once
        more (§6.4, 2026-12-17)."""
        for attempt in (1, 2):
            self._open_picker(tab, say)
            try:
                act()
                return
            except ChatError as e:
                if attempt == 2 or not str(e).startswith("not found"):
                    raise
            finally:
                self.bridge.cmd("press", tab=tab, key="Escape", say=say)

    def _open_picker(self, tab: int, say: str) -> None:
        """The menu can take a moment or miss the first click of a fresh page, and a menu just
        closed stays in the page while it fades: only an open one counts (§6.4, 2026-12-17)."""
        for _ in range(2):
            self.bridge.cmd("click", tab=tab, selector=SELECTORS["picker"], say=say)
            try:
                self._wait(tab, "thinking_slider", 5000, say)
                return
            except ChatError:
                continue
        raise ChatError("model picker did not open")

    def _click_model(self, tab: int, model: str, say: str) -> None:
        """The items carry no name attribute and are not matched by visible text: read them by
        their position among the list's children, the first line of each is the model's name;
        `GPT-6.2` also matches `GPT-6.2 Sol` (§6.4, 2026-12-17)."""
        listed = self._outline(tab, "model_items", say, depth=1) or {}
        for k, kid in enumerate(listed.get("kids") or [], 1):
            if "role=menuitemradio" not in (kid.get("attrs") or []):
                continue
            item = SELECTORS["model_item"].format(k=k)
            text = self._text(tab, item, say).strip()
            name = text.splitlines()[0] if text else ""
            if name == model or name.startswith(model + " "):
                self.bridge.cmd("click", tab=tab, selector=item, say=say)
                return
        raise ChatError(f"model {model} not offered")

    def _step_thinking(self, tab: int, thinking: str, say: str) -> None:
        """All the way left, then right one step at a time until the status names the level."""

        def level() -> str:
            status = self._text(tab, SELECTORS["picker_status"], say)
            return status.split(",", 1)[0].strip().lower()

        def press(key: str) -> None:
            slider = SELECTORS["thinking_slider"]
            self.bridge.cmd("press", tab=tab, selector=slider, key=key, say=say)

        want = thinking.strip().lower()
        seen = level()
        offered: list[str] = []
        for _ in range(6):
            press("ArrowLeft")
            now = level()
            if now == seen:
                break
            seen = now
        for _ in range(7):
            offered.append(seen)
            if seen == want:
                return
            press("ArrowRight")
            now = level()
            if now == seen:
                break
            seen = now
        if offered == ["instant"]:  # S5.10: out of usage, a new chat offers only Instant
            limit = _OUT_OF_USAGE.search(self._text(tab, SELECTORS["picker_menu"], say))
            if limit:  # the menu names the time (2026-12-17)
                when = limit.group(0).split("until", 1)[1].strip()
                raise UsageLimited(f"out of usage until {when}", self._next(limit))
            raise UsageLimited(f"out of usage: thinking level {thinking} not offered (instant)")
        raise ChatError(f"thinking level {thinking} not offered ({', '.join(offered)})")

    def send(self, tab: int, text: str, say: str, *, clear: bool = True) -> None:
        if self._outline(tab, "stop", say, depth=1) is not None:
            self.bridge.cmd("click", tab=tab, selector=SELECTORS["stop"], say=say)
            self.sleep(2)
        if clear:
            self._empty_composer(tab, say)
        self._type(tab, text, say)
        if not clear and not self._holds_only(tab, text, say):
            # Another tab's draft came in (SPEC §6.3): start the composer over, once.
            self.attach_connector(tab, say)
            self._type(tab, text, say)
            if not self._holds_only(tab, text, say):
                raise ChatError("the composer holds other text than the prompt")
        try:
            self._wait(tab, "send", 10000, say)
        except ChatError as e:
            raise ChatError("the send button never became ready") from e
        self.bridge.cmd("click", tab=tab, selector=SELECTORS["send"], say=say)

    def _type(self, tab: int, text: str, say: str) -> None:
        typed = self.bridge.cmd(
            "type", tab=tab, selector=SELECTORS["composer"], value=text, clear=False, say=say
        )
        if not str(typed.get("value", "")).strip():
            raise ChatError("could not enter the text into the composer")

    def _holds_only(self, tab: int, text: str, say: str) -> bool:
        """The composer holds the prompt and the connector's label, nothing else."""
        # Whitespace is left out: the editor adds and drops spaces and line breaks.
        got = "".join(self._text(tab, SELECTORS["composer"], say).split())
        want = "".join(text.split())
        return got in (want, f"GitHub{want}", f"{want}GitHub")

    def observe(self, tab: int, say: str) -> Observation:
        try:
            return self._observe(tab, say)
        except TabMissing as e:
            return Observation(Look.TAB_MISSING, detail=str(e))
        except BridgeUnreachable as e:
            return Observation(Look.UNREACHABLE, detail=str(e))

    def _observe(self, tab: int, say: str) -> Observation:
        url = self._url(tab)
        form = self._outline(tab, "form", say)
        if form is None or not has_mark(form, COMPOSER_MARKS):
            if self._outline(tab, "signed_out", say, depth=1) is not None:
                return Observation(Look.LOGGED_OUT, url=url)
            limit = _OUT_OF_USAGE.search(self._text(tab, SELECTORS["usage_limit"], say))
            if limit:
                until = self._next(limit)
                detail = f"out of usage until {limit.group(0).split('until', 1)[1].strip()}"
                return Observation(Look.RATE_LIMITED, url=url, detail=detail, limit_until=until)
            return Observation(Look.LOADING, url=url, detail="composer not found")
        self._to_the_end(tab, say)
        turn = self._outline(tab, "last_turn", say, depth=1)
        if turn is None and "/c/" in url:
            # A conversation shows its composer well before its turns (~35 s on 2026-12-13).
            return Observation(Look.LOADING, url=url, detail="conversation not rendered yet")
        final = self._latest_final(tab, say) if turn is not None else None
        aid = answer_id(final, turn)
        shown = self._text(tab, SELECTORS["last_turn"], say) if turn is not None else ""
        begun = begun_answer(turn, shown)  # S5.5a
        if self._outline(tab, "stop", say, depth=1) is not None:
            return Observation(Look.GENERATING, answer_id=aid, url=url, begun=begun)
        if _FULL_TEXT.search(shown[-400:]):
            return Observation(Look.FULL, answer_id=aid, url=url)
        answer = self._reply(tab, shown, say) if aid else ""
        if not aid and turn is not None:
            can_retry = self._outline(tab, "turn_retry", say, depth=1) is not None
            tail = shown[-600:]
            if _LIMIT_TEXT.search(tail):
                return Observation(
                    Look.RATE_LIMITED, url=url, detail=tail.strip()[-200:], begun=begun
                )
            if can_retry or _ERROR_TEXT.search(tail):
                return Observation(
                    Look.ERROR, url=url, can_retry=can_retry, detail=tail[-200:], begun=begun
                )
        return Observation(
            Look.IDLE,
            answer_id=aid,
            last_answer=answer,
            url=url,
            begun=begun,
            blank=shown.rstrip().endswith(_REPLY_MARK),
        )

    def _next(self, m: re.Match[str]) -> float:
        """The next time on the local clock the limit names, plus a minute to spare (S5.10)."""
        hour, minute, half = int(m.group(1)), int(m.group(2)), (m.group(3) or "").upper()
        if half:
            hour = hour % 12 + (12 if half == "PM" else 0)
        now = self.now()
        at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if at <= now:
            at += timedelta(days=1)
        return (at + timedelta(minutes=1)).timestamp()

    def _to_the_end(self, tab: int, say: str) -> None:
        """Scroll a tab to its newest turn: ChatGPT renders only the turns near the scroll position,
        so in a tab left scrolled up the last rendered turn is an older one (§6.2, 2026-12-15)."""
        if self._outline(tab, "scroll_bottom", say, depth=0) is None:
            return
        with contextlib.suppress(ChatError):
            self.bridge.cmd("click", tab=tab, selector=SELECTORS["scroll_bottom"], say=say)
            self.bridge.cmd("wait", tab=tab, ms=1500, say=say)

    def _latest_final(self, tab: int, say: str) -> dict[str, Any] | None:
        """The newest answer's [data-final-response]. Since 2026-12-14 a whole conversation is one
        turn: its entries are searched from the newest back; before, the last turn held only the
        newest exchange (§6.3)."""
        root = f"{SELECTORS['last_turn']} {SELECTORS['turn_entries']}"
        try:
            entries = self.bridge.cmd("outline", tab=tab, selector=root, depth=1, say=say)
        except ChatError:
            entries = {}
        kids = (entries.get("value") or {}).get("kids") or []
        if not kids:
            return self._outline(tab, "last_answer", say, depth=1)
        for j in range(len(kids), 0, -1):
            if not kids[j - 1].get("len"):
                continue
            try:
                r = self.bridge.cmd(
                    "outline",
                    tab=tab,
                    selector=f"{_path(root, [j])} [data-final-response]",
                    depth=0,
                    say=say,
                )
            except ChatError:
                continue
            if r.get("value"):
                return dict(r["value"])
        return None

    def _reply(self, tab: int, turn: str, say: str) -> str:
        """The whole reply of the last turn: after the turn's last "ChatGPT said:", which leaves
        out our own message and its example report. An answer with tool calls has several
        [data-final-response] parts, the first maybe a preamble (chatgpt.com 2026-12-13)."""
        if _REPLY_MARK in turn:
            return turn.rsplit(_REPLY_MARK, 1)[1].strip()
        return self._text(tab, SELECTORS["last_answer"], say)

    def retry(self, tab: int, say: str) -> bool:
        try:
            self.bridge.cmd("click", tab=tab, selector=SELECTORS["retry"], timeout=2000, say=say)
        except ChatError:
            return False
        return True

    def reload(self, tab: int, say: str) -> None:
        self.bridge.cmd("reload", tab=tab, say=say)

    def reopen(self, url: str, say: str) -> int:
        return self.open(url, say)

    def wait_shown(self, tab: int, say: str) -> None:
        # A reopened conversation draws its turns well after its composer (~35 s, §6.3).
        self._wait(tab, "last_turn", 90_000, say)

    def enter_project(self, tab: int, project: str, say: str) -> None:
        """Start the chat inside a ChatGPT project (SPEC §6.5)."""
        quoted = project.replace("\\", "\\\\").replace('"', '\\"')
        button = f'button[aria-label="New chat in {quoted}"]'
        try:
            self.bridge.cmd("outline", tab=tab, selector=button, depth=0, say=say)
        except ChatError:
            # The project buttons exist only while the sidebar is expanded.
            with contextlib.suppress(ChatError):
                self.bridge.cmd("click", tab=tab, selector=SELECTORS["sidebar_expand"], say=say)
            self.sleep(1.5)
        try:
            self.bridge.cmd("click", tab=tab, selector=button, say=say)
        except ChatError:
            self._create_project(tab, project, say)  # S3.3b: a new name makes the project
        if not self._url_becomes(tab, lambda u: "/g/g-p-" in u):
            raise ChatError(f"project {project} did not open")
        self._wait(tab, "composer", 30000, say)

    def _create_project(self, tab: int, project: str, say: str) -> None:
        try:
            self.bridge.cmd("click", tab=tab, selector=SELECTORS["project_create"], say=say)
            self._wait(tab, "project_name", 5000, say)
        except ChatError as e:
            raise ChatError(f"project {project} not found") from e
        self.bridge.cmd("fill", tab=tab, selector=SELECTORS["project_name"], value=project, say=say)
        label = self._text(tab, SELECTORS["project_submit"], say).strip()
        if label != "Create project":
            self.bridge.cmd("press", tab=tab, key="Escape", say=say)
            raise ChatError(f"project {project} not found (the dialog's button reads {label!r})")
        self.bridge.cmd("click", tab=tab, selector=SELECTORS["project_submit"], say=say)

    def projects(self, say: str) -> list[str]:
        """The project names in the sidebar (§6.5), read in a tab of its own."""
        tab = self.open(None, say)
        try:
            with contextlib.suppress(ChatError):
                self.bridge.cmd("click", tab=tab, selector=SELECTORS["sidebar_expand"], say=say)
            self.sleep(1.5)
            tree = self.bridge.cmd(
                "outline", tab=tab, selector="body", depth=40, limit=6000, say=say
            )["value"]
            names: list[str] = []
            for n in nodes(tree):
                name = _attrs(n).get(SELECTORS["project_label"])
                if name and name not in names:
                    names.append(name)
            return names
        finally:
            with contextlib.suppress(Exception):
                self.close(tab, say)

    # -- transcript (§6.6) --------------------------------------------------------------------

    def _show_mermaid_sources(self, tab: int, say: str) -> None:
        for _ in range(30):
            try:
                self.bridge.cmd("outline", tab=tab, selector=SELECTORS["mermaid"], depth=0, say=say)
            except ChatError:
                return
            self.bridge.cmd(
                "press", tab=tab, selector=SELECTORS["mermaid_options"], key="Enter", say=say
            )
            self.sleep(0.5)
            for k in range(1, 8):
                item = SELECTORS["chat_menu_item"].format(k=k)
                if self._text(tab, item, say).strip().startswith("Show source"):
                    self.bridge.cmd("press", tab=tab, selector=item, key="Enter", say=say)
                    break
            else:
                with contextlib.suppress(ChatError):
                    self.bridge.cmd("press", tab=tab, key="Escape", say=say)
                return
            self.sleep(0.5)

    def _blocks(self, tab: int, root: str, node: dict[str, Any], say: str) -> list[Block]:
        """The parts of one answer entry: the children of each `[data-dil-response]`."""
        blocks: list[Block] = []

        def walk(n: dict[str, Any], steps: list[int]) -> None:
            if _has("data-dil-response")(n):
                for i, part in enumerate(n.get("kids", ()) or (), 1):
                    if not part.get("len"):
                        continue
                    sel = _path(root, [*steps, i])
                    kind = _kind(part)
                    if kind is Kind.CODE:
                        to_code = _find(part, _has("data-code-block")) or []
                        lang = _attrs(_at(part, to_code)).get("data-language", "")
                        code_sel = _path(sel, to_code)
                        if _find(part, lambda x: x.get("tag") == "pre") is not None:
                            text = self._text(tab, code_sel + " pre", say)
                        else:
                            text = strip_code_chrome(self._text(tab, code_sel, say), lang)
                        blocks.append(Block(Kind.CODE, text.rstrip("\n"), lang))
                    elif kind is Kind.TABLE:
                        rows = []
                        for steps_to_row in _all(part, lambda x: x.get("tag") == "tr"):
                            row_sel = _path(sel, steps_to_row)
                            row = _at(part, steps_to_row)
                            cells = [
                                self._text(tab, _path(row_sel, [c]), say).strip()
                                for c, cell in enumerate(row.get("kids", ()) or (), 1)
                                if cell.get("tag") in ("td", "th")
                            ]
                            rows.append("\t".join(c.replace("\n", " ") for c in cells))
                        text = "\n".join(rows) or self._text(tab, sel, say).strip()
                        if text:
                            blocks.append(Block(kind, text))
                    else:
                        text = self._text(tab, sel, say).strip()
                        if text:
                            blocks.append(Block(kind, text))
                return
            for i, kid in enumerate(n.get("kids", ()) or (), 1):
                walk(kid, [*steps, i])

        walk(node, [])
        return blocks

    def _turn_key(self, tab: int, k: int, say: str) -> str | None:
        """The key of the k-th turn in the page, or None when there is none."""
        try:
            tree = self.bridge.cmd(
                "outline", tab=tab, selector=SELECTORS["turn"].format(k=k), depth=1, say=say
            )["value"]
        except ChatError:
            return None
        kids = tree.get("kids", ()) or ()
        return next((_attrs(n).get("data-turn-key") for n in kids if _attrs(n)), None) or f"#{k}"

    def _scroll_to(self, tab: int, k: int, say: str, *, end: bool = False) -> None:
        """Turn k into view; with `end`, the conversation one screenful on from it instead."""
        with contextlib.suppress(ChatError):
            if end:
                self.bridge.cmd(
                    "scroll", tab=tab, selector=SELECTORS["conversation"], y=2500, say=say
                )
            else:
                self.bridge.cmd("scroll", tab=tab, selector=SELECTORS["turn"].format(k=k), say=say)
        self.sleep(0.8)

    def _turn_keys(self, tab: int, say: str) -> list[str]:
        keys: list[str] = []
        while (key := self._turn_key(tab, len(keys) + 1, say)) is not None:
            keys.append(key)
        return keys

    def transcript(self, tab: int, say: str) -> list[Entry]:
        """The whole conversation shown in `tab` (S3.3d). The page keeps only the turns near the
        visible part (§6.6): it is walked from the first turn down, each turn found by its key,
        scrolled into view and read once."""
        for _ in range(100):  # up to the first turn
            first = self._turn_key(tab, 1, say)
            self._scroll_to(tab, 1, say)
            if first is None or self._turn_key(tab, 1, say) == first:
                break
        entries: list[Entry] = []
        seen: set[str] = set()
        stale = 0
        for _ in range(2000):
            keys = self._turn_keys(tab, say)
            todo = [k for k in keys if k not in seen]
            if not todo:
                if not keys or stale >= 4:
                    break
                stale += 1  # the end of the last turn into view: the page mounts the next ones
                self._scroll_to(tab, len(keys), say, end=True)
                continue
            stale = 0
            self._scroll_to(tab, keys.index(todo[0]) + 1, say)
            keys = self._turn_keys(tab, say)
            if todo[0] not in keys:
                continue
            turn = SELECTORS["turn"].format(k=keys.index(todo[0]) + 1)
            self._show_mermaid_sources(tab, say)
            entries.extend(self._turn(tab, turn, say))
            seen.add(todo[0])
        return entries

    def _turn(self, tab: int, turn: str, say: str) -> list[Entry]:
        """The entries of one turn; a turn whose structure cannot be read is kept as its text."""
        entries: list[Entry] = []
        root = f"{turn} {SELECTORS['turn_entries']}"
        try:
            tree = self.bridge.cmd(
                "outline", tab=tab, selector=root, depth=60, limit=8000, say=say
            )["value"]
        except ChatError:
            text = self._text(tab, turn, say).strip()
            return [Entry(Role.ACTIVITY, (Block(Kind.TEXT, text),))] if text else []
        for j, wrap in enumerate(tree.get("kids", ()) or (), 1):
            if not wrap.get("len"):
                continue
            sel = _path(root, [j])
            key = next(
                (_attrs(n).get("data-transcript-key", "") for n in nodes(wrap)
                 if "data-transcript-key" in _attrs(n)),
                "",
            )  # fmt: skip
            if key.startswith("user-message"):
                text = self._text(tab, sel + " [data-user-message-bubble]", say).strip()
                entries.append(Entry(Role.PROMPT, (Block(Kind.TEXT, text),)))
            elif _find(wrap, _has("data-chatgpt-assistant-response")) is not None:
                blocks = self._blocks(tab, sel, wrap, say)
                if not blocks:
                    blocks = [Block(Kind.TEXT, self._text(tab, sel, say).strip())]
                entries.append(Entry(Role.ANSWER, tuple(blocks)))
            else:
                text = self._text(tab, sel, say).strip()
                if text:
                    entries.append(Entry(Role.ACTIVITY, (Block(Kind.TEXT, text),)))
        return entries

    def remove(self, tab: int, how: str, say: str) -> None:
        """Archive or delete the conversation shown in `tab` (SPEC §6.5, S3.3c)."""
        self._chat_menu_item(tab, "Archive" if how == "archive" else "Delete", say)
        if how == "delete":
            try:
                self._wait(tab, "delete_dialog", 5000, say)
            except ChatError as e:
                raise ChatError("the delete confirmation did not open") from e
            label = self._text(tab, SELECTORS["delete_confirm"], say).strip()
            if label != "Delete chat":
                raise ChatError(f"the confirmation button reads {label!r}, not 'Delete chat'")
            self.bridge.cmd("click", tab=tab, selector=SELECTORS["delete_confirm"], say=say)
        if not self._url_becomes(tab, lambda u: "/c/" not in u):
            raise ChatError(f"the chat was not {how}d")

    def _chat_menu_item(self, tab: int, name: str, say: str) -> None:
        self.bridge.cmd("press", tab=tab, selector=SELECTORS["chat_menu"], key="Enter", say=say)
        for _ in range(3):  # a menu still drawing reads as empty: look again
            self.sleep(0.5)
            for k in range(1, 16):
                item = SELECTORS["chat_menu_item"].format(k=k)
                text = self._text(tab, item, say)
                if text.strip().splitlines()[:1] == [name]:
                    self.bridge.cmd("press", tab=tab, selector=item, key="Enter", say=say)
                    return
        self.bridge.cmd("press", tab=tab, key="Escape", say=say)
        raise ChatError(f"{name} not in the chat menu")

    def _url_becomes(self, tab: int, good: Callable[[str], bool], seconds: float = 10) -> bool:
        for _ in range(int(seconds * 2)):
            if good(self._url(tab)):
                return True
            self.sleep(0.5)
        return good(self._url(tab))

    def close(self, tab: int, say: str) -> None:
        self.bridge.cmd("close", tab=tab, say=say)

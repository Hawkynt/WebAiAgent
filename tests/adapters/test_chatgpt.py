"""SPEC §5.2, §6.2, §6.3 — reading and steering chatgpt.com, against a scripted bridge.

The trees are cut down from outlines of chatgpt.com taken 2026-12-13.
"""

from typing import Any

import pytest

from web_ai_agent.adapters.chatgpt import SELECTORS, ChatGpt, answer_id
from web_ai_agent.domain.supervision import Look
from web_ai_agent.ports import BridgeUnreachable, ChatError, TabMissing, UsageLimited

FORM = {
    "tag": "form",
    "attrs": ["data-chatgpt-composer="],
    "kids": [
        {"tag": "div", "cls": "ProseMirror", "attrs": ["role=textbox", "data-composer-markdown="]}
    ],
}
FORM_2026_12_20 = {  # outline of chatgpt.com's composer form, 2026-12-20 (SPEC §6.2 note 2)
    "tag": "form",
    "attrs": ["data-composer-placement=thread", "data-thread-find-composer=true"],
    "kids": [
        {"tag": "div", "cls": "ProseMirror", "attrs": ["role=textbox", "data-composer-markdown="]},
        {"tag": "button", "attrs": ["data-composer-primary-action=", "aria-label=Send"]},
    ],
}
TURN_DONE = {
    "tag": "div",
    "attrs": ["data-virtualized-turn="],
    "kids": [
        {"tag": "div", "attrs": ["data-turn-key=bbb21631-54e3-4f4b-ba49-85d5c9aeb44d"]},
        {
            "tag": "div",
            "attrs": [
                "data-final-response=",
                "data-chatgpt-assistant-response=",
                "data-chatgpt-search-message-ids=29c1d4e5-cf7b-461d-8d28-89c10825e48b 29c",
            ],
        },
    ],
}
TURN_PENDING = {
    "tag": "div",
    "attrs": ["data-virtualized-turn="],
    "kids": [{"tag": "div", "attrs": ["data-turn-key=ccc"]}],
}
FINAL = TURN_DONE["kids"][1]
NOT_FOUND = ChatError


class Script:
    """A bridge whose answers are keyed by (command, selector)."""

    def __init__(self, answers: dict[tuple[str, str | None], Any]) -> None:
        self.answers = answers
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def cmd(self, name: str, **args: Any) -> dict[str, Any]:
        self.calls.append((name, args))
        key = (name, args.get("selector"))
        answer = self.answers.get(key, self.answers.get((name, None), {"ok": True}))
        if isinstance(answer, type) and issubclass(answer, Exception):
            raise answer(f"not found: {args.get('selector')}")
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]


def page(
    *,
    form: Any = FORM,
    turn: Any = TURN_DONE,
    final: Any = FINAL,
    retry: bool = False,
    stop: bool = False,
    text: str = "done",
    extra: dict[tuple[str, str | None], Any] | None = None,
) -> Script:
    answers: dict[tuple[str, str | None], Any] = {
        ("tabs", None): {"tabs": [{"id": 9, "url": "https://chatgpt.com/c/abc"}]},
        ("outline", SELECTORS["form"]): {"value": form} if form else NOT_FOUND,
        ("outline", SELECTORS["last_turn"]): {"value": turn} if turn else NOT_FOUND,
        ("outline", SELECTORS["last_answer"]): {"value": final} if final else NOT_FOUND,
        ("outline", SELECTORS["turn_retry"]): {"value": {"tag": "button"}} if retry else NOT_FOUND,
        ("outline", SELECTORS["stop"]): {"value": {"tag": "button"}} if stop else NOT_FOUND,
        ("outline", SELECTORS["signed_out"]): NOT_FOUND,
        ("text", SELECTORS["last_answer"]): {"value": text},
        ("text", SELECTORS["last_turn"]): {"value": text},
    }
    answers.update(extra or {})
    return Script(answers)


def test_the_answer_id_is_the_first_message_id_of_the_final_response() -> None:
    assert answer_id(FINAL, TURN_DONE) == "29c1d4e5-cf7b-461d-8d28-89c10825e48b"
    assert answer_id(None, TURN_PENDING) == ""
    assert answer_id(None, None) == ""


def test_a_final_response_without_message_ids_falls_back_to_the_turn_key() -> None:
    final = {"tag": "div", "attrs": ["data-final-response="]}
    assert answer_id(final, TURN_DONE) == "bbb21631-54e3-4f4b-ba49-85d5c9aeb44d"


def test_the_answer_is_found_even_when_the_turn_is_too_large_to_outline_whole() -> None:
    # A long turn of tool activity can exhaust the outline's element limit before its answer.
    truncated = {"tag": "div", "attrs": ["data-virtualized-turn="], "more": 3}
    o = ChatGpt(page(turn=truncated)).observe(9, "s")
    assert o.answer_id.startswith("29c1d4e5")


def test_an_idle_session_reports_its_newest_answer_and_url() -> None:
    o = ChatGpt(page()).observe(9, "s")
    assert o.look is Look.IDLE
    assert o.answer_id.startswith("29c1d4e5")
    assert o.last_answer == "done"
    assert o.url == "https://chatgpt.com/c/abc"


def test_an_answer_that_began_without_its_text_is_told_apart_from_none_S5_5a() -> None:
    # PNGCrushCS #1499, 2026-12-13: the turn ended with a bare mark, no final response in it.
    sent = page(turn=TURN_PENDING, final=None, text="You said:\nWork on it.")
    o = ChatGpt(sent).observe(9, "s")
    assert (o.look, o.answer_id, o.begun, o.blank) == (Look.IDLE, "", "", False)
    began = page(turn=TURN_PENDING, final=None, text="You said:\nWork on it.\nChatGPT said:\n")
    o = ChatGpt(began).observe(9, "s")
    assert (o.look, o.answer_id, o.begun, o.blank) == (Look.IDLE, "", "ccc#1", True)


def test_a_second_answer_in_the_same_turn_is_another_begun_answer_S5_5a() -> None:
    first = "You said:\nGo.\nChatGPT said:\nStatus: working\n"
    before = ChatGpt(page(text=first)).observe(9, "s")
    again = first + "You said:\nGo on.\n"
    assert ChatGpt(page(text=again)).observe(9, "s").begun == before.begun  # only our message
    after = ChatGpt(page(text=again + "ChatGPT said:\n")).observe(9, "s")
    assert after.answer_id == before.answer_id  # the newest final response is still the old one
    assert after.begun != before.begun
    assert after.blank


def test_every_look_at_a_turn_names_the_answer_begun_S5_5a() -> None:
    # A follow-up can be sent after any of them: what had begun before must not count as its answer.
    text = "You said:\nGo.\nChatGPT said:\nSomething went wrong"
    failed = ChatGpt(page(turn=TURN_PENDING, final=None, text=text)).observe(9, "s")
    assert (failed.look, failed.begun) == (Look.ERROR, "ccc#1")
    running = ChatGpt(page(turn=TURN_PENDING, final=None, text=text, stop=True)).observe(9, "s")
    assert (running.look, running.begun) == (Look.GENERATING, "ccc#1")


def test_a_stop_control_means_generating() -> None:
    assert ChatGpt(page(stop=True)).observe(9, "s").look is Look.GENERATING


def test_no_composer_but_the_signed_out_prompt_means_logged_out() -> None:
    script = page(
        form=None, extra={("outline", SELECTORS["signed_out"]): {"value": {"tag": "textarea"}}}
    )
    assert ChatGpt(script).observe(9, "s").look is Look.LOGGED_OUT


def test_no_composer_otherwise_means_loading() -> None:
    assert ChatGpt(page(form=None)).observe(9, "s").look is Look.LOADING


def test_a_turn_without_an_answer_showing_an_error_is_an_error() -> None:
    o = ChatGpt(page(turn=TURN_PENDING, final=None, text="Something went wrong. Retry")).observe(
        9, "s"
    )
    assert o.look is Look.ERROR


def test_a_retry_control_in_the_last_turn_is_offered() -> None:
    o = ChatGpt(page(turn=TURN_PENDING, final=None, retry=True, text="")).observe(9, "s")
    assert o.look is Look.ERROR
    assert o.can_retry


def test_a_notice_that_mentions_usage_limits_is_no_limit_S5_10() -> None:
    text = (
        "Status: working\nSwitched to 6.2 Sol High for a more complex task\nSettings\n"
        "Advanced models help ChatGPT do more for you, but you may reach your usage limits sooner."
    )
    script = page(turn=TURN_PENDING, final=None, text=text)
    assert ChatGpt(script).observe(9, "s").look is not Look.RATE_LIMITED


def test_a_usage_limit_is_rate_limited() -> None:
    text = "You've reached your usage limit for GPT. Try again later."
    script = page(turn=TURN_PENDING, final=None, text=text)
    assert ChatGpt(script).observe(9, "s").look is Look.RATE_LIMITED


@pytest.mark.parametrize(
    ("error", "look"),
    [(TabMissing("No tab with id"), Look.TAB_MISSING), (BridgeUnreachable("x"), Look.UNREACHABLE)],
)
def test_bridge_failures_become_looks(error: Exception, look: Look) -> None:
    assert ChatGpt(Script({("tabs", None): error})).observe(9, "s").look is look


def test_a_chat_is_opened_prepared_and_prompted_without_coming_to_the_front_S6_1b() -> None:
    script = page(
        extra={
            ("open", None): {"tab": 9},
            ("type", SELECTORS["composer"]): {"ok": True, "value": "hello"},
            ("text", SELECTORS["composer"]): {"value": "hello"},
        }
    )
    chat = ChatGpt(script)
    tab = chat.open(None, "s")
    chat.attach_connector(tab, "s")
    chat.send(tab, "hello", "s", clear=False)
    chat.reopen("https://chatgpt.com/c/abc", "s")
    opened = [(a["url"], a.get("background")) for n, a in script.calls if n == "open"]
    assert opened == [("https://chatgpt.com/", True), ("https://chatgpt.com/c/abc", True)]
    assert "activate" not in [n for n, _ in script.calls]


def test_attaching_the_connector_clicks_the_menu_then_the_github_item() -> None:
    script = page(extra={("outline", SELECTORS["github_attached"]): NOT_FOUND})
    ChatGpt(script).attach_connector(9, "s")
    clicks = [a["selector"] for n, a in script.calls if n == "click"]
    assert clicks == [SELECTORS["add_menu"], SELECTORS["github_item"]]


def test_a_missing_connector_fails_loudly_and_closes_the_menu() -> None:
    script = page(
        extra={
            ("outline", SELECTORS["github_attached"]): NOT_FOUND,
            ("wait", SELECTORS["github_item"]): ChatError("timeout"),
        }
    )
    with pytest.raises(ChatError, match="GitHub connector not found"):
        ChatGpt(script).attach_connector(9, "s")
    assert ("press", {"tab": 9, "key": "Escape", "say": "s"}) in script.calls


def test_sending_types_into_the_composer_and_clicks_send() -> None:
    script = page(
        extra={
            ("type", SELECTORS["composer"]): {"ok": True, "value": "hello\nworld"},
            ("text", SELECTORS["composer"]): {"value": "GitHub hello\nworld"},
        }
    )
    ChatGpt(script).send(9, "hello\nworld", "s", clear=False)
    names = [(n, a.get("selector")) for n, a in script.calls]
    assert ("type", SELECTORS["composer"]) in names
    assert names[-1] == ("click", SELECTORS["send"])
    typed = next(a for n, a in script.calls if n == "type")
    assert typed["value"] == "hello\nworld"
    assert typed["clear"] is False


def test_a_conversation_whose_turns_have_not_rendered_yet_is_loading() -> None:
    # chatgpt.com 2026-12-13: the composer appears ~35 s before the turns of a reopened chat.
    assert ChatGpt(page(turn=None, final=None)).observe(9, "s").look is Look.LOADING


def test_a_new_chat_without_turns_is_idle() -> None:
    script = page(
        turn=None, extra={("tabs", None): {"tabs": [{"id": 9, "url": "https://chatgpt.com/"}]}}
    )
    assert ChatGpt(script).observe(9, "s").look is Look.IDLE


def test_clearing_is_its_own_step_because_type_with_clear_drops_the_text() -> None:
    # Bridge `type` with clear=True on chatgpt.com 2026-12-13 empties the editor, drops the value.
    script = page(extra={("type", SELECTORS["composer"]): {"ok": True, "value": "hello"}})
    ChatGpt(script).send(9, "hello", "s")
    typed = [a for n, a in script.calls if n == "type"]
    assert [(a["value"], a["clear"]) for a in typed] == [("", True), ("hello", False)]


def test_text_that_did_not_arrive_in_the_composer_fails_loudly() -> None:
    script = page(extra={("type", SELECTORS["composer"]): {"ok": True, "value": "\n"}})
    with pytest.raises(ChatError, match="could not enter"):
        ChatGpt(script).send(9, "hello", "s")
    assert not any(n == "click" and a.get("selector") == SELECTORS["send"] for n, a in script.calls)


class Picker(Script):
    """The model picker of chatgpt.com 2026-12-17: a 5-step slider and a model list that starts
    with a section label and two spans; the menu may miss the first click."""

    LEVELS: tuple[str, ...] = ("Instant", "Medium", "High", "Light", "Medium")
    LIST = SELECTORS["model_items"]

    def __init__(
        self,
        level: int = 2,
        models: tuple[str, ...] = ("Default", "GPT-6.2 Sol", "GPT-6 Luna"),
        misses: int = 0,
        closes_after: int | None = None,
    ) -> None:
        super().__init__({})
        self.level = level
        self.models = models
        self.chosen = models[0]
        self.misses = misses
        self.open = False
        self.closes_after = closes_after  # presses before the menu closes once by itself

    def _items(self) -> dict[str, str]:
        return {f"{self.LIST} > :nth-child({k + 4})": m for k, m in enumerate(self.models)}

    def cmd(self, name: str, **args: Any) -> dict[str, Any]:
        self.calls.append((name, args))
        sel = args.get("selector")
        if name == "click" and sel == SELECTORS["picker"]:
            self.open = self.misses == 0
            self.misses = max(0, self.misses - 1)
        if name == "wait" and sel == SELECTORS["thinking_slider"] and not self.open:
            raise ChatError(f"not found: {sel}")
        if name == "press" and sel == SELECTORS["thinking_slider"]:
            if self.closes_after is not None:
                self.closes_after -= 1
                if self.closes_after < 0:
                    self.open, self.closes_after = False, None
            if not self.open:
                raise ChatError(f"not found: {sel}")
            step = {"ArrowLeft": -1, "ArrowRight": 1}.get(args["key"], 0)
            self.level = max(0, min(len(self.LEVELS) - 1, self.level + step))
        if name == "text" and sel == SELECTORS["picker_status"]:
            n = len(self.LEVELS)
            return {"value": f"{self.LEVELS[self.level]}, {self.level + 1} of {n}."}
        if name == "text" and sel == SELECTORS["picker_menu"]:
            return {"value": getattr(self, "menu_text", "")}
        if name == "outline" and sel == self.LIST:
            label = {"tag": "div", "attrs": ["data-menu-section-label=true"]}
            radio = {"tag": "div", "attrs": ["role=menuitemradio"]}
            span = {"tag": "span"}
            return {"value": {"kids": [label, span, span, *[radio] * len(self.models)]}}
        items = self._items()
        if sel in items:
            if name == "text":
                return {"value": items[sel] + "\nLeaving on December 23"}
            if name == "click":
                self.chosen = items[sel]
                self.open = False  # picking a model closes the menu
        if name == "press" and args.get("key") == "Escape":
            self.open = False
        return {"ok": True}


def test_thinking_is_stepped_until_the_status_names_the_level() -> None:
    picker = Picker(level=2)
    ChatGpt(picker, sleep=lambda _s: None).choose(9, None, "instant", "s")
    assert picker.level == 0
    assert ("press", {"tab": 9, "key": "Escape", "say": "s"}) in picker.calls


def test_an_unknown_thinking_level_fails_loudly() -> None:
    with pytest.raises(ChatError, match=r"thinking level ultra not offered \(instant, medium"):
        ChatGpt(Picker(), sleep=lambda _s: None).choose(9, None, "ultra", "s")


def test_a_model_is_clicked_by_its_name_in_the_list() -> None:
    picker = Picker()
    ChatGpt(picker, sleep=lambda _s: None).choose(9, "GPT-6", None, "s")
    assert picker.chosen == "GPT-6 Luna"  # not GPT-6.2 Sol
    clicks = [a.get("selector") for n, a in picker.calls if n == "click"]
    assert clicks == [
        SELECTORS["picker"],
        SELECTORS["model_list"],
        f"{Picker.LIST} > :nth-child(6)",
    ]


def test_the_full_model_name_matches_too_S6_4() -> None:
    picker = Picker()
    ChatGpt(picker, sleep=lambda _s: None).choose(9, "GPT-6.2 Sol", None, "s")
    assert picker.chosen == "GPT-6.2 Sol"


def test_a_picker_that_missed_the_first_click_is_clicked_again_S6_4() -> None:
    picker = Picker(misses=1)
    ChatGpt(picker, sleep=lambda _s: None).choose(9, "GPT-6.2", "high", "s")
    assert picker.chosen == "GPT-6.2 Sol" and picker.level == 2


def test_a_picker_that_never_opens_fails_loudly_S6_4() -> None:
    with pytest.raises(ChatError, match="model picker did not open"):
        ChatGpt(Picker(misses=9), sleep=lambda _s: None).choose(9, "GPT-6.2", None, "s")


def test_a_new_tab_without_a_composer_is_closed_S6_4() -> None:
    script = Script({("open", None): {"tab": 5}, ("wait", SELECTORS["composer"]): ChatError})
    with pytest.raises(ChatError, match="composer not found"):
        ChatGpt(script).open(None, "s")
    assert ("close", {"tab": 5, "say": "s"}) in script.calls


def test_an_unknown_model_fails_loudly_and_closes_the_menu() -> None:
    picker = Picker()
    with pytest.raises(ChatError, match="model GPT-9 not offered"):
        ChatGpt(picker, sleep=lambda _s: None).choose(9, "GPT-9", None, "s")
    assert picker.calls[-1][0] == "press"


def test_choosing_nothing_touches_nothing() -> None:
    picker = Picker()
    ChatGpt(picker, sleep=lambda _s: None).choose(9, None, None, "s")
    assert picker.calls == []


class ChatPage(Script):
    """A conversation on chatgpt.com 2026-12-13: its title menu, the delete dialog, projects."""

    def __init__(self, projects: tuple[str, ...] = ("AI Experiments",)) -> None:
        super().__init__({})
        self.MENU = {
            1: "Rename\nR",
            2: "Pin\nP",
            3: "Lock",
            4: "Share",
            5: "Archive\nA",
            6: "Delete",
        }
        self.url = "https://chatgpt.com/c/abc"
        self.menu_open = False
        self.dialog_open = False
        self.projects = projects
        self.collapsed = False

    def cmd(self, name: str, **args: Any) -> dict[str, Any]:
        self.calls.append((name, args))
        sel = str(args.get("selector") or "")
        if name == "tabs":
            return {"tabs": [{"id": 9, "url": self.url}]}
        if name == "press" and sel == SELECTORS["chat_menu"]:
            self.menu_open = True
            return {"ok": True}
        if "menuitem" in sel:
            k = next((k for k in self.MENU if sel == SELECTORS["chat_menu_item"].format(k=k)), 0)
            if not self.menu_open or not k:
                raise ChatError(f"not found: {sel}")
            if name == "text":
                return {"value": self.MENU[k]}
            if name == "press":
                self.menu_open = False
                if self.MENU[k].startswith("Archive"):
                    self.url = "https://chatgpt.com/"
                else:
                    self.dialog_open = True
            return {"ok": True}
        if sel == SELECTORS["delete_confirm"]:
            if not self.dialog_open:
                raise ChatError(f"not found: {sel}")
            if name == "text":
                return {"value": "Delete chat"}
            if name == "click":
                self.dialog_open, self.url = False, "https://chatgpt.com/"
            return {"ok": True}
        if name == "wait" and sel == SELECTORS["delete_dialog"] and not self.dialog_open:
            raise ChatError("timeout")
        if name == "click" and sel == SELECTORS["sidebar_expand"]:
            self.collapsed = False
            return {"ok": True}
        if sel.startswith('button[aria-label="New chat in '):
            label = sel.split('"')[1].removeprefix("New chat in ")
            if self.collapsed or label not in self.projects:
                raise ChatError(f"not found: {sel}")
            if name == "outline":
                return {"value": {"tag": "button"}}
                raise ChatError(f"not found: {sel}")
            self.url = "https://chatgpt.com/g/g-p-683576b85d30-ai-experiments/project"
        return {"ok": True}


def test_archiving_picks_the_menu_item_by_its_name_S6_5() -> None:
    chat = ChatPage()
    ChatGpt(chat, sleep=lambda s: None).remove(9, "archive", "s")
    assert chat.url == "https://chatgpt.com/"
    pressed = [a["selector"] for n, a in chat.calls if n == "press"]
    assert pressed == [SELECTORS["chat_menu"], SELECTORS["chat_menu_item"].format(k=5)]


def test_deleting_confirms_only_the_button_that_reads_delete_chat_S6_5() -> None:
    chat = ChatPage()
    ChatGpt(chat, sleep=lambda s: None).remove(9, "delete", "s")
    assert chat.url == "https://chatgpt.com/"
    assert ("click", {"tab": 9, "selector": SELECTORS["delete_confirm"], "say": "s"}) in chat.calls


def test_a_confirm_button_with_other_text_is_not_clicked_S6_5() -> None:
    chat = ChatPage()
    real = chat.cmd

    def odd(name: str, **args: Any) -> dict[str, Any]:
        if name == "text" and args.get("selector") == SELECTORS["delete_confirm"]:
            return {"value": "Cancel"}
        return real(name, **args)

    chat.cmd = odd  # type: ignore[method-assign]
    with pytest.raises(ChatError, match="Delete chat"):
        ChatGpt(chat, sleep=lambda s: None).remove(9, "delete", "s")
    assert chat.url == "https://chatgpt.com/c/abc"


def test_a_menu_still_drawing_is_read_again_before_giving_up_S6_5() -> None:
    chat = ChatPage()
    real = chat.cmd
    late = {"reads": 0}

    def slow(name: str, **args: Any) -> dict[str, Any]:
        if name == "text" and "menuitem" in str(args.get("selector")) and late["reads"] < 15:
            late["reads"] += 1  # the first pass over the menu finds nothing yet
            raise ChatError("not found")
        return real(name, **args)

    chat.cmd = slow  # type: ignore[method-assign]
    ChatGpt(chat, sleep=lambda s: None).remove(9, "delete", "s")
    assert chat.url == "https://chatgpt.com/"


def test_a_missing_menu_item_fails_loudly() -> None:
    chat = ChatPage()
    chat.MENU = {1: "Rename"}
    with pytest.raises(ChatError, match="Archive not in the chat menu"):
        ChatGpt(chat, sleep=lambda s: None).remove(9, "archive", "s")


def test_a_chat_opens_in_the_named_project_S3_3b() -> None:
    chat = ChatPage()
    ChatGpt(chat, sleep=lambda s: None).enter_project(9, "AI Experiments", "s")
    assert "/g/g-p-" in chat.url


def test_an_unknown_project_fails_loudly_S3_3b() -> None:
    with pytest.raises(ChatError, match="project Nope not found"):
        ChatGpt(ChatPage(), sleep=lambda s: None).enter_project(9, "Nope", "s")


def test_quotes_in_a_project_name_cannot_break_the_selector() -> None:
    chat = ChatPage(projects=('Say "hi"',))
    with pytest.raises(ChatError):
        ChatGpt(chat, sleep=lambda s: None).enter_project(9, 'Say "hi"', "s")
    clicked = [a["selector"] for n, a in chat.calls if n == "click"]
    assert 'button[aria-label="New chat in Say \\"hi\\""]' in clicked


def test_a_collapsed_sidebar_is_expanded_to_reach_the_project_S6_5() -> None:
    chat = ChatPage()
    chat.collapsed = True
    ChatGpt(chat, sleep=lambda s: None).enter_project(9, "AI Experiments", "s")
    clicked = [a["selector"] for n, a in chat.calls if n == "click"]
    assert clicked == [
        SELECTORS["sidebar_expand"],
        'button[aria-label="New chat in AI Experiments"]',
    ]
    assert "/g/g-p-" in chat.url


class Composer(Script):
    """A new-chat composer that starts with a draft from another tab (chatgpt.com 2026-12-13)."""

    def __init__(self, draft: str, sticky: bool = False) -> None:
        super().__init__({})
        self.content = draft
        self.sticky = sticky  # the draft comes back however often it is cleared

    def cmd(self, name: str, **args: Any) -> dict[str, Any]:
        self.calls.append((name, args))
        sel = args.get("selector")
        if name == "outline" and sel in (SELECTORS["stop"], SELECTORS["github_attached"]):
            raise ChatError(f"not found: {sel}")
        if name == "type" and sel == SELECTORS["composer"]:
            if args.get("clear"):
                self.content = "Reply ok " if self.sticky else ""
            self.content += args["value"]
            return {"ok": True, "value": self.content[:80]}
        if name == "click" and sel == SELECTORS["github_item"]:
            self.content = "GitHub " + self.content
        if name == "text" and sel == SELECTORS["composer"]:
            return {"value": self.content}
        return {"ok": True}


def test_a_new_chat_is_emptied_before_the_connector_is_attached() -> None:
    composer = Composer("prompt of another task")
    ChatGpt(composer, sleep=lambda s: None).attach_connector(9, "s")
    assert composer.content == "GitHub "


def test_a_stray_draft_before_the_prompt_is_cleared_and_the_prompt_retyped() -> None:
    composer = Composer("GitHub other task\n")
    ChatGpt(composer, sleep=lambda s: None).send(9, "my\nprompt", "s", clear=False)
    assert composer.content == "GitHub my\nprompt"
    assert composer.calls[-1] == ("click", {"tab": 9, "selector": SELECTORS["send"], "say": "s"})


def test_a_draft_that_keeps_coming_back_fails_loudly_and_nothing_is_sent() -> None:
    composer = Composer("GitHub other task\n", sticky=True)
    with pytest.raises(ChatError, match="holds other text"):
        ChatGpt(composer, sleep=lambda s: None).send(9, "my prompt", "s", clear=False)
    assert ("click", {"tab": 9, "selector": SELECTORS["send"], "say": "s"}) not in composer.calls


def test_the_editor_adding_a_space_is_not_other_text() -> None:
    # chatgpt.com 2026-12-13: the composer read back held one space the prompt did not.
    composer = Composer("")
    real = composer.cmd

    def spaced(name: str, **args: Any) -> dict[str, Any]:
        if name == "text" and args.get("selector") == SELECTORS["composer"]:
            return {"value": "GitHub " + composer.content.replace("a.b", "a. b")}
        return real(name, **args)

    composer.cmd = spaced  # type: ignore[method-assign]
    ChatGpt(composer, sleep=lambda s: None).send(9, "a.b c", "s", clear=False)
    assert composer.calls[-1][1].get("selector") == SELECTORS["send"]


def test_the_answer_is_the_whole_reply_not_its_first_part() -> None:
    # chatgpt.com 2026-12-13: an answer with tool calls has several [data-final-response]
    # parts; the first can be a one-line preamble while the report ends the last one.
    turn = (
        "You said:\nWork on it. End with WEBAIAGENT-REPORT {example} END-WEBAIAGENT-REPORT\n\n"
        "ChatGPT said:\n\nI'll check CI first.\n\nDone.\nWEBAIAGENT-REPORT\n{real}\n"
        "END-WEBAIAGENT-REPORT"
    )
    script = page(
        extra={
            ("text", SELECTORS["last_answer"]): {"value": "I'll check CI first."},
            ("text", SELECTORS["last_turn"]): {"value": turn},
        }
    )
    answer = ChatGpt(script).observe(9, "s").last_answer or ""
    assert answer.endswith("{real}\nEND-WEBAIAGENT-REPORT")
    assert "{example}" not in answer


def test_in_one_turn_conversations_the_newest_answer_entry_gives_the_id_S6_3() -> None:
    # chatgpt.com 2026-12-14: the whole conversation is one [data-virtualized-turn]; its
    # [data-turn-transcript] children are the entries, oldest first.
    root = SELECTORS["last_turn"] + " " + SELECTORS["turn_entries"]
    entries = {
        "tag": "div",
        "kids": [{"len": 10}, {"len": 20}, {"len": 10}, {"len": 30}, {"len": 0}, {"len": 9}],
    }

    def final(mid: str) -> dict[str, Any]:
        return {"value": {"tag": "div", "attrs": [f"data-chatgpt-search-message-ids={mid} x"]}}

    script = page(
        extra={
            ("outline", root): {"value": entries},
            ("outline", f"{root} > :nth-child(6) [data-final-response]"): NOT_FOUND,
            ("outline", f"{root} > :nth-child(4) [data-final-response]"): final("new"),
            ("outline", f"{root} > :nth-child(2) [data-final-response]"): final("old"),
        }
    )
    o = ChatGpt(script, sleep=lambda s: None).observe(9, "s")
    assert o.answer_id == "new"


def creating(label: str) -> Script:
    return Script(
        {
            ("tabs", None): {"tabs": [{"id": 9, "url": "https://chatgpt.com/g/g-p-1-new/project"}]},
            ("click", 'button[aria-label="New chat in New one"]'): NOT_FOUND,
            ("text", SELECTORS["project_submit"]): {"value": label},
        }
    )


def test_a_new_project_name_creates_the_project_S3_3b() -> None:
    script = creating("Create project")
    ChatGpt(script, sleep=lambda s: None).enter_project(9, "New one", "s")
    assert (
        "fill",
        {"tab": 9, "selector": SELECTORS["project_name"], "value": "New one", "say": "s"},
    ) in script.calls
    clicked = [a["selector"] for n, a in script.calls if n == "click"]
    assert clicked[-1] == SELECTORS["project_submit"]


def test_a_dialog_button_with_other_text_creates_nothing_S3_3b() -> None:
    script = creating("Cancel")
    with pytest.raises(ChatError, match="project New one not found"):
        ChatGpt(script, sleep=lambda s: None).enter_project(9, "New one", "s")
    assert SELECTORS["project_submit"] not in [
        a.get("selector") for n, a in script.calls if n == "click"
    ]


def test_the_projects_are_read_from_the_sidebar_labels_U4() -> None:
    label = SELECTORS["project_label"]
    tree = {
        "tag": "body",
        "kids": [
            {"tag": "div", "attrs": [f"{label}=GitHub"]},
            {"tag": "div", "attrs": [f"{label}=Work"], "kids": [{"attrs": [f"{label}=Work"]}]},
        ],
    }
    script = Script({("open", None): {"tab": 5}, ("outline", "body"): {"value": tree}})
    assert ChatGpt(script, sleep=lambda s: None).projects("s") == ["GitHub", "Work"]
    assert ("close", {"tab": 5, "say": "s"}) in script.calls


def test_tabs_open_in_the_background_without_raising_the_browser_S6_1() -> None:
    script = Script({("open", None): {"tab": 5}, ("outline", "body"): {"value": {"tag": "body"}}})
    ChatGpt(script, sleep=lambda s: None).projects("s")
    opened = [args for name, args in script.calls if name == "open"]
    assert opened and all(args.get("background") is True for args in opened)


def test_a_conversation_is_copied_turn_by_turn_S3_3d() -> None:
    turn1 = SELECTORS["turn"].format(k=1)
    root = f"{turn1} {SELECTORS['turn_entries']}"
    entries = {
        "tag": "div",
        "kids": [
            {"len": 5, "kids": [{"attrs": ["data-transcript-key=user-message-x-0"]}]},
            {"len": 9, "kids": [{"attrs": ["data-transcript-key=t:suf"]}]},
            {
                "len": 40,
                "kids": [
                    {
                        "attrs": ["data-transcript-key=assistant-item"],
                        "kids": [
                            {
                                "attrs": ["data-chatgpt-assistant-response="],
                                "kids": [
                                    {
                                        "attrs": ["data-dil-response="],
                                        "kids": [
                                            {
                                                "tag": "p",
                                                "len": 5,
                                                "attrs": ["data-d-component=text"],
                                            },
                                            {
                                                "tag": "div",
                                                "len": 20,
                                                "kids": [
                                                    {
                                                        "attrs": [
                                                            "data-code-block=true",
                                                            "data-language=python",
                                                        ],
                                                        "kids": [{"tag": "pre"}],
                                                    }
                                                ],
                                            },
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            },
        ],
    }
    answer = f"{root} > :nth-child(3) > :nth-child(1) > :nth-child(1) > :nth-child(1)"
    script = Script(
        {
            ("outline", turn1): {"value": {"kids": [{"attrs": ["data-turn-key=k1"]}]}},
            ("outline", SELECTORS["turn"].format(k=2)): NOT_FOUND,
            ("outline", SELECTORS["mermaid"]): NOT_FOUND,
            ("outline", root): {"value": entries},
            ("text", f"{root} > :nth-child(1) [data-user-message-bubble]"): {"value": "Hi!"},
            ("text", f"{root} > :nth-child(2)"): {"value": "Worked for 5s"},
            ("text", f"{answer} > :nth-child(1)"): {"value": "Here it is."},
            ("text", f"{answer} > :nth-child(2) > :nth-child(1) pre"): {"value": "print(1)\n"},
        }
    )
    copy = ChatGpt(script, sleep=lambda s: None).transcript(9, "s")
    assert [(e.role.value, [(b.kind.value, b.text, b.lang) for b in e.blocks]) for e in copy] == [
        ("prompt", [("text", "Hi!", "")]),
        ("activity", [("text", "Worked for 5s", "")]),
        ("answer", [("text", "Here it is.", ""), ("code", "print(1)", "python")]),
    ]


def test_a_tab_not_scrolled_to_the_end_is_scrolled_down_before_its_turns_are_read_S6_2() -> None:
    # 2026-12-15: ChatGPT renders only the turns near the scroll position; the newest was missing.
    bridge = page(extra={("outline", SELECTORS["scroll_bottom"]): {"value": {"tag": "button"}}})
    ChatGpt(bridge).observe(9, "s")
    calls = [(n, a.get("selector")) for n, a in bridge.calls]
    click = calls.index(("click", SELECTORS["scroll_bottom"]))
    assert click < calls.index(("outline", SELECTORS["last_turn"]))


def test_a_tab_at_the_end_is_not_scrolled_S6_2() -> None:
    bridge = page(extra={("outline", SELECTORS["scroll_bottom"]): NOT_FOUND})
    ChatGpt(bridge).observe(9, "s")
    assert ("click", SELECTORS["scroll_bottom"]) not in [
        (n, a.get("selector")) for n, a in bridge.calls
    ]


def test_a_chat_at_its_maximum_length_is_full_S5_14() -> None:
    text = (
        "Status: working - https://github.com/o/r/pull/1 - more to do\nYou said:\nThanks! Go on.\n"
        "You've reached the maximum length for this conversation, but you can keep talking by "
        "starting a new chat.\nStart new chat"
    )
    assert ChatGpt(page(text=text)).observe(9, "s").look is Look.FULL


def test_the_model_is_chosen_first_then_the_thinking_in_the_reopened_menu_S6_4() -> None:
    picker = Picker(level=0)
    ChatGpt(picker, sleep=lambda _s: None).choose(9, "GPT-6.2", "high", "s")
    assert picker.chosen == "GPT-6.2 Sol" and picker.level == 2
    clicks = [a.get("selector") for n, a in picker.calls if n == "click"]
    assert clicks.count(SELECTORS["picker"]) == 2
    assert clicks.index(f"{Picker.LIST} > :nth-child(5)") < len(clicks) - 1


def test_a_menu_that_closes_while_stepping_is_opened_again_S6_4() -> None:
    picker = Picker(level=4, closes_after=1)
    ChatGpt(picker, sleep=lambda _s: None).choose(9, None, "high", "s")
    assert picker.level == 2


def test_out_of_usage_in_place_of_the_composer_is_rate_limited_until_its_time_S5_10() -> None:
    from datetime import datetime

    text = (
        "You\u2019re out of usage until 12:37 PM\nUpgrade or add credits for more now, or start a "
        "new Instant chat until usage resets.\nNew chat\nUpgrade"
    )
    script = page(form=None, extra={("text", SELECTORS["usage_limit"]): {"value": text}})
    morning = datetime(2026, 12, 17, 8, 6)
    o = ChatGpt(script, now=lambda: morning).observe(9, "s")
    assert o.look is Look.RATE_LIMITED
    assert o.limit_until == datetime(2026, 12, 17, 12, 38).timestamp()  # a minute to spare
    evening = datetime(2026, 12, 17, 13, 0)
    o = ChatGpt(script, now=lambda: evening).observe(9, "s")
    assert o.limit_until == datetime(2026, 12, 18, 12, 38).timestamp()  # the next 12:37 PM


def test_only_instant_offered_for_another_level_is_the_usage_limit_S5_10() -> None:
    picker = Picker(level=0)
    picker.LEVELS = ("Instant",)
    with pytest.raises(UsageLimited) as no_time:
        ChatGpt(picker, sleep=lambda _s: None).choose(9, None, "high", "s")
    assert no_time.value.until is None


def test_the_picker_names_when_usage_comes_back_S5_10() -> None:
    from datetime import datetime

    picker = Picker(level=0)
    picker.LEVELS = ("Instant",)
    picker.menu_text = "You\u2019re out of usage until 12:37 PM.\n\nUpgrade\nGPT-6.2 Sol"  # type: ignore[attr-defined]
    chat = ChatGpt(picker, sleep=lambda _s: None, now=lambda: datetime(2026, 12, 17, 8, 30))
    with pytest.raises(UsageLimited) as e:
        chat.choose(9, None, "high", "s")
    assert e.value.until == datetime(2026, 12, 17, 12, 38).timestamp()


def test_the_composer_form_of_2026_12_20_is_recognised_S6_2() -> None:
    # The form lost data-chatgpt-composer: form[data-composer-placement][data-thread-find-composer]
    assert "form[data-thread-find-composer]" in SELECTORS["form"].split(", ")
    assert "form[data-chatgpt-composer]" in SELECTORS["form"].split(", ")  # older rollouts


def test_the_composer_form_of_2026_12_20_reads_as_idle_S6_2() -> None:
    o = ChatGpt(page(form=FORM_2026_12_20)).observe(9, "s")
    assert o.look.value == "idle", o

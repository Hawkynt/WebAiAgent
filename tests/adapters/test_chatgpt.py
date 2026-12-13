"""SPEC §5.2, §6.2, §6.3 — reading and steering chatgpt.com, against a scripted bridge.

The trees are cut down from outlines of chatgpt.com taken 2026-12-13.
"""

from typing import Any

import pytest

from web_ai_agent.adapters.chatgpt import SELECTORS, ChatGpt, answer_id
from web_ai_agent.domain.supervision import Look
from web_ai_agent.ports import BridgeUnreachable, ChatError, TabMissing

FORM = {
    "tag": "form",
    "attrs": ["data-chatgpt-composer="],
    "kids": [
        {"tag": "div", "cls": "ProseMirror", "attrs": ["role=textbox", "data-composer-markdown="]}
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
    script = page(extra={("type", SELECTORS["composer"]): {"ok": True, "value": "hello\nworld"}})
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
    """The model picker of chatgpt.com 2026-12-13: a 3-step slider and a model list."""

    LEVELS = ("Instant", "Medium", "High")

    def __init__(self, level: int = 2, models: tuple[str, ...] = ("GPT-6.2", "GPT-6")) -> None:
        super().__init__({})
        self.level = level
        self.models = models
        self.chosen = models[0]

    def cmd(self, name: str, **args: Any) -> dict[str, Any]:
        self.calls.append((name, args))
        sel = args.get("selector")
        if name == "press" and sel == SELECTORS["thinking_slider"]:
            step = {"ArrowLeft": -1, "ArrowRight": 1}.get(args["key"], 0)
            self.level = max(0, min(2, self.level + step))
        if name == "text" and sel == SELECTORS["picker_status"]:
            return {"value": f"{self.LEVELS[self.level]}, {self.level + 1} of 3."}
        items = {SELECTORS["model_item"].format(k=k + 1): m for k, m in enumerate(self.models)}
        if sel and "menuitemradio" in sel:
            if sel not in items:
                raise ChatError(f"not found: {sel}")
            if name == "text":
                return {"value": items[sel] + "\nLeaving on December 23"}
            if name == "click":
                self.chosen = items[sel]
        return {"ok": True}


def test_thinking_is_stepped_until_the_status_names_the_level() -> None:
    picker = Picker(level=2)
    ChatGpt(picker).choose(9, None, "instant", "s")
    assert picker.level == 0
    assert ("press", {"tab": 9, "key": "Escape", "say": "s"}) in picker.calls


def test_an_unknown_thinking_level_fails_loudly() -> None:
    with pytest.raises(ChatError, match="thinking level ultra not offered"):
        ChatGpt(Picker()).choose(9, None, "ultra", "s")


def test_a_model_is_clicked_by_its_exact_name_in_the_list() -> None:
    picker = Picker()
    ChatGpt(picker).choose(9, "GPT-6", None, "s")
    assert picker.chosen == "GPT-6"
    clicks = [a.get("selector") for n, a in picker.calls if n == "click"]
    assert clicks == [
        SELECTORS["picker"],
        SELECTORS["model_list"],
        SELECTORS["model_item"].format(k=2),
    ]


def test_an_unknown_model_fails_loudly_and_closes_the_menu() -> None:
    picker = Picker()
    with pytest.raises(ChatError, match="model GPT-9 not offered"):
        ChatGpt(picker).choose(9, "GPT-9", None, "s")
    assert picker.calls[-1][0] == "press"


def test_choosing_nothing_touches_nothing() -> None:
    picker = Picker()
    ChatGpt(picker).choose(9, None, None, "s")
    assert picker.calls == []

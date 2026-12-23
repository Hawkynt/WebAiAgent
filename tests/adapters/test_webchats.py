"""SPEC §6.1a, §6.7, §6.8 — Gemini and Claude through a scripted bridge."""

from typing import Any

import pytest

from tests.adapters.test_chatgpt import Script
from web_ai_agent.adapters.claude import Claude
from web_ai_agent.adapters.gemini import Gemini
from web_ai_agent.domain.supervision import Look
from web_ai_agent.domain.transcript import Kind, Role
from web_ai_agent.ports import ChatError

NF = ChatError
OWNER, TAB = 5, 9
TABS = {"tabs": [{"id": OWNER, "active": True}, {"id": TAB, "url": "https://claude.ai/chat/a-1"}]}


def no_sleep(_: float) -> None:
    pass


def claude(extra: dict[tuple[str, str | None], Any]) -> tuple[Claude, Script]:
    s = Claude.SELECTORS
    answers: dict[tuple[str, str | None], Any] = {
        ("tabs", None): TABS,
        ("outline", s["composer"]): {"value": {"tag": "div"}},
        ("outline", s["stop"]): NF,
        ("outline", s["rows"]): NF,
        **extra,
    }
    script = Script(answers)
    return Claude(script, sleep=no_sleep), script


def test_typing_brings_the_tab_to_the_front_and_the_owners_tab_back_S6_1a() -> None:
    s = Claude.SELECTORS
    chat, script = claude({("text", s["composer"]): {"value": "Fix it\nplease"}})
    chat.send(TAB, "Fix it\nplease", "say")
    names = [(n, a.get("tab")) for n, a in script.calls if n in ("activate", "click", "type")]
    assert names[0] == ("activate", TAB) and names[-1] == ("activate", OWNER)
    assert ("click", TAB) in names


def test_text_that_did_not_arrive_fails_and_still_gives_the_front_back_S6_1a() -> None:
    chat, script = claude({("text", Claude.SELECTORS["composer"]): {"value": ""}})
    with pytest.raises(ChatError, match="could not enter"):
        chat.send(TAB, "Fix it", "say")
    assert [a.get("tab") for n, a in script.calls if n == "activate"] == [TAB, OWNER]


@pytest.mark.parametrize("provider", [Claude, Gemini])
def test_tabs_are_opened_in_the_background_S6_1b(provider: type[Claude] | type[Gemini]) -> None:
    script = Script({("open", None): {"tab": TAB}})
    chat = provider(script, sleep=no_sleep)
    chat.open(None, "say")
    chat.reopen("https://claude.ai/chat/a-1", "say")
    assert [a.get("background") for n, a in script.calls if n == "open"] == [True, True]
    assert all(n != "activate" for n, _ in script.calls)


def test_observing_never_comes_to_the_front_S6_1a() -> None:
    chat, script = claude({})
    chat.observe(TAB, "say")
    assert all(n != "activate" for n, _ in script.calls)


def test_a_streaming_answer_is_generating_S5_2() -> None:
    s = Claude.SELECTORS
    chat, _ = claude({("outline", s["stop"]): {"value": {"tag": "div"}}})
    assert chat.observe(TAB, "say").look is Look.GENERATING


def row(k: int, who: str, key: str) -> dict[str, Any]:
    inner = {"tag": "div", "attrs": [f"data-testid={who}", f"data-turn-key={key}"]}
    return {
        "tag": "div",
        "attrs": ["data-testid=transcript-row", f"data-index={k}"],
        "kids": [inner],
    }


def test_a_finished_claude_answer_is_the_one_in_the_highest_row_S6_8() -> None:
    s = Claude.SELECTORS
    rows = {
        "tag": "div",
        "kids": [
            row(0, "user-message", "k-0"),
            row(1, "assistant-message", "k-0-hub"),
            row(2, "user-message", "k-1"),
            row(3, "assistant-message", "k-1-hub"),
        ],
    }
    where = s["row"].format(k=3) + " " + s["answer"]
    chat, _ = claude(
        {
            ("outline", s["rows"]): {"value": rows},
            ("text", where): {"value": "All done.\nStatus: patch - x"},
        }
    )
    o = chat.observe(TAB, "say")
    assert (o.look, o.answer_id, o.url) == (Look.IDLE, "k-1-hub", "https://claude.ai/chat/a-1")
    assert o.last_answer.endswith("Status: patch - x")


def test_a_question_just_sent_keeps_the_previous_answer_as_newest_S5_2() -> None:
    s = Claude.SELECTORS
    kids = [row(0, "user-message", "a"), row(1, "assistant-message", "a-h")]
    rows = {"tag": "div", "kids": [*kids, row(2, "user-message", "b")]}
    chat, _ = claude({("outline", s["rows"]): {"value": rows}})
    assert chat.observe(TAB, "say").answer_id == "a-h"


def test_no_composer_is_loading_S5_2() -> None:
    chat, _ = claude({("outline", Claude.SELECTORS["composer"]): NF})
    assert chat.observe(TAB, "say").look is Look.LOADING


def test_gemini_and_claude_refuse_models_and_projects_S3_3g() -> None:
    chat, _ = claude({})
    chat.choose(TAB, None, None, "say")  # nothing asked: nothing done
    with pytest.raises(ChatError, match="model"):
        chat.choose(TAB, "Opus", None, "say")
    with pytest.raises(ChatError, match="projects"):
        chat.enter_project(TAB, "Work", "say")
    with pytest.raises(ChatError, match="not supported"):
        chat.remove(TAB, "delete", "say")


def test_the_transcript_keeps_prompts_answers_and_code_in_page_order_S3_3d() -> None:
    tree = {
        "tag": "main",
        "kids": [
            {"tag": "div", "kids": [{"tag": "div", "attrs": ["data-testid=user-message"]}]},
            {
                "tag": "div",
                "attrs": ["data-testid=assistant-message"],
                "kids": [{"tag": "div", "kids": [{"tag": "pre"}]}],
            },
        ],
    }
    user = "main > :nth-child(1) > :nth-child(1)"
    answer = "main > :nth-child(2)"
    chat, _ = claude(
        {
            ("outline", "main"): {"value": tree},
            ("text", user): {"value": "Please fix #4"},
            ("text", answer): {"value": "Here is the patch."},
            ("text", f"{answer} > :nth-child(1) > :nth-child(1)"): {"value": "diff --git a b"},
        }
    )
    entries = chat.transcript(TAB, "say")
    assert [e.role for e in entries] == [Role.PROMPT, Role.ANSWER]
    assert entries[1].blocks[1].kind is Kind.CODE
    assert entries[1].blocks[1].text == "diff --git a b\n"


def gemini(extra: dict[tuple[str, str | None], Any]) -> tuple[Gemini, Script]:
    answers: dict[tuple[str, str | None], Any] = {("tabs", None): TABS, **extra}
    script = Script(answers)
    return Gemini(script, sleep=no_sleep), script


def test_gemini_imports_the_repository_in_front_S6_7() -> None:
    s = Gemini.SELECTORS
    chat, script = gemini({("outline", s["import_url"]): NF, ("text", "body"): {"value": "x"}})
    chat.attach_connector(TAB, "say", repo="octo/widgets")
    fills = [a for n, a in script.calls if n == "fill"]
    assert fills[0]["value"] == "https://github.com/octo/widgets"
    clicked = [a["selector"] for n, a in script.calls if n == "click"]
    assert clicked == [s["upload_menu"], s["more_uploads"], s["import_code"], s["import_button"]]
    assert [a.get("tab") for n, a in script.calls if n == "activate"] == [TAB, OWNER]


def test_gemini_asking_to_link_github_is_the_owners_to_answer_S6_7() -> None:
    chat, script = gemini(
        {
            ("outline", Gemini.SELECTORS["import_url"]): {"value": {"tag": "input"}},
            ("text", "body"): {"value": "… Mit GitHub verknüpfen? … Verknüpfen"},
        }
    )
    with pytest.raises(ChatError, match="link GitHub"):
        chat.attach_connector(TAB, "say", repo="octo/widgets")
    assert not any(n == "click" and "Verknüpfen" in str(a) for n, a in script.calls)


def test_gemini_answer_id_comes_from_the_newest_exchange_S6_7() -> None:
    s = Gemini.SELECTORS
    node = {"tag": "div", "attrs": ["data-model-response-turn-id=r_42"]}
    chat, _ = gemini(
        {
            ("outline", s["composer"]): {"value": {"tag": "div"}},
            ("outline", s["stop"]): NF,
            ("outline", s["last_answer"]): {"value": node},
            ("text", s["last_answer"]): {"value": "Done.\nStatus: patch - y"},
        }
    )
    o = chat.observe(TAB, "say")
    assert (o.look, o.answer_id) == (Look.IDLE, "r_42")

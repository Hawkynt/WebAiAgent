"""SPEC S3.8 — the patch in a chat's answer, and the series as the owner's."""

from web_ai_agent.domain.patch import MAX_PATCH, extract_patch, is_series, own_series, subject_of
from web_ai_agent.domain.transcript import Block, Kind

SERIES = """From 1111111111111111111111111111111111111111 Mon Sep 17 00:00:00 2001
From: Some Name <someone@example.com>
Date: Sun, 20 Dec 2026 10:00:00 +0000
Subject: [PATCH 1/1] + status --json

---
 src/x.py | 1 +
 1 file changed, 1 insertion(+)

diff --git a/src/x.py b/src/x.py
--- a/src/x.py
+++ b/src/x.py
@@ -1 +1,2 @@
 a
+b
--
2.47.0
"""
DIFF = "diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"


def test_the_last_code_block_with_a_diff_is_the_patch_S3_8() -> None:
    blocks = [
        Block(Kind.CODE, "print(1)", "python"),
        Block(Kind.CODE, DIFF, "diff"),
        Block(Kind.TEXT, "Status: patch - x"),
        Block(Kind.CODE, SERIES, "patch"),
    ]
    assert extract_patch(blocks) == SERIES


def test_a_fenced_block_in_plain_text_counts_too_S3_8() -> None:
    text = f"Here it is:\n\n```patch\n{SERIES}```\n\nStatus: patch - status --json"
    assert extract_patch([Block(Kind.TEXT, text)]) == SERIES


def test_no_diff_or_too_large_is_no_patch_S3_8() -> None:
    assert extract_patch([Block(Kind.CODE, "print(1)", "python")]) is None
    huge = DIFF + "+x\n" * (MAX_PATCH // 3)
    assert extract_patch([Block(Kind.CODE, huge, "diff")]) is None


def test_a_series_is_told_from_a_plain_diff_S3_8() -> None:
    assert is_series(SERIES) and not is_series(DIFF)


def test_the_series_becomes_the_owners_S3_8() -> None:
    owned = own_series(SERIES, "Owner", "owner@example.org")
    assert "From: Owner <owner@example.org>" in owned
    assert "someone@example.com" not in owned
    assert owned.endswith("+b\n--\n2.47.0\n")  # the diff itself is untouched


def test_a_subject_keeps_a_house_prefix_or_gets_one_S3_8() -> None:
    assert subject_of("+ status --json") == "+ status --json"
    assert subject_of("adds status --json") == "* adds status --json"
    assert subject_of("") == "* change from the chat"


def test_the_patch_status_line_is_read_S3_8() -> None:
    from web_ai_agent.domain.report import ReportStatus, parse_report

    r = parse_report("```patch\n...\n```\nStatus: patch - + status --json", "octo/widgets")
    assert r is not None and r.status is ReportStatus.PATCH
    assert r.summary == "+ status --json"


def test_the_work_prompt_in_patch_mode_asks_for_a_series_not_a_push_S3_8() -> None:
    from web_ai_agent.domain.prompt import work_prompt
    from web_ai_agent.domain.task import Task

    text = work_prompt(Task(id="t1", repo="octo/widgets", created_at=0, issue=4, patch=True))
    assert "git format-patch" in text and "Status: patch" in text
    assert "pushing and opening the pull request" not in text
    assert "Closes #4" not in text  # the pull request is WebAiAgent's to open


def test_review_findings_in_patch_mode_ask_for_new_commits_on_the_head_S3_8() -> None:
    from web_ai_agent.domain.prompt import patch_review_message

    text = patch_review_message(["lint fails"], "feature/4-x", "abc1234")
    assert "lint fails" in text and "feature/4-x" in text and "abc1234" in text
    assert "format-patch" in text and "Status: patch" in text


def test_a_patch_answer_is_delivered_S3_8() -> None:
    from web_ai_agent.domain.supervision import Act, Limits, after_answer
    from web_ai_agent.domain.task import Task

    t = Task(id="t1", repo="octo/widgets", created_at=0, issue=4, patch=True)
    t2, d = after_answer(t, "```patch\n...\n```\nStatus: patch - + x", Limits(), 5)
    assert d.act is Act.DELIVER and t2.nudges == 0


def test_a_patch_ending_stuck_or_working_is_still_delivered_S3_8() -> None:
    from web_ai_agent.domain.supervision import Act, Limits, after_answer
    from web_ai_agent.domain.task import Task

    t = Task(id="t1", repo="octo/widgets", created_at=0, issue=4, patch=True)
    body = "From abc Mon Sep 17 00:00:00 2001\nSubject: [PATCH] + x\n\ndiff --git a/x b/x\n"
    for status in ("stuck - I cannot push from here", "working - CI is left"):
        _, d = after_answer(t, f"{body}\nStatus: {status}", Limits(), 0)
        assert d.act is Act.DELIVER, status
    _, d = after_answer(t, f"{body}\nStatus: question - which name? a or b", Limits(), 0)
    assert d.act is Act.ASK  # a question is still the owner's
    plain = Task(id="t2", repo="octo/widgets", created_at=0, issue=4)
    _, d = after_answer(plain, f"{body}\nStatus: stuck - no", Limits(), 0)
    assert d.act is Act.FAIL


def test_in_patch_mode_pushing_and_ci_are_said_to_be_ours_even_against_the_guides_S3_8() -> None:
    from web_ai_agent.domain.prompt import work_prompt
    from web_ai_agent.domain.task import Task

    text = work_prompt(Task(id="t1", repo="octo/widgets", created_at=0, issue=4, patch=True))
    assert "even where the repository's guides" in text

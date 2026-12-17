"""SPEC S3.3d, §6.6 — the copy of a conversation."""

from web_ai_agent.domain.transcript import (
    Block,
    Entry,
    Kind,
    Role,
    from_json,
    strip_code_chrome,
    to_json,
)


def test_a_transcript_survives_json() -> None:
    entries = [
        Entry(Role.PROMPT, (Block(Kind.TEXT, "Hi!\nPlease fix #8."),)),
        Entry(Role.ACTIVITY, (Block(Kind.TEXT, "Thought for 12s"),)),
        Entry(
            Role.ANSWER,
            (Block(Kind.HEADING, "Done"), Block(Kind.CODE, "flowchart LR\n  A --> B", "mermaid")),
        ),
    ]
    assert from_json(to_json(entries)) == entries


def test_the_label_and_run_control_above_code_are_dropped() -> None:
    assert strip_code_chrome('Python\nRun\nprint("hi")', "python") == 'print("hi")'
    assert strip_code_chrome("JSON\n{\n}", "json") == "{\n}"
    assert strip_code_chrome("run()\n", "python") == "run()\n"


def test_a_code_block_without_a_language_loses_its_label() -> None:
    assert strip_code_chrome("Code\nWEBAIAGENT-REPORT", "") == "WEBAIAGENT-REPORT"

"""SPEC S7.4 — the test command a repository documents, and what a failed run reports."""

from web_ai_agent.domain.localtest import TestRun, failure, test_command


def test_the_first_documented_test_runner_is_the_command_S7_4() -> None:
    guides = {
        "AGENTS.md": "Run `ruff check . && mypy && pytest -q` green before every commit.",
        "README.md": "```\nnpm test\n```",
    }
    assert test_command(guides) == "ruff check . && mypy && pytest -q"


def test_a_fenced_line_counts_too_and_the_guides_go_in_order_S7_4() -> None:
    guides = {
        "CONTRIBUTING.md": "Build:\n```bash\ndotnet build\ndotnet test -c Release\n```\n",
        "README.md": "`cargo test`",
    }
    assert test_command(guides) == "dotnet test -c Release"


def test_code_that_runs_no_test_runner_is_not_the_command_S7_4() -> None:
    assert test_command({"README.md": "`pip install pytest-ish` and `make build`"}) is None
    assert test_command({}) is None


def test_a_failure_carries_the_command_and_the_tail_of_its_output_S7_4() -> None:
    out = "\n".join(f"line {i}" for i in range(100))
    text = failure(TestRun(ok=False, command="pytest -q", output=out, sha="abc"))
    assert text is not None
    assert text.startswith("local tests failed: pytest -q")
    assert "line 99" in text and "line 59" not in text
    assert len(text) <= 3000 + 100
    assert failure(TestRun(ok=True, command="pytest -q", output="ok", sha="abc")) is None

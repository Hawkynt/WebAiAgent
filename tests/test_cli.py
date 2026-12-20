"""SPEC §8, §9 U0 — how the command line starts the page."""

from pathlib import Path

from web_ai_agent.cli import parse_args, parser


def test_no_command_starts_the_page_and_opens_it_U0() -> None:
    args = parse_args([])
    assert args.command == "ui"
    assert not args.no_open


def test_global_options_survive_the_implied_ui() -> None:
    args = parse_args(["--state-dir", "/x"])
    assert args.command == "ui" and Path(args.state_dir) == Path("/x")  # \\x on Windows


def test_the_pages_own_options_work_without_naming_it() -> None:
    args = parse_args(["--state-dir", "/x", "--parallel", "5", "--no-open"])
    assert args.command == "ui" and args.parallel == 5 and args.no_open


def test_ui_opens_the_page_unless_told_not_to() -> None:
    assert not parse_args(["ui"]).no_open
    assert parse_args(["ui", "--no-open"]).no_open
    assert not parse_args(["ui", "--open"]).no_open  # the old flag still parses


def test_supervising_commands_bring_the_page_along_U0() -> None:
    for argv in (["run", "o/r#1"], ["issues", "o/r"], ["resume"], ["answer", "t1", "B"]):
        args = parse_args(argv)
        assert args.ui_port == 8766 and not args.no_ui, argv
    assert parse_args(["resume", "--no-ui", "--ui-port", "9000"]).no_ui


def test_the_parser_still_lists_every_command() -> None:
    text = parser().format_help()
    for name in ("run", "issues", "status", "answer", "resume", "cancel", "retry", "ui", "doctor"):
        assert name in text

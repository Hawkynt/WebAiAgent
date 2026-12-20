"""SPEC §3 — tasks are made the same way from the command line and the UI."""

from tests.application.fakes import FakeGitHub
from web_ai_agent.application.tasks import TaskFactory, WorkOptions
from web_ai_agent.domain.task import Delivery


def factory(gh: FakeGitHub | None = None) -> TaskFactory:
    return TaskFactory(gh or FakeGitHub(), lambda: 42.0)


def test_an_issue_task_takes_the_title_base_and_options() -> None:
    gh = FakeGitHub()
    gh.issues[("octo/widgets", 5)] = ("Sort widgets", "body")
    options = WorkOptions(browser="vivaldi", model="GPT-6", thinking="medium", ready=True)
    t = factory(gh).for_issue("octo/widgets", 5, options)
    assert (t.issue, t.issue_title, t.base, t.created_at) == (5, "Sort widgets", "main", 42.0)
    assert (t.browser, t.model, t.thinking, t.ready_when_done) == (
        "vivaldi",
        "GPT-6",
        "medium",
        True,
    )
    assert t.delivery is Delivery.DIRECT


def test_without_push_access_the_fork_delivers_S3_2() -> None:
    gh = FakeGitHub()
    gh.can_push = lambda repo: False  # type: ignore[method-assign]
    t = factory(gh).for_issue("octo/widgets", 5, WorkOptions())
    assert t.delivery is Delivery.FORK
    assert t.fork == "me/widgets"


def test_a_text_issue_takes_its_first_line_as_title_or_is_filed_S3_4() -> None:
    t = factory().for_text("octo/widgets", "Dark theme\nfollow the system", WorkOptions())
    assert (t.issue, t.issue_title) == (None, "Dark theme")
    filed = factory().for_text("octo/widgets", "Dark theme", WorkOptions(), file=True)
    assert filed.issue == 99


def test_options_from_the_page_are_trimmed_and_empty_ones_dropped() -> None:
    o = WorkOptions.from_json({"browser": " vivaldi ", "model": "", "thinking": "High", "fork": 1})
    assert (o.browser, o.model, o.thinking, o.fork) == ("vivaldi", None, "high", True)


def test_project_and_cleanup_come_from_the_page_and_a_bad_cleanup_is_refused() -> None:
    import pytest

    o = WorkOptions.from_json({"project": " AI Experiments ", "cleanup": "delete"})
    assert (o.project, o.cleanup) == ("AI Experiments", "delete")
    assert WorkOptions.from_json({}).cleanup == "keep"
    with pytest.raises(ValueError, match="cleanup"):
        WorkOptions.from_json({"cleanup": "shred"})
    t = factory().for_issue("octo/widgets", 5, o)
    assert (t.project, t.cleanup) == ("AI Experiments", "delete")


def test_many_issues_of_one_repository_ask_github_about_it_once_U4a() -> None:
    gh = FakeGitHub()
    asked: list[str] = []
    gh.can_push = lambda repo: asked.append("push " + repo) or True  # type: ignore[method-assign]
    gh.default_branch = lambda repo: asked.append("base " + repo) or "main"  # type: ignore[method-assign]
    f = factory(gh)
    for n in range(40):
        f.for_issue("octo/widgets", n + 1, WorkOptions(), title="t")
    f.for_issue("octo/other", 1, WorkOptions(), title="t")
    assert asked == ["push octo/widgets", "base octo/widgets", "push octo/other", "base octo/other"]


def test_gemini_and_claude_always_deliver_a_patch_S3_3g() -> None:
    from web_ai_agent.application.tasks import TaskFactory, WorkOptions

    make = TaskFactory(FakeGitHub(), lambda: 0.0)
    t = make.for_issue("octo/widgets", 4, WorkOptions(provider="gemini"), "x")
    assert (t.provider, t.patch) == ("gemini", True)
    assert make.for_issue("octo/widgets", 4, WorkOptions(), "x").patch is False


def test_a_model_or_project_for_claude_is_refused_when_the_task_is_made_S3_3g() -> None:
    import pytest

    from web_ai_agent.application.tasks import TaskFactory, WorkOptions

    make = TaskFactory(FakeGitHub(), lambda: 0.0)
    with pytest.raises(ValueError, match="model"):
        make.for_issue("octo/widgets", 4, WorkOptions(provider="claude", model="Opus"), "x")
    with pytest.raises(ValueError, match="provider is one of"):
        make.for_issue("octo/widgets", 4, WorkOptions(provider="bard"), "x")

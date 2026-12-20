"""SPEC S3.7 — the watcher turns newly labelled issues into tasks, and costs nothing while idle."""

from tests.application.fakes import FakeGitHub, MemoryStore
from web_ai_agent.application.tasks import TaskFactory, WorkOptions
from web_ai_agent.application.watcher import Watcher
from web_ai_agent.domain.issue import IssueNow
from web_ai_agent.domain.task import Task

R = "octo/widgets"


def make(gh: FakeGitHub) -> tuple[Watcher, MemoryStore]:
    store = MemoryStore()
    return Watcher(gh, store, TaskFactory(gh, lambda: 5.0)), store


def test_labelled_issues_become_tasks_once_S3_7() -> None:
    gh = FakeGitHub()
    gh.labelled[(R, "web-ai")] = [(4, "Sort by weight"), (5, "Dark theme")]
    watcher, store = make(gh)
    made = watcher.poll({R: ("web-ai", WorkOptions(model="GPT-6.2"))})
    assert [(t.issue, t.issue_title, t.model) for t in made] == [
        (4, "Sort by weight", "GPT-6.2"),
        (5, "Dark theme", "GPT-6.2"),
    ]
    for t in made:
        store.save(t)
    gh.labelled[(R, "web-ai")].append((6, "Paging"))
    assert [t.issue for t in watcher.poll({R: ("web-ai", WorkOptions())})] == [6]


def test_an_unchanged_list_is_asked_for_with_its_etag_and_makes_nothing_S3_7() -> None:
    gh = FakeGitHub()
    gh.labelled[(R, "web-ai")] = [(4, "Sort by weight")]
    watcher, store = make(gh)
    store.save(watcher.poll({R: ("web-ai", WorkOptions())})[0])
    assert watcher.poll({R: ("web-ai", WorkOptions())}) == []
    assert gh.etags_sent[-1] == "etag-1"  # the second request was conditional


def test_an_issue_an_open_pull_request_references_is_skipped_S3_7() -> None:
    gh = FakeGitHub()
    gh.labelled[(R, "web-ai")] = [(4, "Sort by weight")]
    gh.now[(R, 4)] = IssueNow(open=True, prs=("https://github.com/octo/widgets/pull/9",))
    watcher, _store = make(gh)
    assert watcher.poll({R: ("web-ai", WorkOptions())}) == []


def test_an_issue_that_already_has_a_task_is_not_made_again_S3_7() -> None:
    gh = FakeGitHub()
    gh.labelled[(R, "web-ai")] = [(4, "Sort by weight")]
    watcher, store = make(gh)
    store.save(Task(id="t4", repo=R, created_at=0, issue=4))
    assert watcher.poll({R: ("web-ai", WorkOptions())}) == []


def test_saved_watches_turn_into_labels_and_options_S3_7() -> None:
    from web_ai_agent.application.watcher import watches_from

    raw = {"octo/widgets": {"label": "web-ai", "options": {"model": "GPT-6.2", "fork": True}}}
    label, options = watches_from(raw)["octo/widgets"]
    assert label == "web-ai" and options.model == "GPT-6.2" and options.fork
    assert watches_from({"x/y": {"label": ""}}) == {}

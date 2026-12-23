"""SPEC S3.9 — which commits of the chat's branch are rebuilt, and with what message."""

from dataclasses import replace

import pytest

from tests.application.fakes import good_pr
from web_ai_agent.domain.resign import LeftAlone, Rebuild, house_message, plan
from web_ai_agent.domain.review import Commit, PullRequestFacts
from web_ai_agent.domain.task import Delivery, Task

TASK = Task(id="t1", repo="octo/widgets", created_at=0, issue=12, resign=True)
SIGNED = Commit("a" * 40, "+ a", "+ a", True)
FIRST = Commit("b" * 40, "Sort the names", "Sort the names\n\nThis makes them sorted.", False)
SECOND = Commit("c" * 40, "+ test", "+ test\n\n+ more\nprose\nCloses #12", False)


def pr(*commits: Commit, **kw: object) -> PullRequestFacts:
    return good_pr("https://github.com/octo/widgets/pull/7", commits=commits, **kw)


def test_the_commits_from_the_first_unsigned_one_on_are_rebuilt_S3_9() -> None:
    assert plan(pr(SIGNED, FIRST, SECOND), TASK) == Rebuild(
        head="c" * 40,
        commits=(("b" * 40, "* Sort the names\n"), ("c" * 40, "+ test\n\n+ more\nCloses #12\n")),
    )


def test_a_signed_branch_needs_nothing_S3_9() -> None:
    assert plan(pr(SIGNED), TASK) is None
    assert plan(pr(), TASK) is None


def test_any_commit_style_keeps_the_messages_S3_9() -> None:
    found = plan(pr(FIRST), replace(TASK, commit_style="any"))
    assert isinstance(found, Rebuild) and found.commits == (("b" * 40, FIRST.message),)


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        ({"head_branch": "main", "base": "develop"}, "main is not a feature branch"),
        ({"head_branch": "next", "base": "next"}, "next is not a feature branch"),
        ({"head_repo": "eve/widgets"}, "the branch lives in eve/widgets"),
        ({"repo": "eve/widgets"}, "the pull request belongs to eve/widgets"),
    ],
)
def test_a_branch_that_is_not_the_tasks_own_is_left_alone_S3_9(
    kw: dict[str, str], why: str
) -> None:
    assert plan(pr(FIRST, **kw), TASK) == LeftAlone(why)


def test_the_tasks_base_branch_is_never_rewritten_S3_9() -> None:
    found = plan(pr(FIRST, head_branch="next"), replace(TASK, base="next"))
    assert found == LeftAlone("next is not a feature branch")


def test_the_owners_fork_is_the_place_for_a_fork_task_S3_9() -> None:
    t = replace(TASK, delivery=Delivery.FORK, fork="me/widgets")
    assert isinstance(plan(pr(FIRST, head_repo="me/widgets"), t), Rebuild)
    assert isinstance(plan(pr(FIRST), t), LeftAlone)


def test_a_signed_commit_on_top_of_an_unsigned_one_is_never_replaced_S3_9() -> None:
    assert plan(pr(FIRST, SIGNED), TASK) == LeftAlone("a signed commit follows an unsigned one")


def test_the_message_loses_prose_and_attribution_but_keeps_change_lines_S3_9() -> None:
    message = "Add x\n\nProse.\n- old y\n* z\n\nFixes #3\nCo-Authored-By: Somebot <a@b>\n"
    assert house_message(message) == "* Add x\n\n- old y\n* z\nFixes #3\n"
    assert house_message("+ x") == "+ x\n"

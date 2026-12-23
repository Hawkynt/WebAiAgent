"""SPEC S3.9 — the supervisor re-signs the chat's branch once, before the review."""

from tests.application.fakes import FakeChat, FakeGitHub, good_pr
from tests.application.test_supervisor import always_pr, make, task
from web_ai_agent.domain.resign import Rebuild
from web_ai_agent.domain.review import Check, Commit
from web_ai_agent.domain.task import Task, TaskState
from web_ai_agent.ports import ResignRefused

URL = "https://github.com/octo/widgets/pull/7"
UNSIGNED = good_pr(URL, commits=(Commit("b" * 40, "Sort", "Sort\n\nProse.", False),))
SIGNED = good_pr(URL, commits=(Commit("d" * 40, "* Sort", "* Sort", True),))


class FakeSigner:
    def __init__(self, fail: Exception | None = None) -> None:
        self.fail = fail
        self.calls: list[tuple[str, str, str, Rebuild]] = []

    def resign(self, key: str, repo: str, branch: str, plan: Rebuild) -> None:
        self.calls.append((key, repo, branch, plan))
        if self.fail:
            raise self.fail


def run(gh: FakeGitHub, signer: FakeSigner, t: Task):  # type: ignore[no-untyped-def]
    chat = FakeChat(always_pr)
    sup, store, _ = make(chat, gh, 3, t)
    sup.signer = signer
    sup.run()
    done = store.load(t.id)
    return done, chat.sessions[done.session_url or ""].sent


def test_given_resign_then_unsigned_commits_are_rebuilt_before_the_review_S3_9() -> None:
    gh, signer = FakeGitHub(), FakeSigner()
    gh.prs[URL] = [UNSIGNED, SIGNED]
    t, sent = run(gh, signer, task(resign=True))
    assert t.state is TaskState.DONE
    assert [c[:3] for c in signer.calls] == [("t000012", "octo/widgets", "feature/x")]
    assert len(sent) == 1  # the prose subject never became a finding
    assert "re-signed 1 commit" in t.notes


def test_without_resign_the_branch_is_never_rewritten_S3_9() -> None:
    gh, signer = FakeGitHub(), FakeSigner()
    gh.prs[URL] = [UNSIGNED, SIGNED]
    t, sent = run(gh, signer, task())
    assert signer.calls == [] and len(sent) == 2 and t.state is TaskState.DONE


def test_it_happens_once_and_the_chat_is_told_the_new_head_S3_9() -> None:
    gh, signer = FakeGitHub(), FakeSigner()
    failing = good_pr(URL, commits=SIGNED.commits, checks=(Check("lint", "fail"),))
    later = Commit("e" * 40, "+ more", "+ more", False)
    gh.prs[URL] = [UNSIGNED, failing, good_pr(URL, commits=(*SIGNED.commits, later))]
    t, sent = run(gh, signer, task(resign=True))
    assert t.state is TaskState.DONE and len(signer.calls) == 1
    assert "d" * 40 in sent[1]
    assert any("not signed" in n for n in t.notes)


def test_a_branch_that_cannot_be_re_signed_is_reviewed_as_it_is_S3_9() -> None:
    gh, signer = FakeGitHub(), FakeSigner(ResignRefused("the branch has moved"))
    gh.prs[URL] = [good_pr(URL)]
    t, _ = run(gh, signer, task(resign=True))
    assert t.state is TaskState.DONE and len(signer.calls) == 1
    assert "not re-signed: the branch has moved" in t.notes


def test_a_retried_task_keeps_the_option_and_may_re_sign_again_S3_9() -> None:
    t = task(resign=True, resigned="re-signed 1 commit").retried(5)
    assert t.resign and not t.resigned

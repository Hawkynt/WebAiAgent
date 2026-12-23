"""What is said to the provider (SPEC §4.1, §4.2)."""

from __future__ import annotations

from collections.abc import Iterable

from .task import Delivery, Task

GUIDES = "AGENTS.md, CLAUDE.md, CONTRIBUTING.md and .github/copilot-instructions.md"

STATUS_LINE = """\
When you stop, please finish your message with one status line, so I see at a glance where we are:
Status: done - <pull request link> - one line of what you did
Status: updated - <pull request link> - what you changed (after fixing an existing pull request)
Status: question - your question, the options and which one you would pick
Status: stuck - why it cannot be done
Status: working - what is left, if you have to stop before the pull request is ready"""

_AGAIN = (
    "Please end with the status line again, as its own last line, for example: "
    "Status: done - <pull request link> - what you did (or question, stuck, working).",
    "And as before, please close with the status line on its own line, like "
    "Status: done - <pull request link> - what changed (or question, stuck, working).",
    "Could you finish with the status line again, last line of your message? For example "
    "Status: done - <pull request link> - a line on what you did (or question, stuck, working).",
    "Please put the status line at the very end again, e.g. "
    "Status: done - <pull request link> - what you did (or question, stuck, working).",
)
_NUDGE = (
    "Thanks! Please carry on where you stopped and finish the pull request: commit, push, open "
    "or update it, and check its CI.",
    "Looks good so far. Could you continue from where you left off and get the pull request "
    "finished? Commit, push, open or update it, and have a look at its CI.",
    "Thank you! Please keep going until the pull request is complete: commit and push what is "
    "left, open or update the pull request, and check how its CI does.",
    "Great, please pick it up from there and wrap up the pull request: commit, push, open or "
    "update it, then check the CI.",
)

_REVIEW = (
    "I reviewed {pr}. Please fix these on the same branch, so the same pull request updates:",
    "I had a look at {pr}. A few things to fix, on the same branch so the same pull request "
    "updates:",
    "Thanks for {pr}! Before it's done, please fix these on the same branch, so the same pull "
    "request updates:",
    "I went through {pr} and found these; please fix them on the same branch, so the same pull "
    "request updates:",
)

WORDINGS = len(_NUDGE)
"""How many wordings each follow-up has (SPEC §4): `pick` chooses one, modulo this."""


def again(pick: int = 0) -> str:
    """The status-line reminder that ends every follow-up, in wording `pick`."""
    return _AGAIN[pick % len(_AGAIN)]


def _where(task: Task) -> str:
    again = (
        f"\nAn earlier attempt already opened {task.pr}: please continue on its branch and update "
        "that pull request instead of opening another."
        if task.pr
        else ""
    )
    return _push(task) + again


def _push(task: Task) -> str:
    if task.patch:  # S3.8: the branch is pushed here, not by the chat
        return f"I'll push the branch and open the pull request against {task.base} myself."
    if task.delivery is Delivery.FORK and task.fork:
        return (
            f"You cannot push to {task.repo}. Push your branch to the fork {task.fork} and open "
            f"the pull request from there against {task.repo}:{task.base}."
        )
    return f"Push your branch to {task.repo} itself and open the pull request against {task.base}."


def _what(task: Task) -> str:
    if task.issue:
        return (
            f"Work on issue #{task.issue} of {task.repo}"
            + (f' ("{task.issue_title}")' if task.issue_title else "")
            + ". Read the issue and all its comments "
            + (
                f"(https://github.com/{task.repo}/issues/{task.issue}) first."
                if task.provider in ("gemini", "claude")
                else "with the GitHub connector first."
            )
        )
    return (
        f"Work on this issue for {task.repo} (it is not filed on GitHub):\n\n"
        f"<issue>\n{task.issue_text.strip()}\n</issue>"
    )


def work_prompt(task: Task) -> str:
    """The first message of a session (S4.1), in the specified order."""
    link = (
        f"links the issue with `Closes #{task.issue}`"
        if task.issue
        else "restates the issue in one line"
    )
    term_exception = ""
    if task.allowed_terms:
        terms = ", ".join(repr(term) for term in task.allowed_terms)
        term_exception = (
            f" As an exception to this default, ordinary mentions of {terms} are allowed; "
            "attribution is still forbidden."
        )
    return f"""\
Hi! Could you take on an issue for me? I'd like one pull request that fully resolves it, ready for \
review.

Repository: {task.repo} (base branch: {task.base})
{_what(task)}
{_where(task)}

{_connector(task)} Before you change anything, read the repository's \
own guides if present: {GUIDES}. If they say something different from the defaults below, they win.

How I'd like you to work, in this order:
1. SDD: write or update the specification (spec document, README or docs) first; it is authoritative.
2. BDD: state the requirement as observable behaviour, given/when/then, and turn it into tests.
3. DDD: use the domain's own language; keep the domain model pure, free of infrastructure.
4. TDD: add the failing test first, then the code that makes it pass, then refactor.
Reuse what the repository already has before writing something new. Keep the change focused on the \
issue.

My defaults, unless the repository's guides say otherwise:
- Branch `{task.branch_hint}` from {task.base}.
- Commit subjects start with one of `+` added, `-` removed, `*` changed, `#` bug fixed, `!` critical \
to-do, then a space; one concern a commit; no prose paragraphs in commit messages.
- No trace of an AI anywhere: no Co-Authored-By line naming an AI, no "Generated with" footer, no \
mention of an assistant in branch names, commits, code, the pull request title or body.{term_exception}
{_pr_rule(task, link)}

{_limits(task)}Never merge, never close the issue, never push to {task.base} directly. If something is unclear or \
impossible, do not guess: ask one concrete question with options and your recommendation.

{PATCH_STATUS_LINE if task.patch else STATUS_LINE}"""


def nudge_message(pick: int = 0) -> str:
    """S4.2 nudge, in wording `pick`."""
    return _NUDGE[pick % WORDINGS] + " " + again(pick)


def review_message(findings: Iterable[str], pr: str, pick: int = 0) -> str:
    """S4.2 review: the blocking findings of SPEC §7, in wording `pick`."""
    lines = "\n".join(f"- {f}" for f in findings)
    return (
        _REVIEW[pick % WORDINGS].format(pr=pr)
        + f"\n\n{lines}\n\nRewrite a commit message only by adding a new commit or by amending "
        "your own last commit on that branch. " + again(pick)
    )


def explain_message() -> str:
    """S3.3e: the chat's own account of a failure."""
    return (
        "Something went wrong and I'm stopping here. Could you explain in a few sentences what "
        "happened and what stopped you?"
    )


def answer_message(text: str, pick: int = 0) -> str:
    """S4.2 answer: the owner's words verbatim, then the status line reminder."""
    return text.rstrip() + "\n\n" + again(pick)


PATCH_STATUS_LINE = """\
When you stop, please finish your message with one status line, so I see at a glance where we are:
Status: patch - one line of what the patch does (right after the code block with the series)
Status: question - your question, the options and which one you would pick
Status: stuck - why it cannot be done
Status: working - what is left, if you have to stop before the patch is ready"""


def _reading(task: Task) -> str:
    """How the chat reads the repository (S3.3g, §6.7, §6.8)."""
    if task.provider == "gemini":
        return f"The repository {task.repo} is imported into this chat: read the code from there."
    if task.provider == "claude":
        return (
            f"Read the code and the issue on GitHub through your web access: "
            f"https://github.com/{task.repo}, the files raw from "
            f"https://raw.githubusercontent.com/{task.repo}/{task.base}/<path>. If fetching "
            "GitHub is refused for a while, wait a moment and try again."
        )
    return (
        "Your GitHub connector can read here but not write: use it to read the code and the issue."
    )


def _connector(task: Task) -> str:
    if task.patch:  # S3.8
        return (
            _reading(task)
            + f" Then give me the change as a `git format-patch` series against {task.base} in "
            "one code block, and I'll apply it, sign it, push the branch and open the draft pull "
            "request myself. Pushing, opening the pull request and running the checks or CI are "
            "my part, even where the repository's guides ask you to do them: the patch is all I "
            "need from you."
        )
    return (
        "Please use your GitHub connector for everything on GitHub: reading the code, the issue, "
        "creating the branch, committing, pushing and opening the pull request."
    )


def _pr_rule(task: Task, link: str) -> str:
    if task.patch:
        return (
            "- One commit per concern in the series, each with a full commit message; I take the "
            "first commit's subject as the pull request's title."
        )
    return (
        f"- Open the pull request as a draft. Its body {link} and lists what was done as short "
        "lines with the same prefixes."
    )


def _limits(task: Task) -> str:
    if task.patch:
        return (
            "You cannot build or run tests here, and that is known and permitted: still write the "
            "tests, and I'll run them through the pull request's CI. Missing samples, fixtures or a "
            "reference implementation are not a reason to ask: implement what the available "
            "documentation supports and test it with data you construct.\n\n"
        )
    return """Your connector's limits are known and permitted, and this overrides only the signing and \
local-validation rules of the repository's guides: your commits cannot be signed, and you cannot \
build or run tests here. Commit through the connector anyway; still write the tests, and validate \
through the pull request's CI after each push, fixing what fails. The pull request stays a draft: \
end its body with a short list of what could not be verified, so maintainers can test and finish it. \
Do not ask about signing or local validation. Missing samples, fixtures or a reference implementation \
are not a reason to ask either: implement what the available documentation supports, test it with \
data you construct, and list in the pull request body what stays unverified. The connector cannot \
start workflows either: rely on the checks that run on their own (a draft may get only a fast tier), \
do not ask to dispatch the others, and list them as not run.

"""


def patch_review_message(findings: Iterable[str], branch: str, head: str, pick: int = 0) -> str:
    """S3.8: findings in patch mode ask for new commits on top of the branch's head."""
    lines = "\n".join(f"- {f}" for f in findings)
    return (
        f"Thanks! I applied your patch to `{branch}`; the review found:\n\n{lines}\n\n"
        f"Please send only the new commits that fix this, as a `git format-patch` series made on "
        f"top of `{branch}` at {head}, in one code block. "
        "End with the status line again: Status: patch - what the new commits do."
    )


def new_head_note(sha: str) -> str:
    """S3.9: told with the findings, or the chat would go on from a commit that is gone."""
    return (
        f"I replaced your commits on the branch by signed ones with the same content; its head is "
        f"now {sha}, so please add your fixes on top of that."
    )


def patch_failed_message(error: str, base: str, at: str) -> str:
    """S3.8: a patch that did not apply."""
    return (
        f"Your patch does not apply on `{base}` at {at}; git says:\n\n{error}\n\nCould you send "
        "the whole series again, made against that commit, in one code block? "
        "End with the status line again: Status: patch - what it does."
    )


def patch_missing_message() -> str:
    """S3.8: a patch status line without a patch in the answer."""
    return (
        "I couldn't find the patch in your answer. Could you send the change as a "
        "`git format-patch` series in one code block? "
        "End with the status line again: Status: patch - what it does."
    )

"""The command line (SPEC §8)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.request
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from . import __version__
from .adapters.bridge import Bridge
from .adapters.chatgpt import ChatGpt
from .adapters.github import GhCli
from .adapters.store import FileStore, Lock
from .application.supervisor import Supervisor
from .domain.task import Delivery, Task, TaskState, new_task_id, parse_issue, parse_repo
from .ports import Chat, GitHub

EXIT_OK, EXIT_UNSETTLED, EXIT_USAGE = 0, 1, 2


class RealClock:
    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


def browsers(port: int) -> list[str]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}/browsers", headers={"X-AiShell": "1"}
    )
    with urllib.request.urlopen(request, timeout=5) as r:
        return [str(b["name"]) for b in json.loads(r.read())["browsers"]]


def _task_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--parallel", type=int, default=3, help="tasks at once (default 3)")
    p.add_argument("--browser", help="browser name on the bridge (see `webaiagent doctor`)")
    p.add_argument("--port", type=int, default=8765, help="bridge port (default 8765)")
    p.add_argument("--fork", action="store_true", help="always deliver from the owner's fork")
    p.add_argument("--ready", action="store_true", help="mark the draft ready once reviewed")
    p.add_argument("--base", help="base branch (default: the repository's default branch)")
    p.add_argument("--chat-url", help="open new chats here, e.g. a ChatGPT project URL")
    p.add_argument("--commit-style", choices=("house", "any"), default="house")


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="webaiagent",
        description="Work GitHub issues to pull requests through your signed-in ChatGPT session.",
    )
    p.add_argument("--version", action="version", version=f"webaiagent {__version__}")
    p.add_argument("--state-dir", type=Path, help=argparse.SUPPRESS)
    sub = p.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="work issues given as owner/repo#n, or a text issue")
    run.add_argument("issues", nargs="*", metavar="owner/repo#n")
    run.add_argument("--repo", help="repository of a text issue (owner/name)")
    run.add_argument("--text", help="a text issue")
    run.add_argument("--text-file", type=Path, help="a text issue read from a file")
    run.add_argument("--title", help="title of the text issue (default: its first line)")
    run.add_argument(
        "--file-issue", action="store_true", help="file the text issue on GitHub first"
    )
    _task_options(run)

    issues = sub.add_parser("issues", help="work the open issues of a repository")
    issues.add_argument("repo", metavar="owner/repo")
    issues.add_argument("--label", help="only issues with this label")
    issues.add_argument("--limit", type=int, default=5, help="at most this many (default 5)")
    _task_options(issues)

    status = sub.add_parser("status", help="show the tasks")
    status.add_argument("task", nargs="?")
    status.add_argument("--json", action="store_true", help="show task status as JSON")

    answer = sub.add_parser("answer", help="answer a task's question")
    answer.add_argument("task")
    answer.add_argument("text")

    resume = sub.add_parser("resume", help="supervise the unsettled tasks again")
    resume.add_argument("tasks", nargs="*")
    resume.add_argument("--watch", action="store_true", help="keep running when all are settled")
    resume.add_argument("--parallel", type=int, default=3)
    resume.add_argument("--port", type=int, default=8765)

    cancel = sub.add_parser("cancel", help="give up a task")
    cancel.add_argument("task")

    doctor = sub.add_parser("doctor", help="check the bridge, the browsers and gh")
    doctor.add_argument("--port", type=int, default=8765)
    return p


# -- commands ---------------------------------------------------------------------------------


def _browser(args: argparse.Namespace) -> str | None:
    if args.browser:
        return str(args.browser)
    try:
        names = browsers(args.port)
    except OSError:
        return None  # the supervisor waits for the bridge (S5.8)
    if len(names) > 1:
        raise SystemExit(
            f"several browsers are connected ({', '.join(names)}): name one with --browser"
        )
    return names[0] if names else None


def _new_task(
    gh: GitHub, args: argparse.Namespace, repo: str, browser: str | None, **kw: object
) -> Task:
    delivery, fork = Delivery.DIRECT, None
    if args.fork or not gh.can_push(repo):
        delivery, fork = Delivery.FORK, gh.ensure_fork(repo)
    return Task(
        id=new_task_id(),
        repo=repo,
        created_at=time.time(),
        base=args.base or gh.default_branch(repo),
        delivery=delivery,
        fork=fork,
        browser=browser,
        chat_url=args.chat_url,
        ready_when_done=args.ready,
        commit_style=args.commit_style,
        **kw,  # type: ignore[arg-type]
    )


def _tasks_for_run(gh: GitHub, args: argparse.Namespace, browser: str | None) -> list[Task]:
    tasks = []
    for ref in args.issues:
        repo, number = parse_issue(ref)
        title, _ = gh.issue(repo, number)
        tasks.append(_new_task(gh, args, repo, browser, issue=number, issue_title=title))
    text = args.text_file.read_text(encoding="utf-8") if args.text_file else args.text
    if text:
        if not args.repo:
            raise SystemExit("a text issue needs --repo owner/name")
        repo = parse_repo(args.repo)
        title = args.title or text.strip().splitlines()[0][:80]
        if args.file_issue:
            number = gh.file_issue(repo, title, text)
            tasks.append(_new_task(gh, args, repo, browser, issue=number, issue_title=title))
        else:
            tasks.append(_new_task(gh, args, repo, browser, issue_title=title, issue_text=text))
    if not tasks:
        raise SystemExit("nothing to do: give owner/repo#n or --repo with --text")
    return tasks


def _supervise(
    store: FileStore, lock: Lock, args: argparse.Namespace, ids: set[str], watch: bool = False
) -> int:
    if not lock.acquire():
        print(f"a supervisor is already running (pid {lock.holder()}); it takes the tasks over")
        return EXIT_OK
    chats: dict[str | None, Chat] = {}

    def chat_for(t: Task) -> Chat:
        if t.browser not in chats:
            chats[t.browser] = ChatGpt(Bridge(port=args.port, browser=t.browser))
        return chats[t.browser]

    sup = Supervisor(store, chat_for, GhCli(), RealClock(), parallel=args.parallel)
    try:
        sup.run(watch=watch)
    except KeyboardInterrupt:
        print("stopped; `webaiagent resume` goes on")
        return EXIT_UNSETTLED
    finally:
        lock.release()
    mine = [store.load(i) for i in ids]
    _print(mine)
    return EXIT_OK if all(t.state is TaskState.DONE for t in mine) else EXIT_UNSETTLED


def _status_record(t: Task) -> dict[str, object]:
    """The public task status fields (S8.1), independent of the stored task schema."""
    return {
        "id": t.id,
        "repo": t.repo,
        "issue": t.issue,
        "title": t.issue_title or None,
        "state": t.state.value,
        "reason": t.reason or None,
        "pr": t.pr or None,
        "chat": t.session_url or None,
        "question": t.question or None,
        "findings": list(t.findings),
        "notes": list(t.notes),
    }


def _print(tasks: Sequence[Task]) -> None:
    for t in tasks:
        print(f"{t.id}  {t.state.value:<11}  {t.label}")
        for key, value in (
            ("pr", t.pr),
            ("chat", t.session_url),
            ("why", t.reason),
            ("question", t.question),
        ):
            if value:
                print(f"    {key}: {value}")
        for f in t.findings:
            print(f"    finding: {f}")
        for n in t.notes:
            print(f"    note: {n}")


def doctor(port: int) -> int:
    ok = True
    try:
        names = browsers(port)
        shown = ", ".join(names) or "none (switch a port on)"
        print(f"bridge: listening on {port}; browsers: {shown}")
        ok &= bool(names)
    except OSError as e:
        print(f"bridge: not reachable on {port} ({e}); start it with `aishell serve`")
        ok = False
    gh = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True, check=False)
    print("gh: logged in" if gh.returncode == 0 else "gh: not logged in (`gh auth login`)")
    ok &= gh.returncode == 0
    return EXIT_OK if ok else EXIT_UNSETTLED


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    root = args.state_dir
    store, lock = FileStore(root), Lock(root)
    match args.command:
        case "doctor":
            return doctor(args.port)
        case "status":
            if args.task is not None:
                try:
                    task = store.load(args.task)
                except KeyError:
                    print(f"no task {args.task}", file=sys.stderr)
                    return EXIT_USAGE
                if args.json:
                    print(json.dumps(_status_record(task)))
                else:
                    _print([task])
            else:
                tasks = list(store.all())
                if args.json:
                    print(json.dumps([_status_record(t) for t in tasks]))
                else:
                    _print(tasks)
            return EXIT_OK
        case "cancel":
            t = store.load(args.task)
            store.save(t.moved(TaskState.FAILED, "cancelled", time.time()))
            return EXIT_OK
        case "answer":
            t = store.load(args.task)
            if t.state is not TaskState.NEEDS_INPUT:
                print(f"{t.id} does not wait for an answer ({t.state.value})", file=sys.stderr)
                return EXIT_USAGE
            store.save(replace(t, pending_answer=args.text))
            args.parallel, args.port = 3, getattr(args, "port", 8765)
            return _supervise(store, lock, args, {t.id})
        case "resume":
            ids = set(args.tasks) or {t.id for t in store.all() if not t.state.settled}
            for t in store.all():
                if t.id in ids and t.state is TaskState.PAUSED:
                    store.save(
                        replace(
                            t.moved(t.paused_from or TaskState.WORKING, "resumed", time.time()),
                            paused_from=None,
                            paused_until=None,
                        )
                    )
            return _supervise(store, lock, args, ids, watch=args.watch)
        case "run" | "issues":
            gh = GhCli()
            browser = _browser(args)
            if args.command == "run":
                tasks = _tasks_for_run(gh, args, browser)
            else:
                repo = parse_repo(args.repo)
                tasks = [
                    _new_task(gh, args, repo, browser, issue=n, issue_title=title)
                    for n, title in gh.open_issues(repo, args.label, args.limit)
                ]
                if not tasks:
                    print("no open issue without a pull request")
                    return EXIT_OK
            for t in tasks:
                store.save(t)
                print(f"{t.id}  queued  {t.label}  ({t.delivery.value})")
            return _supervise(store, lock, args, {t.id for t in tasks})
    return EXIT_USAGE  # pragma: no cover

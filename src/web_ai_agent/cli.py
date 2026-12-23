"""The command line (SPEC §8)."""

from __future__ import annotations

import argparse
import contextlib
import json
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from . import __version__
from .adapters.bridge import Bridge
from .adapters.chatgpt import ChatGpt
from .adapters.claude import Claude
from .adapters.gemini import Gemini
from .adapters.github import GhCli
from .adapters.localtests import LocalRunner
from .adapters.patches import GitPatches
from .adapters.store import FileStore, Ledger, Lock, Settings, TranscriptStore
from .application import control
from .application.supervisor import TICK_SECONDS, Supervisor
from .application.tasks import TaskFactory, WorkOptions
from .application.watcher import Watcher, watch_loop, watches_from
from .domain.task import Task, TaskState, parse_issue, parse_repo
from .domain.usage import model_stats
from .ports import Chat, GitHub, GitHubError

EXIT_OK, EXIT_UNSETTLED, EXIT_USAGE = 0, 1, 2


class RealClock:
    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def wait(self, seconds: float, woken: threading.Event) -> None:
        """U8: a change handed to the supervisor ends the wait."""
        woken.wait(seconds)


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
    p.add_argument(
        "--allow-term",
        action="append",
        default=[],
        metavar="TERM",
        help="allow ordinary mentions of this term in review (repeatable; not attribution)",
    )
    p.add_argument(
        "--local-tests",
        action="store_true",
        help="also run the pull request's tests on this machine (runs its code; S7.4)",
    )
    p.add_argument(
        "--test-command", help="the test command for --local-tests (default: read from the guides)"
    )
    p.add_argument(
        "--patch",
        action="store_true",
        help="the chat sends a patch; WebAiAgent signs, pushes and opens the pull request (S3.8)",
    )
    p.add_argument(
        "--resign",
        action="store_true",
        help="rebuild the chat's unsigned commits once, signed as you, and force-push (with a "
        "lease) its own unmerged branch before the review (S3.9)",
    )
    p.add_argument(
        "--provider",
        choices=("chatgpt", "gemini", "claude"),
        default="chatgpt",
        help="the chat site that does the work (S3.3g); gemini and claude deliver a patch",
    )
    p.add_argument("--model", help="the provider's model by its shown name, e.g. GPT-6.2")
    p.add_argument(
        "--thinking",
        help="thinking effort as the provider names it: instant, light, medium, high, extra high",
    )
    p.add_argument("--project", help="open the chats in this ChatGPT project (its sidebar name)")
    p.add_argument(
        "--cleanup",
        choices=("keep", "archive", "delete"),
        default="keep",
        help="what becomes of a done task's chat (default keep; failed tasks keep theirs)",
    )
    p.add_argument(
        "--park",
        action="store_true",
        help="close a chat's tab while it answers and look again every few minutes",
    )


def _page_options(p: argparse.ArgumentParser) -> None:
    """U0: the page comes along while a command supervises."""
    p.add_argument("--ui-port", type=int, default=8766, help="page port (default 8766)")
    p.add_argument("--no-ui", action="store_true", help="supervise without the page")


COMMANDS = (
    "run",
    "issues",
    "watch",
    "stats",
    "status",
    "answer",
    "resume",
    "cancel",
    "retry",
    "ui",
    "doctor",
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """The arguments; without a command, `ui` is meant and takes the options that follow (U0)."""
    words = list(sys.argv[1:] if argv is None else argv)
    i = 0
    while i < len(words) and words[i].startswith("--state-dir"):  # the only global with a value
        i += 1 if "=" in words[i] else 2
    if not any(w in ("-h", "--help", "--version") for w in words[: i + 1]) and (
        i >= len(words) or words[i] not in COMMANDS
    ):
        words.insert(i, "ui")
    return parser().parse_args(words)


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
    run.add_argument(
        "--json",
        action="store_true",
        help="for another program: no page, progress on stderr, JSON result on stdout (S8.2)",
    )
    _task_options(run)
    _page_options(run)

    issues = sub.add_parser("issues", help="work the open issues of a repository")
    issues.add_argument("repo", metavar="owner/repo")
    issues.add_argument("--label", help="only issues with this label")
    issues.add_argument("--limit", type=int, default=5, help="at most this many (default 5)")
    _task_options(issues)
    _page_options(issues)

    watch = sub.add_parser("watch", help="work labelled issues as they appear (S3.7)")
    watch.add_argument("repos", nargs="+", metavar="owner/repo")
    watch.add_argument("--label", required=True, help="the label that hands an issue over")
    watch.add_argument(
        "--interval", type=float, default=120, help="seconds between looks (default 120)"
    )
    _task_options(watch)
    _page_options(watch)

    stats = sub.add_parser("stats", help="how each model did, from the ledger (U12)")
    stats.add_argument("--days", type=float, help="only the last N days (default: all time)")
    stats.add_argument("--json", action="store_true", help="as JSON")

    status = sub.add_parser("status", help="show the tasks")
    status.add_argument("task", nargs="?")
    status.add_argument("--json", action="store_true", help="show task status as JSON")

    answer = sub.add_parser("answer", help="answer a task's question")
    answer.add_argument("task")
    answer.add_argument("text")
    _page_options(answer)

    resume = sub.add_parser("resume", help="supervise the unsettled tasks again")
    resume.add_argument("tasks", nargs="*")
    resume.add_argument("--watch", action="store_true", help="keep running when all are settled")
    resume.add_argument("--parallel", type=int, default=3)
    resume.add_argument("--port", type=int, default=8765)
    _page_options(resume)

    cancel = sub.add_parser("cancel", help="give up a task")
    cancel.add_argument("task")

    retry = sub.add_parser("retry", help="queue failed tasks again as a fresh attempt (S3.5a)")
    retry.add_argument("tasks", nargs="+", metavar="task")

    ui = sub.add_parser("ui", help="the local page: repositories, issues, basket, task grid")
    ui.add_argument("--port", type=int, default=8766, help="page port (default 8766)")
    ui.add_argument("--bridge-port", type=int, default=8765, help="bridge port (default 8765)")
    ui.add_argument("--parallel", type=int, default=3, help="tasks at once (default 3)")
    ui.add_argument("--no-open", action="store_true", help="do not open the page in the browser")
    ui.add_argument("--open", action="store_true", help=argparse.SUPPRESS)  # the default now
    ui.add_argument("--demo", action="store_true", help="invented data; nothing is sent")
    ui.add_argument(
        "--screenshots",
        metavar="DIR",
        help="with --demo: write the README's screenshots into DIR and stop (needs Playwright)",
    )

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


def _options(args: argparse.Namespace, browser: str | None) -> WorkOptions:
    return WorkOptions(
        provider=getattr(args, "provider", "chatgpt"),
        browser=browser,
        fork=args.fork,
        ready=args.ready,
        base=args.base,
        chat_url=args.chat_url,
        commit_style=args.commit_style,
        allowed_terms=tuple(args.allow_term),
        local_tests=args.local_tests or bool(args.test_command),
        test_command=args.test_command,
        patch=args.patch,
        resign=args.resign,
        model=args.model,
        thinking=args.thinking,
        project=args.project,
        cleanup=args.cleanup,
        park=args.park,
    )


def _tasks_for_run(gh: GitHub, args: argparse.Namespace, browser: str | None) -> list[Task]:
    make, options = TaskFactory(gh, time.time), _options(args, browser)
    tasks = []
    for ref in args.issues:
        repo, number = parse_issue(ref)
        tasks.append(make.for_issue(repo, number, options))
    text = args.text_file.read_text(encoding="utf-8") if args.text_file else args.text
    if text:
        if not args.repo:
            raise SystemExit("a text issue needs --repo owner/name")
        repo = parse_repo(args.repo)
        tasks.append(make.for_text(repo, text, options, args.title or "", args.file_issue))
    if not tasks:
        raise SystemExit("nothing to do: give owner/repo#n or --repo with --text")
    return tasks


def _chats(port: int) -> Callable[[Task], Chat]:
    """One adapter per provider and browser a task names (S3.3g)."""
    kinds: dict[str, Callable[[Bridge], Chat]] = {
        "chatgpt": ChatGpt,
        "gemini": Gemini,
        "claude": Claude,
    }
    chats: dict[tuple[str, str | None], Chat] = {}

    def chat_for(t: Task) -> Chat:
        key = (t.provider, t.browser)
        if key not in chats:
            chats[key] = kinds.get(t.provider, ChatGpt)(Bridge(port=port, browser=t.browser))
        return chats[key]

    return chat_for


def _supervise(
    store: FileStore,
    lock: Lock,
    args: argparse.Namespace,
    ids: set[str],
    watch: bool = False,
    watching: dict[str, tuple[str, WorkOptions]] | None = None,
    until: set[str] | None = None,
) -> int:
    if not lock.acquire():
        print(f"a supervisor is already running (pid {lock.holder()}); it takes the tasks over")
        return EXIT_OK
    sup = Supervisor(
        store,
        _chats(args.port),
        GhCli(),
        RealClock(),
        parallel=args.parallel,
        transcripts=TranscriptStore(args.state_dir),
        schedule=Settings(args.state_dir).schedule,  # U5b
        local=LocalRunner(),  # S7.4
        patches=GitPatches(),  # S3.8
        signer=GitPatches(),  # S3.9
        ledger=Ledger(args.state_dir),  # U11
    )
    server = None
    if not getattr(args, "no_ui", True):
        server = _page(
            args.ui_port,
            store,
            args.state_dir,
            sup.post,
            lambda: {**_info(args.port, "supervising"), "parallel": sup.parallel},
            args.port,
            sup.set_parallel,
            sup.discard,
        )
    halt = threading.Event()
    if watching:  # S3.7
        gh = GhCli()
        watcher = Watcher(gh, store, TaskFactory(gh, time.time))
        threading.Thread(
            target=watch_loop,
            args=(watcher, lambda: watching, sup.post, halt),
            kwargs={"interval": args.interval},
            name="watch",
            daemon=True,
        ).start()
    try:
        sup.run(watch=watch, until=until)
    except KeyboardInterrupt:
        print("stopped; `webaiagent resume` goes on")
        return EXIT_UNSETTLED
    finally:
        halt.set()
        lock.release()
        if server is not None:
            server.shutdown()
            server.server_close()
    mine = [t for t in store.all() if t.id in ids]
    _print(mine)
    return EXIT_OK if all(t.state is TaskState.DONE for t in mine) else EXIT_UNSETTLED


def _run_json(args: argparse.Namespace, store: FileStore, lock: Lock) -> int:
    """S8.2: `run` for another program; everything but the result goes to stderr."""
    args.no_ui = True
    with contextlib.redirect_stdout(sys.stderr):
        try:
            tasks = _tasks_for_run(GhCli(), args, _browser(args))
        except (SystemExit, ValueError, OSError, GitHubError) as e:
            print(e)
            return EXIT_USAGE
        for t in tasks:
            store.save(t)
            print(f"{t.id}  queued  {t.label}  ({t.delivery.value})")

        def now() -> list[Task]:
            known = {t.id: t for t in store.all()}
            gone = {"state": TaskState.FAILED, "reason": "removed"}
            return [known.get(t.id) or replace(t, **gone) for t in tasks]  # type: ignore[arg-type]

        clock, ids = RealClock(), {t.id for t in tasks}
        with contextlib.suppress(KeyboardInterrupt):
            while any(Supervisor.alive(t) for t in now()):
                if lock.acquire():
                    _supervise(store, lock, args, ids, until=ids)
                    break
                clock.sleep(TICK_SECONDS)  # S5.3a: the running supervisor works them
        result = now()
    print(json.dumps([_status_record(t) for t in result]))
    return EXIT_OK if all(t.state is TaskState.DONE for t in result) else EXIT_UNSETTLED


def _print_stats(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("no settled tasks yet")
        return
    width = max(len(r["model"]) for r in rows)
    print(f"{'model':<{width}}  runs  done  fail  success  median  reviews  nudges")
    for r in rows:
        rate = "-" if r["success"] is None else f"{r['success']}%"
        mins = "-" if r["median_minutes"] is None else f"{r['median_minutes']} min"
        print(
            f"{r['model']:<{width}}  {r['runs']:>4}  {r['done']:>4}  {r['failed']:>4}  {rate:>7}"
            f"  {mins:>6}  {r['reviews_per_run']:>7}  {r['nudges_per_run']:>6}"
        )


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


def _projects(bridge_port: int) -> Callable[[str | None], list[str]]:
    """The ChatGPT projects of a browser (U4), read from its sidebar in a tab of their own."""

    def read(browser: str | None) -> list[str]:
        return ChatGpt(Bridge(port=bridge_port, browser=browser)).projects(
            "WebAiAgent: read the ChatGPT projects for the page"
        )

    return read


def _info(bridge_port: int, what: str) -> dict[str, object]:
    try:
        found = browsers(bridge_port)
    except OSError:
        found = []
    banner = "" if found else f"The aishell bridge on port {bridge_port} does not answer."
    return {"supervisor": what, "browsers": found, "banner": banner}


def _page(
    port: int,
    store: FileStore,
    root: Path | None,
    post: Callable[[Callable[[], None]], None],
    info: Callable[[], dict[str, object]],
    bridge_port: int = 8765,
    on_parallel: Callable[[int], None] | None = None,
    on_remove: Callable[[str], None] | None = None,
) -> Any:
    """U0: serve the page beside a supervising command and open it; a taken port most likely
    is a running `ui`, so that page is opened instead."""
    import threading
    import webbrowser

    from .adapters.store import RepoList
    from .adapters.web import make_server
    from .application.ui import UiService

    gh = GhCli()
    service = UiService(
        store,
        RepoList(root),
        gh,
        TaskFactory(gh, time.time),
        post,
        time.time,
        info,
        transcripts=TranscriptStore(root),
        projects=_projects(bridge_port),
        on_parallel=on_parallel,
        settings=Settings(root),
        on_remove=on_remove,
    )
    try:
        server = make_server(service, port)
    except OSError:
        url = f"http://127.0.0.1:{port}/"
        print(f"the page is already served on {url}")
        webbrowser.open(url)
        return None
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    threading.Thread(target=server.serve_forever, name="page", daemon=True).start()
    print(f"WebAiAgent page on {url}")
    webbrowser.open(url)
    return server


def _ui(args: argparse.Namespace, store: FileStore, lock: Lock, root: Path | None) -> int:
    """The page and, while it is open, the supervisor in the same process (SPEC §9)."""
    import threading
    import webbrowser

    from .adapters.store import RepoList
    from .adapters.web import make_server
    from .application import demo
    from .application.ui import UiService

    halt = threading.Event()
    holder: dict[str, Supervisor] = {}
    names: list[str] = []
    names_at = 0.0

    def known_browsers() -> list[str]:
        nonlocal names, names_at
        if time.time() - names_at > 15:
            try:
                names = browsers(args.bridge_port)
            except OSError:
                names = []
            names_at = time.time()
        return names

    def info() -> dict[str, object]:
        found = known_browsers()
        if "s" in holder:
            what = "supervising"
        else:
            what = f"tasks are worked by another webaiagent (pid {lock.holder()})"
        banner = "" if found else f"The aishell bridge on port {args.bridge_port} does not answer."
        return {"supervisor": what, "browsers": found, "banner": banner, "parallel": args.parallel}

    def set_parallel(n: int) -> None:  # U5a: kept for a supervisor that takes the lock later
        args.parallel = n
        if "s" in holder:
            holder["s"].set_parallel(n)

    def remove(task_id: str) -> None:  # S3.5c: the supervisor also closes the task's chat
        sup = holder.get("s")
        if sup is not None:
            sup.discard(task_id)
        else:
            control.remove(store, task_id)

    def post(change: Callable[[], None]) -> None:
        sup = holder.get("s")
        if sup is not None:
            sup.post(change)
        else:
            change()

    def supervise() -> None:
        while not halt.is_set():
            if not lock.acquire():
                halt.wait(10)
                continue
            chat_for = _chats(args.bridge_port)
            sup = Supervisor(
                store,
                chat_for,
                GhCli(),
                RealClock(),
                parallel=args.parallel,
                transcripts=TranscriptStore(root),
                schedule=Settings(root).schedule,  # U5b
                local=LocalRunner(),  # S7.4
                patches=GitPatches(),  # S3.8
                signer=GitPatches(),  # S3.9
                ledger=Ledger(root),  # U11
            )
            holder["s"] = sup
            try:
                sup.run(watch=True)
            except Exception as e:  # S5.2a: the supervisor is started again
                what = f"{type(e).__name__}: {e}"
                print(f"the supervisor stopped on {what}; started again in 10 s", flush=True)
                halt.wait(10)
            finally:
                holder.pop("s", None)
                lock.release()

    if args.demo and args.screenshots:  # U7a
        from .adapters import screenshots

        frozen = demo.service(lambda: screenshots.CLOCK)
        for path in screenshots.capture(lambda: make_server(frozen, 0), Path(args.screenshots)):
            print(path)
        return EXIT_OK
    if args.demo:
        service = demo.service(time.time)
    else:
        gh = GhCli()
        ledger = Ledger(root)
        service = UiService(
            store,
            RepoList(root),
            gh,
            TaskFactory(gh, time.time),
            post,
            time.time,
            info,
            transcripts=TranscriptStore(root),
            projects=_projects(args.bridge_port),
            on_parallel=set_parallel,
            settings=Settings(root),
            on_remove=remove,
            ledger=ledger,
        )
        ledger.backfill(store.all())  # U11: once, from the tasks already settled
        threading.Thread(target=supervise, name="supervisor", daemon=True).start()
        settings = Settings(root)  # S3.7: the page's watches, read on every look
        threading.Thread(
            target=watch_loop,
            args=(Watcher(gh, store, TaskFactory(gh, time.time)),
                  lambda: watches_from(settings.watches()), post, halt),
            name="watch", daemon=True,
        ).start()  # fmt: skip
    try:
        server = make_server(service, args.port)
    except OSError as e:
        print(f"cannot serve on 127.0.0.1:{args.port}: {e}", file=sys.stderr)
        return EXIT_USAGE
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"WebAiAgent on {url}  (Ctrl+C stops it; unsettled tasks go on with `resume`)")
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopping")
    finally:
        halt.set()
        sup = holder.get("s")
        if sup is not None:
            sup.post(sup.stop)
        server.server_close()
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    root = args.state_dir
    store, lock = FileStore(root), Lock(root)
    match args.command:
        case "doctor":
            return doctor(args.port)
        case "ui":
            return _ui(args, store, lock, root)
        case "stats":  # U12
            ledger = Ledger(root)
            ledger.backfill(store.all())
            rows = model_stats(ledger.runs(), time.time(), args.days)
            if args.json:
                print(json.dumps(rows))
            else:
                _print_stats(rows)
            return EXIT_OK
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
            control.cancel(store, args.task, time.time())
            return EXIT_OK
        case "retry":
            try:
                for task_id in args.tasks:
                    control.retry(store, task_id, time.time())
            except ValueError as e:
                print(e, file=sys.stderr)
                return EXIT_USAGE
            print("queued again; a running webaiagent picks them up, else run: webaiagent resume")
            return EXIT_OK
        case "answer":
            try:
                control.answer(store, args.task, args.text)
            except ValueError as e:
                print(e, file=sys.stderr)
                return EXIT_USAGE
            args.parallel, args.port = 3, getattr(args, "port", 8765)
            return _supervise(store, lock, args, {args.task})
        case "watch":
            options = _options(args, _browser(args))
            watching = {parse_repo(r): (args.label, options) for r in args.repos}
            ids = {t.id for t in store.all() if not t.state.settled}
            return _supervise(store, lock, args, ids, watch=True, watching=watching)
        case "resume":
            ids = set(args.tasks) or {t.id for t in store.all() if not t.state.settled}
            for task_id in ids:
                control.resume(store, task_id, time.time())
            return _supervise(store, lock, args, ids, watch=args.watch)
        case "run" if args.json:
            return _run_json(args, store, lock)
        case "run" | "issues":
            gh = GhCli()
            browser = _browser(args)
            try:
                if args.command == "run":
                    tasks = _tasks_for_run(gh, args, browser)
                else:
                    repo = parse_repo(args.repo)
                    make, options = TaskFactory(gh, time.time), _options(args, browser)
                    tasks = [
                        make.for_issue(repo, n, options, title)
                        for n, title in gh.open_issues(repo, args.label, args.limit)
                    ]
            except ValueError as e:  # S3.3g: an option the provider cannot do
                raise SystemExit(str(e)) from e
                if not tasks:
                    print("no open issue without a pull request")
                    return EXIT_OK
            for t in tasks:
                store.save(t)
                print(f"{t.id}  queued  {t.label}  ({t.delivery.value})")
            return _supervise(store, lock, args, {t.id for t in tasks})
    return EXIT_USAGE  # pragma: no cover

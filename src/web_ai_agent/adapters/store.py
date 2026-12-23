"""Tasks as JSON files (SPEC §3.6), written atomically."""

from __future__ import annotations

import contextlib
import json
import os
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from ..domain.schedule import Schedule
from ..domain.task import Task, parse_repo
from ..domain.transcript import Entry, from_json, to_json
from ..domain.usage import Run, run_of


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "webaiagent"


class FileStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or state_dir()) / "tasks"
        self.root.mkdir(parents=True, exist_ok=True)

    def save(self, task: Task) -> None:
        path = self.root / f"{task.id}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(task.to_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def load(self, task_id: str) -> Task:
        path = self.root / f"{task_id}.json"
        if not path.exists():
            raise KeyError(f"no task {task_id}")
        return Task.from_dict(json.loads(path.read_text(encoding="utf-8")))

    def all(self) -> Iterator[Task]:
        tasks = []
        for path in self.root.glob("t*.json"):
            with contextlib.suppress(ValueError, KeyError, TypeError):
                tasks.append(Task.from_dict(json.loads(path.read_text(encoding="utf-8"))))
        yield from sorted(tasks, key=lambda t: t.created_at)

    def delete(self, task_id: str) -> None:
        """S3.5c."""
        (self.root / f"{task_id}.json").unlink(missing_ok=True)


class TranscriptStore:
    """Copies of conversations (S3.3d), one JSON file a task."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = (root or state_dir()) / "transcripts"
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, task_id: str) -> Path:
        if not task_id.isalnum():
            raise KeyError(f"no task {task_id}")
        return self.root / f"{task_id}.json"

    def save(self, task_id: str, entries: list[Entry]) -> None:
        path = self._path(task_id)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(to_json(entries), ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)

    def load(self, task_id: str) -> list[Entry] | None:
        path = self._path(task_id)
        if not path.exists():
            return None
        return from_json(json.loads(path.read_text(encoding="utf-8")))

    def has(self, task_id: str) -> bool:
        return self._path(task_id).exists()


def _windows_alive(pid: int) -> bool:
    """A process that can be waited for and has not ended (Win32 OpenProcess documentation)."""
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    synchronize, wait_timeout, access_denied = 0x00100000, 0x102, 5
    handle = kernel.OpenProcess(synchronize, False, pid)
    if not handle:
        return ctypes.get_last_error() == access_denied  # there, but somebody else's
    try:
        return bool(kernel.WaitForSingleObject(handle, 0) == wait_timeout)
    finally:
        kernel.CloseHandle(handle)


def _alive(pid: int) -> bool:
    if sys.platform == "win32":  # signal 0 is CTRL_C_EVENT there: os.kill would send a Ctrl+C
        return _windows_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass  # there, but somebody else's
    return True


class Lock:
    """One supervisor per state directory: a file holding the owner's pid."""

    def __init__(self, root: Path | None = None) -> None:
        self.path = (root or state_dir()) / "supervisor.lock"

    def holder(self) -> int | None:
        try:
            pid = int(self.path.read_text())
        except (OSError, ValueError):
            return None
        return pid if _alive(pid) else None

    def acquire(self) -> bool:
        if self.holder() not in (None, os.getpid()):
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(str(os.getpid()))
        return True

    def release(self) -> None:
        if self.holder() == os.getpid():
            self.path.unlink(missing_ok=True)


class RepoList:
    """The repositories the UI offers (SPEC §9 U1), in `<state dir>/repos.json`."""

    def __init__(self, root: Path | None = None) -> None:
        self.path = (root or state_dir()) / "repos.json"

    def all(self) -> list[str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        return sorted({str(r) for r in data}, key=str.lower)

    def _write(self, repos: list[str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(set(repos), key=str.lower), indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def add(self, repo: str) -> None:
        self._write([*self.all(), parse_repo(repo.strip())])

    def remove(self, repo: str) -> None:
        self._write([r for r in self.all() if r != repo])


class Settings:
    """The owner's settings the page changes (SPEC §9 U5b), in `<state dir>/settings.json`."""

    def __init__(self, root: Path | None = None) -> None:
        self.path = (root or state_dir()) / "settings.json"

    def _read(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def schedule(self) -> Schedule:
        try:
            return Schedule.from_dict(self._read().get("schedule") or {})
        except (ValueError, TypeError):
            return Schedule()

    def save_schedule(self, schedule: Schedule) -> None:
        self._write("schedule", schedule.to_dict())

    def watches(self) -> dict[str, Any]:
        """S3.7: `{repo: {"label": ..., "options": {...}}}`."""
        found = self._read().get("watches") or {}
        return found if isinstance(found, dict) else {}

    def save_watches(self, watches: dict[str, Any]) -> None:
        self._write("watches", watches)

    def _write(self, key: str, value: Any) -> None:
        data = {**self._read(), key: value}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)


class Ledger:
    """The model ledger (U11): `history.jsonl`, one line a settled task, never rewritten."""

    def __init__(self, root: Path | None = None) -> None:
        self.path = (root or state_dir()) / "history.jsonl"
        self._key: tuple[int, int] | None = None
        self._runs: list[Run] = []

    def append(self, run: Run) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(run.to_json(), ensure_ascii=False) + "\n")

    def runs(self) -> list[Run]:
        if not self.path.exists():
            return []
        st = self.path.stat()
        key = (st.st_size, st.st_mtime_ns)
        if self._key == key:
            return list(self._runs)
        found = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                found.append(Run.from_json(json.loads(line)))
        self._key, self._runs = key, found
        return list(found)

    def backfill(self, tasks: Iterable[Task]) -> int:
        """Once, when there is no ledger yet: a line for every task already settled."""
        if self.path.exists():
            return 0
        runs = sorted((r for t in tasks if (r := run_of(t)) is not None), key=lambda r: r.at)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            "".join(json.dumps(r.to_json()) + "\n" for r in runs), encoding="utf-8"
        )
        return len(runs)

"""SPEC S3.9 — the connector's commits rebuilt and signed, against a local bare repository."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.adapters.test_patches import ME, git, origin  # noqa: F401 - a fixture
from web_ai_agent.adapters.patches import GitPatches
from web_ai_agent.domain.resign import Rebuild
from web_ai_agent.ports import ResignRefused, SigningFailed

BRANCH = "feature/12-x"
REF = f"refs/heads/{BRANCH}"


def signer(tmp_path: Path, bare: Path, sign: bool = False) -> GitPatches:
    return GitPatches(tmp_path / "work", remote=lambda r: str(bare), identity=lambda: ME, sign=sign)


@pytest.fixture
def branch(tmp_path: Path, origin: Path) -> tuple[Path, list[str]]:  # noqa: F811
    """Two commits as the connector leaves them; the clone that pushed them and their ids."""
    work = tmp_path / "chat"
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    git(work, "checkout", "-q", "-b", BRANCH)
    for name in ("y", "z"):
        (work / f"{name}.txt").write_bytes(name.encode())
        git(work, "add", ".")
        when = ["-c", "user.name=Chat"]
        git(work, *when, "commit", "-q", "-m", f"Add {name}", "--date", "2026-12-01T10:00:00Z")
    git(work, "push", "-q", "origin", BRANCH)
    return work, git(work, "rev-list", "--reverse", "main..HEAD").split()


def rebuild(ids: list[str]) -> Rebuild:
    return Rebuild(head=ids[-1], commits=tuple((c, f"+ {i}\n") for i, c in enumerate(ids)))


def test_the_branch_is_replaced_by_the_same_files_as_the_owner_S3_9(
    tmp_path: Path,
    origin: Path,  # noqa: F811
    branch: tuple[Path, list[str]],
) -> None:
    _, ids = branch
    trees = git(origin, "log", "--format=%T", REF)
    signer(tmp_path, origin).resign("t1", "octo/widgets", BRANCH, rebuild(ids))
    assert git(origin, "log", "--format=%T", REF) == trees
    log = git(origin, "log", "-2", "--format=%an <%ae>|%cn|%aI|%s", REF).splitlines()
    who = "Owner Name <owner@example.org>|Owner Name|2026-12-01T10:00:00"
    assert [line.replace("+00:00", "").replace("Z", "") for line in log] == [
        f"{who}|+ 1",
        f"{who}|+ 0",
    ]
    assert git(origin, "log", "--format=%s", "main").strip() == "+ x"
    assert not (tmp_path / "work" / "t1-resign").exists()


def test_only_the_named_commits_are_rebuilt_S3_9(
    tmp_path: Path,
    origin: Path,  # noqa: F811
    branch: tuple[Path, list[str]],
) -> None:
    _, ids = branch
    signer(tmp_path, origin).resign("t1", "octo/widgets", BRANCH, rebuild(ids[1:]))
    assert git(origin, "rev-list", "--reverse", f"main..{REF}").split()[0] == ids[0]


def test_a_branch_that_moved_is_left_alone_S3_9(
    tmp_path: Path,
    origin: Path,  # noqa: F811
    branch: tuple[Path, list[str]],
) -> None:
    work, ids = branch
    (work / "late.txt").write_bytes(b"late")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "late")
    git(work, "push", "-q", "origin", BRANCH)
    head = git(origin, "rev-parse", REF)
    with pytest.raises(ResignRefused, match="moved"):
        signer(tmp_path, origin).resign("t1", "octo/widgets", BRANCH, rebuild(ids))
    assert git(origin, "rev-parse", REF) == head


def test_a_push_that_comes_in_between_wins_over_the_lease_S3_9(
    tmp_path: Path,
    origin: Path,  # noqa: F811
    branch: tuple[Path, list[str]],
) -> None:
    work, ids = branch

    class Raced(GitPatches):
        def _git(self, where: Path | None, *args: str) -> str:
            out = super()._git(where, *args)
            if args[0] == "clone":
                git(work, "commit", "-q", "--allow-empty", "-m", "late")
                git(work, "push", "-q", "origin", BRANCH)
            return out

    raced = Raced(tmp_path / "w", remote=lambda r: str(origin), identity=lambda: ME, sign=False)
    with pytest.raises(ResignRefused, match="moved"):
        raced.resign("t1", "octo/widgets", BRANCH, rebuild(ids))
    assert git(origin, "log", "-1", "--format=%s", REF).strip() == "late"


def test_a_merge_commit_is_left_alone_S3_9(
    tmp_path: Path,
    origin: Path,  # noqa: F811
    branch: tuple[Path, list[str]],
) -> None:
    work, ids = branch
    git(work, "checkout", "-q", "-b", "side", ids[0])
    git(work, "commit", "-q", "--allow-empty", "-m", "side")
    git(work, "checkout", "-q", BRANCH)
    git(work, "merge", "-q", "--no-ff", "-m", "merge", "side")
    git(work, "push", "-q", "origin", BRANCH)
    head = git(work, "rev-parse", "HEAD").strip()
    with pytest.raises(ResignRefused, match="merge commit"):
        signer(tmp_path, origin).resign("t1", "octo/widgets", BRANCH, rebuild([*ids, head]))
    assert git(origin, "rev-parse", REF).strip() == head


def configure(monkeypatch: pytest.MonkeyPatch, key: Path) -> None:
    pairs = {"gpg.format": "ssh", "user.signingkey": str(key)}
    monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(pairs)))
    for i, (name, value) in enumerate(pairs.items()):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{i}", name)
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{i}", value)


@pytest.mark.skipif(
    sys.platform == "win32" or not shutil.which("ssh-keygen"), reason="needs a throwaway ssh key"
)
def test_the_rebuilt_commits_are_signed_S3_9(
    tmp_path: Path,
    origin: Path,  # noqa: F811
    branch: tuple[Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = tmp_path / "key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    configure(monkeypatch, key)
    _, ids = branch
    signer(tmp_path, origin, sign=True).resign("t1", "octo/widgets", BRANCH, rebuild(ids))
    for commit in git(origin, "rev-list", f"main..{REF}").split():
        assert "BEGIN SSH SIGNATURE" in git(origin, "cat-file", "commit", commit)


def test_signing_that_fails_pushes_nothing_S3_9(
    tmp_path: Path,
    origin: Path,  # noqa: F811
    branch: tuple[Path, list[str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure(monkeypatch, tmp_path / "no-such-key")
    _, ids = branch
    with pytest.raises(SigningFailed):
        signer(tmp_path, origin, sign=True).resign("t1", "octo/widgets", BRANCH, rebuild(ids))
    assert git(origin, "rev-parse", REF).strip() == ids[-1]

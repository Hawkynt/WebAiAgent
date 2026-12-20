"""Local tests (SPEC S7.4): the test command a repository documents, and what a failed run says.

Finding the command is a guess on prose: the first inline code span or fenced line of the guides
that runs a known test runner. Pure.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

GUIDES = ("AGENTS.md", "CONTRIBUTING.md", "README.md")
TAIL_LINES, TAIL_CHARS = 40, 3000

_RUNNER = re.compile(
    r"(?<![\w-])(pytest|tox|dotnet test|npm test|npm run test|yarn test|pnpm test|cargo test"
    r"|go test|mvn test|gradle test|\./gradlew test|make test|ctest|phpunit|rspec)(?![\w-])"
)
_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
_INLINE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")


@dataclass(frozen=True)
class TestRun:
    __test__ = False  # not a pytest class

    ok: bool
    command: str
    output: str
    sha: str
    skipped: str = ""  # why nothing ran (no command found); counts as ok


def test_command(guides: dict[str, str]) -> str | None:
    """The first documented command that runs a test runner, in the order of `GUIDES`."""
    for name in GUIDES:
        text = guides.get(name, "")
        candidates: list[tuple[int, str]] = []
        for m in _FENCE.finditer(text):
            offset = m.start(1)
            for line in m.group(1).splitlines():
                candidates.append((offset, line.strip().removeprefix("$ ")))
                offset += len(line) + 1
        without_fences = _FENCE.sub(lambda m: " " * len(m.group(0)), text)
        candidates += [(m.start(), m.group(1).strip()) for m in _INLINE.finditer(without_fences)]
        for _, code in sorted(candidates):
            if _RUNNER.search(code):
                return code
    return None


test_command.__test__ = False  # type: ignore[attr-defined]


def failure(run: TestRun) -> str | None:
    """The blocking finding of a failed run: its command and the tail of its output."""
    if run.ok:
        return None
    tail = "\n".join(run.output.rstrip().splitlines()[-TAIL_LINES:])[-TAIL_CHARS:]
    return f"local tests failed: {run.command}\n{tail}"

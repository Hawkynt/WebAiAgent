# Agent guide — WebAiAgent

Working agreement for **all** coding agents and human contributors in this repository. These rules
are not optional.

## What this is

A Python (3.12+) command-line supervisor that works GitHub issues to pull requests through the
owner's own signed-in chat sessions (ChatGPT first). It steers the browser through AiShellExtension's
local bridge (`POST /cmd` on `127.0.0.1:8765`), has the chat's GitHub connector do the work, and
checks the result through `gh`. Standard library only at runtime.

**[`docs/SPEC.md`](docs/SPEC.md) is the specification and is authoritative.** When code and spec
disagree, the spec wins unless the spec is being revised in the same change. Use its ubiquitous
language (§2): task, issue, text issue, provider, session, connector, delivery, work prompt, report,
observation, follow-up, review, finding, bridge, supervisor. Cite requirement ids (`S5.4`) in commit
bodies and test names.

## Layout

| Path | What |
|---|---|
| `src/web_ai_agent/domain/` | Pure: task, report, supervision rules, prompts, review. No I/O, no clock, no adapters. |
| `src/web_ai_agent/ports.py` | Protocols the application needs: `Chat`, `GitHub`, `Store`, `Clock`, and their errors. |
| `src/web_ai_agent/adapters/` | `bridge` (aishell HTTP gate), `chatgpt` (the selector table), `github` (gh CLI), `store` (JSON files, lock). |
| `src/web_ai_agent/application/` | The supervisor: ticks, carries out the domain's decisions. |
| `src/web_ai_agent/cli.py` | The command line (SPEC §8). |
| `tests/` | `domain/`, `adapters/` (scripted bridge, recorded gh shapes), `application/` (fakes in `fakes.py`). |

## Commits

- One concern per commit. Every subject line starts with a prefix: `+` added · `-` removed ·
  `*` changed · `#` bug fixed · `!` critical to-do. Never start with "fix"/"changed"/"modified".
- The body is change lines with the same prefixes, not prose.
- **No AI traces anywhere**: no `Co-Authored-By` AI lines, no "Generated with" footers, no agent
  mentions in messages, comments, authorship or docs. Author identity is the maintainer's own.
- Commits and tags are signed.

## The loop

1. Spec first (`docs/SPEC.md`), then the failing test, then the code.
2. `ruff check . && ruff format --check . && mypy && pytest -q` green before every commit.
3. Push a working branch and open a pull request to `main`; never push to `main`. The merge train is
   the only way in (see CONTRIBUTING.md).

## Rules that are easy to break

- **The domain stays pure.** `domain/` imports nothing from `adapters/`, `application/`, `ports.py`
  or the standard library's I/O. Time comes in as a number.
- **No runtime dependencies.** Dev tools only in `[project.optional-dependencies].dev`.
- **Selectors are a hypothesis** about a third-party page. They live in the one table in
  `adapters/chatgpt.py`, with the date they were checked in SPEC §6.2. A mismatch fails loudly
  ("composer not found"); never guess, never click by visible text that could match the sidebar.
- **No `eval` on chat sites**: their content security policy forbids it; use `outline`, `text`,
  `click`, `type`, `press`, `wait`.
- **Visible, not stealthy.** Every bridge command carries a `say` naming the task.
- **Never merge, never close issues, never push to a base branch** — not WebAiAgent, not the prompts
  it sends.
- Tests never talk to the real bridge or GitHub; `live` tests are opt-in and never run in CI.

# WebAiAgent

[![License](https://img.shields.io/github/license/Hawkynt/WebAiAgent)](https://github.com/Hawkynt/WebAiAgent/blob/main/LICENSE)
[![Language](https://img.shields.io/github/languages/top/Hawkynt/WebAiAgent?color=8957D5)](https://github.com/Hawkynt/WebAiAgent)

[![CI](https://github.com/Hawkynt/WebAiAgent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Hawkynt/WebAiAgent/actions/workflows/ci.yml)
![Last Commit](https://img.shields.io/github/last-commit/Hawkynt/WebAiAgent?branch=main)
![Activity](https://img.shields.io/github/commit-activity/m/Hawkynt/WebAiAgent)

[![Stars](https://img.shields.io/github/stars/Hawkynt/WebAiAgent?color=FFD700)](https://github.com/Hawkynt/WebAiAgent/stargazers)
[![Forks](https://img.shields.io/github/forks/Hawkynt/WebAiAgent?color=008080)](https://github.com/Hawkynt/WebAiAgent/network/members)
[![Issues](https://img.shields.io/github/issues/Hawkynt/WebAiAgent)](https://github.com/Hawkynt/WebAiAgent/issues)
![Code Size](https://img.shields.io/github/languages/code-size/Hawkynt/WebAiAgent?color=4CAF50)
![Repo Size](https://img.shields.io/github/repo-size/Hawkynt/WebAiAgent?color=FF9800)

[![Release](https://img.shields.io/github/v/release/Hawkynt/WebAiAgent)](https://github.com/Hawkynt/WebAiAgent/releases/latest)
[![Nightly](https://img.shields.io/github/v/release/Hawkynt/WebAiAgent?include_prereleases&sort=date&filter=nightly-*&label=nightly&color=FF9800)](https://github.com/Hawkynt/WebAiAgent/releases)
[![Downloads](https://img.shields.io/github/downloads/Hawkynt/WebAiAgent/total)](https://github.com/Hawkynt/WebAiAgent/releases)

> Turn GitHub issues into reviewed pull requests with the ChatGPT subscription you already pay for.
> WebAiAgent opens chats in your own signed-in browser, has ChatGPT's GitHub connector do the work
> spec-first and test-first, and keeps watch: it recovers lost tabs and failed answers, checks every
> pull request against your house rules and sends the chat back until it passes. Several issues run
> at once.

![WebAiAgent's dashboard: the pipeline of tasks from queued to done, success rate, a day of finished pull requests, and below it repositories, issues and the basket](screenshots/main.png)

## 🧭 Vision

A chat subscription is a capable coding agent that only lacks hands and patience. It can read a
repository, push a branch and open a pull request through its GitHub connector, but someone has to
start the chat, phrase the task, notice when the answer died halfway, and check that what came out is
actually mergeable. WebAiAgent is that someone. It drives the chat sites the way you would, in your
browser and visible step by step, through [AiShellExtension](https://github.com/Hawkynt/AiShellExtension)'s
bridge, so no API key, no scraping account and no extra bill are involved.

The goal is that the issue tracker is the only interface: name an issue, or a whole repository's
backlog, and get back draft pull requests that were written specification first, with behaviour as
scenarios, in the domain's language and test first, that link their issue, carry no AI attribution,
and whose CI is green. What the chat cannot do itself, building and running the tests, WebAiAgent
checks through the pull request's own CI and feeds back into the same conversation.

ChatGPT, Gemini and Claude can do the work (`--provider`, or *Chat* in the basket). Gemini and Claude
can read a repository but not push to it, so their change comes back as a patch that WebAiAgent
commits, signs and pushes itself; their tab comes to the front for a moment while a message is typed.

## ✨ Features

- **A page to steer it** — `webaiagent ui`: a dashboard shows the pipeline from queued to done,
  what needs you, the success rate, the median time and a day of finished work; add repositories,
  pick issues into a basket, choose model and thinking, press **Work**; every task shows its state,
  runtime, pull request, checks and chat, with the full status, question and findings as tooltips.
  Repository names and ChatGPT projects complete as you type (a new project name is created); each
  repository shows its open issue count; labels keep their GitHub colours; issues are grouped by
  milestone, a group picked or folded at once; hovering a title shows the issue's text.
- **The conversation stays readable** — before a chat is archived or deleted, the whole conversation
  is copied: 📜 in the grid shows your prompts, ChatGPT's answers, highlighted code, drawn Mermaid
  diagrams and its activity, darkened. A failed chat is asked to explain what stopped it, and the
  state's tooltip shows that.
- **Your session, your browser** — works through the ChatGPT account you are signed in to; every
  click shows in the tab's AiShell step log.
- **Issue or text** — `owner/repo#12`, a repository's open backlog, or an issue written on the
  command line (optionally filed on GitHub first).
- **Same repository or fork** — pushes to the repository when you may, otherwise to your fork with
  the pull request against upstream; the fork is created when missing.
- **SDD → BDD → DDD → TDD** — the work prompt asks for the specification first, scenarios, the
  domain's language and failing tests before code, and lets the repository's own `AGENTS.md`,
  `CLAUDE.md` and `CONTRIBUTING.md` override the defaults.
- **Plain conversation** — the prompts read like a colleague asking; ChatGPT ends with an ordinary
  line `Status: done - <pull request> - what changed`, and a pull request found on GitHub counts even
  when that line is missing.
- **Drafts for people to finish** — the connector cannot sign commits or run tests, and the prompt
  says so up front: it commits anyway, checks the pull request's CI, and leaves a draft whose body
  lists what could not be verified.
- **Model and thinking** — `--model GPT-6.2 --thinking high` picks them in ChatGPT's own picker per
  task.
- **Projects and a tidy history** — `--project "My project"` opens the chats in a ChatGPT project;
  `--cleanup archive|delete` removes a finished task's chat from the recent list, done or failed;
  every finished task closes its tab. `--park` (the basket's "close tabs while it works") closes a
  chat's tab while ChatGPT answers and looks again every three minutes.
- **Many at once** — `--parallel N` chats side by side, the rest queued.
- **Recovers** — lost tabs are reopened at the conversation's URL, failed answers retried, lost
  messages resent, stalled answers reloaded, chats that stop early nudged; a closed bridge or browser
  is waited for. Tasks survive a restart: `webaiagent resume`.
- **Pauses instead of failing** — signed out: every task of that browser waits for you; usage limit:
  the task waits it out.
- **Local review** — the reported pull request is checked through `gh`: right repository, base and
  head, links its issue, prefixed commit subjects, no AI traces, a test changed, CI green. Findings go
  back into the same chat until it passes; `--ready` then marks the draft ready.
- **Asks instead of guessing** — a question from the chat becomes `needs-input`;
  `webaiagent answer` sends your reply.
- **No dependencies** — Python standard library only, like the bridge it talks to.

## 📦 Installation

Requires Python 3.12 or newer, [`gh`](https://cli.github.com) logged in as you, and
[AiShellExtension](https://github.com/Hawkynt/AiShellExtension) installed in a browser that is signed
in to ChatGPT, with its bridge running (`aishell serve`, or any MCP client that started `aishell mcp`)
and the browser's **port** switched on. In ChatGPT, connect the **GitHub** app and give it access to
the repositories (and forks) you want worked.

```bash
pipx install git+https://github.com/Hawkynt/WebAiAgent
# or
uv tool install git+https://github.com/Hawkynt/WebAiAgent
```

Or from a clone: `./install.sh` makes a `.venv` in the folder, installs WebAiAgent into it and links
`webaiagent` into `~/.local/bin`; run it again to update, `./install.sh --uninstall` removes the link.
`./install.sh --service` also runs it as a systemd user service that starts at login and is restarted
whenever it ends (`WEBAIAGENT_PARALLEL` sets how many tasks run at once, default 5); its log is
`journalctl --user -u webaiagent -f`.

## 🚀 Quick start

```bash
webaiagent                                         # opens the page on http://127.0.0.1:8766/
webaiagent ui --demo                               # the same page on invented data
webaiagent doctor                                  # bridge, browsers, gh
webaiagent run Hawkynt/WebAiAgent#1 --browser vivaldi --model GPT-6.2 --thinking high
webaiagent issues owner/repo --label good-first-issue --limit 3 --parallel 3
webaiagent watch owner/repo --label web-ai          # keep working what gets the label (or 👁 on the page)
# run, issues and resume open the page too while they work (--no-ui to leave it out)
webaiagent run --repo owner/repo --text "Add a --json flag to the status command" --file-issue
webaiagent status
webaiagent answer t3f9a1c "Option B, keep the old flag as an alias."
webaiagent resume
```

## 🖼️ Screenshots

Taken from `webaiagent ui --demo` and refreshed by CI on every push (`--screenshots`).

| | |
| --- | --- |
| ![Issues of a repository picked into the basket, with model and thinking chosen](screenshots/basket.png) | ![Answering a task's question from the grid](screenshots/answer.png) |
| **Basket** — issues already in flight or with an open pull request are marked and cannot be picked twice. | **Answer** — a question from the chat, answered in place; the supervisor sends it into the same chat. |
| ![The whole page in the light theme: dashboard, issues, basket and every task](screenshots/light.png) | ![A copied conversation with code and a diagram](screenshots/conversation.png) |
| **Light theme** — follows the system setting; every task with its state, pull request and checks. | **Conversation** — the copy kept after the chat is gone, with highlighted code and a drawn diagram. |
| ![The schedule: a week grid of half hours, the nights green](screenshots/schedule.png) | ![The context menu of two picked tasks](screenshots/menu.png) |
| **Schedule** — when queued tasks may start: paint half hours of the week green or red. | **Context menu** — a right-click on picked tasks: Retry, Resume, Remove, Cancel. |
| ![Each model's success rate, median time, reviews and nudges, with its weekly success over half a year](screenshots/models.png) | |
| **Models** — every finished task is kept in a ledger: which model did how well, and whether it gets better or worse week by week (`webaiagent stats`). | |

## 🔄 How a task runs

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> opening: a slot is free
    opening --> prompting: chat open, GitHub attached
    prompting --> working: work prompt sent
    working --> working: nudge · retry · resend · reopen · reload
    working --> reviewing: report names a pull request
    working --> needs_input: the chat asks
    needs_input --> working: webaiagent answer
    working --> paused: signed out · usage limit
    paused --> working: resume · limit over
    reviewing --> working: blocking findings
    reviewing --> done: review passes
    working --> failed: recoveries used up · chat reports failure
```

The prompts read like a developer's messages, and the chat ends every answer with one plain status
line (`Status: done - <pull request> - what changed`, or `question`, `stuck`, `working`); that, not
guesswork on the prose, decides the next step. The full behaviour is specified in
[docs/SPEC.md](docs/SPEC.md).

## 🗺️ Roadmap

- [x] **F0 Foundation** — task model, report, supervision rules, prompts and review as a pure domain;
  bridge client; ChatGPT adapter on selectors checked against chatgpt.com; `gh` adapter; supervisor
  with parallel tasks and recovery; JSON task store; CLI; CI.
- [x] **F0.1 Page** — `webaiagent ui`: dashboard, repositories, issues, basket, model and thinking, a
  live task grid; a demo mode whose screenshots CI refreshes.
- [x] **F1 Live hardening** — `pytest -m live` re-checks the selector table on the real chatgpt.com
  (opens one chat in the background, attaches GitHub, sends nothing); seen pages are fixtures. The
  retry control and the signed-out page remain unobserved hypotheses.
- [x] **F2 Local verification** — `--local-tests` (the basket's "run the tests here"): the pull
  request's head commit is cloned under `~/tmp`, the test command its guides document runs in the
  background, failures go back into the chat. Opt-in: it runs the pull request's code.
- [x] **F3 Patch delivery** — `--patch` (the basket's "the chat sends a patch"): a chat that can only
  read sends a `git format-patch` series; WebAiAgent applies it as you, signs, pushes the branch and
  opens the draft pull request. Fixes come as new commits on top, never force-pushed.
- [x] **F3.1 Re-signing** — `--resign`: the connector's unsigned commits are rebuilt once, signed as
  you and with house subjects, and pushed over the chat's own unmerged branch (with a lease). Opt-in:
  it is the only thing that ever force-pushes.
- [x] **F4 Claude provider** — `--provider claude`: claude.ai reads public repositories through its
  web access and sends a patch. No model choice, projects or chat cleanup yet.
- [x] **F5 Gemini provider** — `--provider gemini`: the repository is imported into the chat with
  Gemini's *Code importieren*, the change comes back as a patch. No model choice, projects or chat
  cleanup yet.
- [x] **F6 Watch mode** — `webaiagent watch owner/repo --label L`, or 👁 beside a repository on the
  page: issues that get the label become tasks; an idle label costs no rate limit (ETag, `304`).
- [x] **F7 For other programs** — `webaiagent run owner/repo#n --json`: works the issue without the
  page and prints the result as JSON, so a fleet such as
  [GitHubIssueWorker](https://github.com/Hawkynt/GitHubIssueWorker)'s can hand issues to a web chat;
  with `--patch` every commit is signed here. The worker kind on its side is still to come.

## 🏗️ Architecture

```text
src/web_ai_agent/
  domain/        pure: task, report, supervision rules, prompts, review — no I/O
  ports.py       what the application needs: Chat, GitHub, Store, Clock
  adapters/      bridge (aishell HTTP gate), chatgpt (selectors), github (gh CLI), store (JSON files)
  adapters/web   the page's HTTP side (loopback, Host-checked) and ui.html
  application/   supervisor (the tick loop that runs many tasks), task creation, the UI's service, demo
  cli.py         the command line
```

The supervisor never blocks on a chat: each tick it observes every running session once, the domain
decides the one next step, and the adapters carry it out.

## 🔌 Dependencies

None at runtime beyond the Python standard library. External programs: `gh`, and the aishell bridge
of AiShellExtension.

## ⚠️ Limitations

- Chat sites are not a published interface. The selectors are checked against the live site (date in
  the spec) and fail loudly when the site changes; expect to update them.
- ChatGPT's GitHub connector pushes commits that are not signed; a squash merge signs the result.
- The chat cannot build or run tests; WebAiAgent relies on the pull request's CI for that until F2.
- New chats open in the foreground of the chosen browser.
- Gemini and Claude ignore a tab in the background: while they type a message or use a menu, their
  tab is brought to the front, then your tab again. Claude reads only public repositories; Gemini
  asks once whether to link your GitHub account, which you answer in the browser.
- One supervisor per state directory; the lock uses process ids and is meant for one machine. The
  page runs the supervisor itself; while another `webaiagent` holds the lock, it takes the work over.
- The page has no login: it answers only on 127.0.0.1, to its own host name, and changes need a
  custom header a foreign site cannot send.

## 🛠️ Building

```bash
uv venv && uv pip install -e '.[dev]'
ruff check . && ruff format --check . && mypy && pytest -q
```

## 🤝 Contributing

Read [CONTRIBUTING.md](CONTRIBUTING.md) and, for coding agents, [AGENTS.md](AGENTS.md). The
specification in [docs/SPEC.md](docs/SPEC.md) comes first; every behaviour starts as a failing test.

## 🆘 Getting Help

Open an issue with the output of `webaiagent doctor`, `webaiagent status <task>` and, for a page
that was not understood, the step log of its tab.

## ❤️ Support

If this project saves you time or money, consider supporting its development:

[![GitHub Sponsors](https://img.shields.io/badge/GitHub-Sponsor-EA4AAA?logo=githubsponsors)](https://github.com/sponsors/Hawkynt)
[![PayPal](https://img.shields.io/badge/PayPal-Donate-00457C?logo=paypal)](https://www.paypal.me/hawkynt)

## 📜 License

Licensed under LGPL-3.0-or-later — see [LICENSE](LICENSE).

# WebAiAgent — specification

This document is authoritative. The README summarizes it; code and tests follow it. A behaviour that
is not written here is not promised. Requirement ids (`S3.2`) are cited in commit bodies and tests.

## 1. Purpose

WebAiAgent works GitHub issues to pull requests **through the owner's own, signed-in chat sessions**
on chat sites (ChatGPT first; Claude and Gemini later). It does not use an API key or a paid API: it
opens a chat in the owner's browser, the way the owner would, tells the chat what to do, and has the
chat's own GitHub connector read the repository, push a branch and open the pull request. WebAiAgent
supervises the chat, recovers from what goes wrong, checks the result against the house rules and
sends the chat back to work until the pull request is usable.

It steers the browser through [AiShellExtension](https://github.com/Hawkynt/AiShellExtension)'s
local bridge, so every step it takes is visible in the tab's step log, and it acts only while the
owner has that browser's port switched on.

## 2. Ubiquitous language

| Term | Meaning |
| --- | --- |
| **Task** | One unit of work: a repository, an issue, and the pull request that should come of it. |
| **Issue** | What to do: a GitHub issue (`owner/repo#12`) or a **text issue**, a description given on the command line. |
| **Provider** | A chat site WebAiAgent can steer: `chatgpt`, `gemini` (gemini.google.com) or `claude` (claude.ai). Each has a table of selectors (§6), a hypothesis about a third-party page. |
| **Session** | The chat a task runs in: one browser tab, one conversation, its URL once the provider has assigned one. |
| **Connector** | The provider's own way to read GitHub: ChatGPT's *GitHub* app, attached to a message as `$github`, acting with the owner's GitHub account; Gemini's *Code importieren* (a repository imported into the chat); Claude's web access to github.com. |
| **Delivery** | Where the pull request comes from: `direct` (a branch in the repository itself) or `fork` (a branch in the owner's fork, the pull request against the upstream repository). |
| **Work prompt** | The first message of a session: the issue, the method (SDD, BDD, DDD, TDD), the house rules, the delivery and the report format (§4). |
| **Report** | The machine-readable block the provider ends every answer with (§4.3). |
| **Observation** | What WebAiAgent reads from a session's tab at one moment (§5.2). |
| **Follow-up** | A later message in the same session: a nudge, a review of the pull request, or the owner's answer to a question. |
| **Review** | WebAiAgent's own check of the pull request the provider reported (§7). Its blocking **findings** go back to the session as a follow-up. |
| **Bridge** | `aishell`, the local process of AiShellExtension on `127.0.0.1:8765` (§6.1). |
| **Supervisor** | The loop that runs many tasks at once, each in its own session (§5). |

## 3. Tasks

- **S3.1** A task is created from `owner/repo#n` (a GitHub issue) or from `owner/repo` plus a text
  issue (`--text`, or `--text-file`). A task has a short id (`t` + 6 hex digits) that names it in every
  command and in the state directory.
- **S3.1a** `--browser` names the browser on the bridge; without it the one connected browser is used,
  and with several connected the command refuses to guess.
- **S3.2** A task's **delivery** is `direct` when the owner can push to the repository, else `fork`.
  `--fork` forces `fork`. For `fork` the owner's fork is created when missing (`gh repo fork
  --clone=false`); the provider's connector must have access to it.
- **S3.3** The base branch is the repository's default branch unless `--base` names another.
- **S3.3a** A task may name the provider's **model** (`--model`, its name as the provider shows it,
  e.g. `GPT-6.2`) and **thinking** effort (`--thinking`: `instant`, `medium`, `high`). Unnamed, the
  provider's current choice stays.
- **S3.3g** A task names its **provider** (`--provider`, the basket's provider): `chatgpt` (default),
  `gemini` or `claude`. Gemini and Claude can read a repository but not push to it, so their tasks
  always use **patch delivery** (S3.8). They support no project (S3.3b) and keep the provider's
  current model (S3.3a): a task that names a project, a model or a thinking effort for them is
  refused when it is made. Each provider is a session in a browser of its own key `(provider, browser)`.
- **S3.3b** A task may name a ChatGPT **project** (`--project`, its name as the sidebar shows it); its
  chat is opened in that project. Unnamed, chats open outside any project. A project that is not
  found is **created** under that name (§6.5) and then entered; one that cannot be created fails the
  opening loudly ("project <x> not found").
- **S3.3c** A task says what becomes of its chat once it is settled, `done` or `failed`
  (`--cleanup`): `keep` (default), `archive` (gone from the recent list, kept in the archive) or
  `delete`. Either way its tab is closed: no settled task leaves a tab open. A cleanup that does not
  work is recorded as a note; the task keeps its state.
- **S3.3f** A task can **park** its chat (`--park`, the basket's "close tabs while it works"): see
  S5.13. Off by default.
- **S3.3d** Before a settled task's chat is cleaned up or its tab closed, the conversation is
  **copied** into `<state dir>/transcripts/<task>.json` (§6.6), so it stays readable once the chat is
  gone. A copy that fails is a note.
- **S3.3e** A task that fails while its chat is open, for any reason but the chat's own `Status:
  stuck` (whose reason already explains it) or the owner's cancel, first asks the chat to explain:
  "Something went wrong and I'm stopping here. Could you explain in a few sentences what happened and
  what stopped you?". The answer, once it comes (at most `explainMax`, 10 min), is kept as the task's
  **explanation**; then the transcript is copied and the chat cleaned up.
- **S3.4** **Given** `--file-issue` and a text issue, **then** the text is filed as a GitHub issue first
  and the task continues as a task on that issue. Without it, the text goes into the work prompt only.
- **S3.5** Task states: `queued` → `opening` → `prompting` → `working` → `reviewing` → `done`, with
  `needs-input`, `paused` and `failed` on the side. Every change of state is appended to the task's
  history with a timestamp and a reason.
- **S3.5b Still to do.** **Given** a task for a GitHub issue **when** it is about to open a chat,
  **then** the issue is looked up on GitHub first: closed, the task is `done` with "skipped: the
  issue is closed on GitHub"; referenced by an open pull request other than the task's own, it is
  `done` with "skipped: already in <pull request>". No chat is opened for it. **Given** a `working`
  task whose pause is over (S5.10), the issue is looked up the same way: closed, the task is `done`
  with the same reason; with comments added since the task started, the nudge first asks the chat
  to read those new comments. The chat always reads the issue and all its comments when it starts
  (§4.1), so a task started later sees what was added in between.
- **S3.5c Remove.** **Given** any task, in any state, **when** the owner removes it (*Remove* in the
  task grid), **then** it is deleted at once, without cancelling or resuming it first: a tab it has
  open is closed, after its chat is archived or deleted as the task's cleanup says (S3.3c); it leaves
  the task list and its issue can be picked again. A pull request it opened stays on GitHub. *Remove
  queued* removes, at once, every task that never opened a chat (`queued`, or `paused` before it
  opened one).
- **S3.5a Retry.** **Given** a `failed` task, **when** the owner retries it (*Retry* in the task grid,
  `webaiagent retry`), **then** it goes back to `queued` as a fresh attempt: a new chat, no tab, and
  recoveries, nudges, reviews, findings, question and explanation start anew; repository, issue and
  options stay, and the history keeps the earlier attempt. A pull request the failed attempt left is
  kept, and the new work prompt asks to continue on it rather than open another (§4.1). Only a
  `failed` task can be retried.
- **S3.7 Watch.** **Given** a watched repository and label (`webaiagent watch owner/repo --label L`,
  or 👁 beside a repository on the page) **when** an open issue carries the label, **then** a task is
  created for it with the watch's options and supervised, unless the issue already has a task, in
  any state (a failed one is the owner's to retry), or an open pull request references it. The
  label is looked at every 2 minutes (`--interval`) by a conditional request: the issue list is
  asked for with the `ETag` of the last answer, and an unchanged list answers `304 Not Modified`,
  which costs no rate limit. Pull requests in the answer are not issues and are left out. The page's
  watches are kept in `settings.json` with the basket's options at the moment the watch was set;
  the loop goes on like `resume --watch`.
- **S3.8 Patch delivery.** For a chat whose connector can read a repository but not push
  (`--patch`, the basket's "the chat sends a patch"). The work prompt says that pushing, opening the
  pull request and running checks are WebAiAgent's part even where the repository's guides ask for
  them. **Given** such a task, **when** its answer ends with `Status: patch - <one line>` — or holds
  a `diff --git` whatever its line says, unless it asks a question (claude.ai answered `stuck: I
  cannot push` under a patch on 2026-12-20) — **then** WebAiAgent takes the answer's last code block that
  holds a `diff --git` (a `git format-patch` series, or a plain diff), at most 500 000 characters,
  and:
  1. clones the repository's base branch (or, once a pull request exists, its head branch) under
     `~/tmp/webaiagent/worktrees/<task>-patch`;
  2. applies it: a series with `git am -3`, its `From:` headers replaced by the owner's git identity;
     a plain diff with `git apply --3way --index` and one commit whose subject is the status line's
     text (prefixed `* ` when it has no house prefix). Every commit is signed (`-S`);
  3. pushes the branch (`feature/<n>-<slug>`) to the repository, or to the fork for `fork`;
  4. the first time, opens the draft pull request itself: title the first commit's subject, body
     `Closes #n`, the commit subjects as lines, and what was not verified;
  5. removes the folder, and reviews the pull request like any other (§7).

  A patch that does not apply goes back into the chat with git's message and the base commit it was
  tried on (a review round). Review findings in patch mode ask for **new commits on top of the
  branch's head commit**, never a rewritten series, so nothing is force-pushed. Signing that fails
  fails the task ("signing failed: …"); nothing unsigned is pushed.
- **S3.9 Re-sign.** ChatGPT's connector pushes unsigned commits with prose bodies. Off by default;
  `--resign` is the owner's word that the chat's own unmerged branch may be rewritten once. **Given**
  such a task **when** its reported pull request is reviewed and holds unsigned commits, **then**,
  before the review, WebAiAgent rebuilds them from the first unsigned one on: the same files and
  author date, the owner as author and committer, signed (`-S`), the subject with a house prefix
  (`* ` when it has none), and of the body only the prefixed lines and the issue links
  (`--commit-style any` keeps the messages). It pushes them over the branch with
  `--force-with-lease` on the head commit it read, and reviews the pull request again a minute later.
  It does this at most once a task; commits the chat adds afterwards stay as they are.

  The branch is left alone, with the note `not re-signed: <why>`, when it is not the task's own
  feature branch (the base branch, `main`, `master`, another repository), when a signed commit follows
  an unsigned one, when it holds a merge commit, when it has moved meanwhile, or when signing fails.
  Nothing else in WebAiAgent ever force-pushes.
- **S3.6** Tasks are kept as one JSON file each under `$XDG_STATE_HOME/webaiagent/tasks/`
  (`~/.local/state/webaiagent/tasks/`), written atomically after every change of state. A task survives
  the process: `webaiagent resume` picks up every task not `done` or `failed`.

## 4. The conversation

### 4.1 Work prompt

The work prompt is written in English and contains, in this order:

1. the request and the goal, written as one developer asks another: one pull request that resolves
   the issue;
2. the repository, the base branch, the issue (number, or the full text of a text issue) and the
   delivery (for `fork`: push to `<fork owner>/<name>`, open the pull request against
   `<owner>/<name>:<base>`);
   for a retried task with a pull request (S3.5a), that pull request: continue on its branch and
   update it instead of opening another;
3. the instruction to use the GitHub connector for everything on GitHub, and to read the
   repository's own agent and contribution guides (`AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`,
   `.github/copilot-instructions.md`) first — **they win over the defaults that follow**;
4. the method, in order: SDD (write or update the specification first), BDD (the requirement as
   given/when/then scenarios), DDD (the domain's own language, a pure domain model), TDD (the
   failing test first, then the code, then refactor); reuse before writing from scratch;
5. the default house rules: a branch `feature/<issue>-<slug>` (`feature/<slug>` for a text issue)
   from the base branch; commit subjects starting with one of `+ - * # !` and a space, one concern a
   commit, no prose bodies; **no trace of an AI** in branch names, commits, pull request title or body
   (no `Co-Authored-By` naming an AI, no "Generated with"); ordinary mentions of terms explicitly
   allowed for the task (S7.3) are an exception to the default naming rule, not to the attribution
   rule or the repository guides; the pull request body links the issue
   (`Closes #n`) and lists what was done as prefixed lines; open the pull request as a **draft**;
6. **the connector's limits are permitted**: its commits cannot be signed and it cannot build or run
   tests; it commits through the connector anyway and validates through the pull request's CI after
   each push. This overrides only the signing and local-validation rules of the repository's guides.
   Missing samples, fixtures or a reference implementation are no reason to ask either: it implements
   what the documentation supports and tests with data it constructs. Checks the connector cannot
   start (a workflow that needs dispatching) are listed as not run, not asked about.
   The pull request **stays a draft**; its body lists what could not be verified, so maintainers can
   test and finish it (the owner may still mark it ready, `--ready`);
7. what to do when it cannot finish: ask one concrete question with options and a recommendation
   instead of guessing; never merge, never close the issue, never push to the base branch;
8. the status line (§4.3), asked for the way a person would: finish each message with it.

The prompt and the follow-ups read as a person's messages: no tool's name, no markers, no code block
to fill in. Each follow-up, and the status-line reminder in it, is one of several wordings that
mean the same, picked at random each time, so a chat does not get the same sentence over and over.

The `$github` connector is attached to the work prompt (§6.3).

### 4.2 Follow-ups

- **Nudge** — sent when an answer ends without a report, or with `Status: working`: continue where
  you stopped, finish the pull request, end with the status line again. At most `maxNudges` (3) in a row.
- **Review** — sent when the review (§7) has blocking findings: the findings, one a line, the
  instruction to fix them on the same branch so the same pull request updates, and to end with the
  status line again. At most `maxReviews` (4) a task.
- **Answer** — the owner's reply to a question (`webaiagent answer <task> <text>`), sent verbatim with
  the reminder to end with the status line.

### 4.3 Report

Every answer ends with a status line, a sentence a person would write:

```
Status: done – https://github.com/owner/repo/pull/7 – sorted the widgets by name
Status: updated – https://github.com/owner/repo/pull/7 – the review's points are fixed
Status: question – A) … or B) …? I would take A, because …
Status: stuck – why it cannot be done
Status: working – what is left
```

The answer's text cannot be relied on to keep its line breaks: the page agent reads `innerText`,
which flattens an element the browser has not laid out (a background or covered window). So the
status line is found by its words, not by its line: the report is the **last** `Status:` followed by
one of the words below, and its value is everything after that word, up to the end of the answer.

| Word | Status | Value |
| --- | --- | --- |
| `done`, `opened` | `pr-opened` | the pull request URL, then a summary |
| `updated` | `pr-updated` | the pull request URL, then a summary |
| `question` | `needs-input` | the question with its options and recommendation |
| `stuck`, `failed`, `blocked` | `failed` | the reason |
| `working` | `working` | what is left |

- **S4.1** Words are case-insensitive; a dash or colon after the word is dropped. The pull request
  is the URL in the value, else the only pull request URL of the task's repository in the answer. The
  older report — a block between `WEBAIAGENT-REPORT` and `END-WEBAIAGENT-REPORT` holding a JSON
  object or `key: value` lines — is still read, so a chat begun with it can finish; when both are
  present, the later one counts.
- **S4.2** **Given** an answer without a status line **and** exactly one pull request URL of the
  task's repository in its text, **then** it counts as `pr-opened` with that URL. Several or none: no
  report.
- **S4.3** `Status:` followed by any other word counts as no report.
- **S4.4** A pull request link the chat draws as its number (`PR #18`, `#18`) in the status line
  counts as that pull request of the task's repository.
- **S4.5** **Given** an answer without a report that would be nudged, **when** exactly one open pull
  request of the task's repository, opened since the task was created, references its issue (closes
  or mentions it), **then** that pull request is reviewed instead (note "found on GitHub").

## 5. Supervision

### 5.1 The supervisor

- **S5.1** Runs up to `--parallel` tasks (default 3) at once, each in its own tab; the rest wait
  `queued` in order of creation.
- **S5.2** Works in **ticks**: each tick advances every running task by at most one step. A step never
  blocks longer than one bridge command (the bridge's own timeouts bound it); waiting is done by
  coming back on a later tick. A failure in one task never stops another.
- **S5.3** The loop ends when no task is running, queued, paused with a time to resume, or holding
  an owner's answer to send (`run`), or runs until interrupted (`resume --watch`). Ctrl+C stops after
  the current step; the tasks stay resumable.
- **S5.3a** One supervisor runs per state directory (a lock file holding its pid). It works **every**
  unsettled task in the directory, so a second `run` while one is running only queues its tasks and
  the running supervisor takes them over. The lock of a process that has ended does not count; asking
  whether it lives sends it nothing (on Windows signal 0 is a Ctrl+C).
- **S5.3b** An error in a step that is not one of §5.2 (a `gh` failure, a selector that missed) is a
  recovery: the step is tried again after 10 s, doubling; after `maxRecoveries` the task fails with
  the error.

### 5.2 Observations

Each tick a working task reads its tab and classifies it as one of:

| Observation | When |
| --- | --- |
| `generating` | the provider's stop control is present |
| `idle` | no stop control, a composer is present |
| `loading` | neither a composer nor the signed-out page: the page is still building |
| `error` | the provider shows a failed answer (an error notice, or a *Retry* control on the last answer) |
| `rate-limited` | the provider says a usage limit was reached |
| `logged-out` | the page offers to log in instead of a composer |
| `full` | the last turn says the conversation reached its maximum length (S5.14) |
| `tab-missing` | the bridge answers that the tab does not exist |
| `unreachable` | the bridge does not answer, or the browser is not connected |

An observation also carries the **id of the newest answer** (its first message id; the provider
renders old turns lazily, so answers are not counted), the text of that answer and the tab's URL.
It also says which answer has **begun** (ChatGPT: the last turn's key and how many `ChatGPT said:` it
holds; empty without one) and whether the newest answer is still **blank** (the last turn ends with
`ChatGPT said:` and nothing after it).

### 5.3 Rules

- **S5.4 Answer done.** An answer is complete when the observation is `idle`, the newest answer's id
  differs from the newest one when the last message was sent (a retried answer gets a new id in the
  same turn), and it stayed so for `quietSeconds` (5).
- **S5.5 Lost message.** **Given** a message was sent and no new answer and no `generating` were seen
  for `sendGraceSeconds` (90), **then** the message is sent again once; a second miss is an `error`.
  The same holds for an answer that ended without a new message ("the answer vanished"). Each
  recovery a task has already used doubles that wait (90 s, 3, 6, 12, 24 min), so `maxRecoveries`
  spans about 45 minutes: on 2026-12-14 ChatGPT left five PB-Compiler chats unanswered for ~25 min
  (generating, then dropping the turn); with a fixed wait all five failed within 15 min.
- **S5.5a Answer not on the page.** **Given** an `idle` look whose begun answer is another than when
  the message was sent, or whose new answer is blank, **then** the message was received: it is never
  sent again, even when no `generating` was seen. A blank answer is not complete (S5.4). **When** the
  answer is still not on the page after the wait of S5.5, **then** the tab is reloaded once, which
  counts as no recovery; only after another such wait is it "the answer vanished". Seen on PNGCrushCS
  #1499 (2026-12-13), twice: ChatGPT had opened its pull request, its last turn ended with an empty
  `ChatGPT said:`, and the message was sent again until the task failed.
- **S5.6 Tab lost.** **Given** `tab-missing`, or a command that finds the task's tab gone in any
  state (reviewing, sending a follow-up, answering, cleaning up), **then** the session URL is opened
  in a new tab and the task goes on; without a session URL (the prompt was never accepted) the task returns to `opening`. A
  just-sent chat's temporary address (`/c/local-…`) is not a session URL: reopened, it shows an empty
  chat (chatgpt.com, 2026-12-14); the real address follows within seconds.
- **S5.7 Provider error.** **Given** `error`, **then** the provider's retry control is used; when there
  is none, a nudge is sent. After `maxRecoveries` (5) recoveries without a complete answer in between,
  the task fails.
- **S5.2a Never stops.** The supervisor keeps going until it is told to stop: an error while
  handling one task in a tick (stepping, settling, saving) is logged and that task is tried again on
  the next tick, while the other tasks go on; should the supervisor itself still end with an error,
  `ui` logs it and starts it again after 10 s. `install.sh --service` installs WebAiAgent as a
  systemd user service that starts at login and is restarted whenever the process ends.
- **S5.8 Unreachable.** **Given** `unreachable`, **then** the task waits, retrying with a backoff of
  10 s doubling to 5 min; it is never failed for this alone. GitHub away — `gh` failing on the
  network (a timeout, a TLS handshake timeout, a reset or refused connection, an unresolved host,
  HTTP 502/503/504) — is the same: the task waits with "GitHub not reachable" and no recovery is
  counted. A `gh` call that has not returned after 120 s is stopped and counts as GitHub away. Any other `gh` failure is a GitHub error, shown as "GitHub: …".
- **S5.9 Logged out.** **Given** `logged-out`, **then** every task of that provider and browser is
  `paused` with the reason, until `webaiagent resume`.
- **S5.9a No browser chosen.** **Given** a task without a browser **and** several browsers connected
  to the bridge (its error `several browsers are connected`), **then** the task is `paused` with the
  reason "choose a browser"; it is not retried. Resuming it with a browser sets the task's browser
  and goes on.
- **S5.10 Rate limit.** **Given** `rate-limited`, **then** the task **and every other unsettled task
  of that provider and browser, queued ones included,** are `paused` for 30 min (or until the time
  the provider names, plus a minute); none is failed for it. When the time is up each goes back to
  where it was: a `working` one sends a nudge, a queued or opening one is queued again, a
  prompting one opens a new chat, the others return to their state. On chatgpt.com (2026-12-17)
  the usage limit replaces the composer with "You're out of usage until 12:37 PM — Upgrade or add
  credits for more now, or start a new Instant chat until usage resets." (the time is the next one
  on the local clock); a new chat then offers only the `Instant` thinking level, so a task that
  asks for another level and is offered nothing but `Instant` counts as `rate-limited` too, until
  the time the picker's menu names ("You're out of usage until 12:37 PM."; every model but the
  selected one is then `data-disabled`), else for 30 min. The notice ChatGPT shows when it switches
  to a bigger model ("Advanced models help ChatGPT do more for you, but you may reach your usage
  limits sooner.", 2026-12-21) is no limit.
- **S5.11a Loading.** **Given** `loading` for longer than `sendGraceSeconds`, **then** the tab is
  reloaded; this counts as a recovery (S5.7). **Given** the recoveries are used up and the page still
  shows no composer, **then** the task is not failed at once: it waits `ratePauseMinutes` (30) and
  starts its recoveries again; only after the third such wait does it fail. A composer gone for good
  is mostly the provider's doing (on 2026-12-17 ten chats lost theirs at the same minute when usage
  ran out), not the task's.
- **S5.11 Stuck.** **Given** `generating` for longer than `maxTurnMinutes` (90), **then** the tab is
  reloaded once; still generating after another 10 min counts as `error`.
- **S5.13 Parking.** **Given** a task that parks (S3.3f) **and** its answer has been `generating` for
  `parkAfterSeconds` (20) at a session URL, **then** its tab is closed and the task is **parked**: it
  stays `working`, without a tab. After `parkSeconds` (180) the session URL is reopened in a
  background tab and watched as before; an answer still generating parks it again. The answer goes on
  on the provider's side while no tab shows it (checked on chatgpt.com 2026-12-14: a 120-line answer
  closed after 6 s was complete when reopened). A follow-up reopens the chat first; so does the
  cleanup of a settled task whose chat is to be archived or deleted.
- **S5.14 Full chat.** **Given** `full` (chatgpt.com, 2026-12-16: "You've reached the maximum
  length for this conversation, but you can keep talking by starting a new chat."), **then** the chat
  is copied and archived, deleted or kept as the task's cleanup says, its tab is closed, and the task
  is queued again as a fresh attempt (S3.5a) that continues its pull request in a new chat; the copy
  of every earlier chat is kept ahead of the next one. After `maxFullChats` (3) full chats the task
  fails, without asking that full chat why (S3.3e). Nudging a full chat is pointless: it answers no
  message.
- **S5.12** On a complete answer the report decides: `pr-opened`/`pr-updated` → `reviewing`;
  `needs-input` → `needs-input` with the question; `failed` → `failed` with the reason (and the pull request it names, if any, kept on the task);
  `working` or no report → a nudge, and after `maxNudges` nudges `needs-input` ("the chat stopped
  without a result").
- **S5.12a** **Given** the nudges are used up **and** a `working` report of this task named a pull
  request (that one or an earlier answer), **then** that pull request is reviewed as it stands (it stays a draft, for maintainers to
  finish) and the report's summary is kept as a note ("stopped short: …"), instead of asking the
  owner. Seen on PNGCrushCS 2026-12-13: a codec blocked by an unpublished specification, reported
  `working` again after every nudge.
- **S5.12b** **Given** a `working` report that names a pull request **and** says only that its
  checks are still running (CI, checks, smoke, build or tests pending, running, queued, in progress or
  waiting), **then** that pull request is reviewed at once, without a nudge: the review (§7) waits for
  the checks and sends failures back. A chat cannot wait for CI itself; nudging it only had it
  re-check and report `working` again (PB-Compiler, 2026-12-14).

## 6. Browser and provider

### 6.1 Bridge

Commands go to the bridge as `POST /cmd` with the header `X-AiShell: 1`, a JSON body
`{ cmd, browser, tab, say, … }` and `bridgeTimeout`. Every command carries a `say` naming the task,
so the owner sees in the step log which task did what. `--browser` names the browser; with exactly one
connected it may be left out; `several browsers are connected` means `no browser chosen` (S5.9a).
The bridge's error texts `No tab with id`/`Invalid tab ID` mean
`tab-missing`; `is not connected`, `timeout: is the port switched on?` and a refused connection mean
`unreachable`.

- **S6.1b Tabs open in the background.** **Given** a new chat or a chat opened again, **when** its tab
  is opened, **then** it is opened with `background: true` (AiShellExtension after 1.1.0): behind the
  owner's current tab, without raising the browser window, so the browser is not pulled to the front
  with every task. An older extension ignores the argument and opens them in front. Text of a tab
  the browser has not laid out comes without its line breaks; the report is read all the same (§4.3).
- **S6.1a In front for a moment.** Gemini and claude.ai ignore input to a tab in the background
  (seen 2026-12-20: claude.ai drops typed text and opens no menu; Gemini opens no submenu). For
  them, and only while they type a message or use a menu, the session's tab is brought to the front
  (`activate`); afterwards the tab that was active before is activated again. Reading, waiting and
  observing stay in the background. ChatGPT never needs the front.

`eval` is not used: chat sites forbid it by their content security policy.

### 6.2 Selectors (ChatGPT)

Checked against chatgpt.com on 2026-12-20 (first 2026-12-13); `pytest -m live` re-checks them.
A hypothesis about a third-party page: they live in one table (`adapters/chatgpt.py`), are tried in order, and a mismatch fails loudly ("composer not
found") rather than guessing.

| Role | Selectors |
| --- | --- |
| composer form ² | `form[data-chatgpt-composer]`, `form[data-thread-find-composer]` |
| composer | `div.ProseMirror[data-composer-markdown]`, `#prompt-textarea` |
| add menu | `button[data-composer-navigation-target="add-context"]` |
| GitHub connector item | `[data-mention-section-id="plugins"] button[data-plugin-impression-id^="connector_76869538009648d5b282a4bb21c3d1"]` |
| GitHub attached | `div.ProseMirror [data-prompt-link-label="$github"]` |
| send | `button[data-testid="send-button"]`, `button[aria-label="Send"]`, `button#composer-submit-button` |
| stop | `button[data-testid="stop-button"]`, `button[aria-label="Stop streaming"]`, `button[aria-label="Stop"]` |
| turn | `[data-virtualized-turn]` |
| answer | `[data-virtualized-turn]:last-child [data-final-response]`; its id is the first of `data-chatgpt-search-message-ids`, else the turn's `data-turn-key` |
| retry ¹ | `button[data-testid="regenerate-thread-error-button"]`, `button[aria-label="Retry"]`, looked for in the last turn |
| scroll to bottom | `button[aria-label="Scroll to bottom"]` |
| logged out | `textarea#mobile-composer-prompt` (the signed-out page's prompt; seen in Firefox 2026-12-13) without the composer, or `button[data-testid="login-button"]` ¹ |

¹ Not yet observed on the live site; an unverified hypothesis until a failed answer or a signed-out
page confirms it. Seen and kept as fixtures in `tests/adapters/test_chatgpt.py`: the usage limit
("out of usage until …", 2026-12-18), the full chat (S5.14, 2026-12-17) and the 2026-12-20 form.

² Seen on chatgpt.com 2026-12-20: the composer's form lost `data-chatgpt-composer` and is now
`form[data-composer-placement="home"|"thread"][data-thread-find-composer="true"]`; either is taken,
and the form must hold the composer (`data-composer-markdown`) to count. `form[data-composer-placement]`
(S5.10) is therefore also the ordinary composer: only its "out of usage until" text counts. Send and
stop are one `button[data-composer-primary-action]` whose `aria-label` reads `Send` or `Stop`;
turns, answers and the transcript (§6.6) are unchanged.

The answer and the retry control are looked up by their own selectors, never by walking the last
turn's `outline`: a long turn of tool activity can exhaust the outline's element limit first.

ChatGPT renders only the turns near the scroll position (seen 2026-12-15): when a tab is not
scrolled to the end, `[data-virtualized-turn]:last-child` is an older turn and the newest answer is
not on the page at all; the page then shows "Scroll to bottom". Every observation clicks that
control first when it is there, and reads the turns after it. Without this, three chats that had
answered `Status: done` were taken for unanswered and nudged until they failed.

### 6.3 Opening a session

1. `open` the provider's new-chat URL (`--chat-url` may name a project's URL instead) in a new tab;
2. wait for the composer (30 s);
3. open the add menu, click the GitHub connector, check that `$github` is in the composer — else fail
   with "GitHub connector not found: is the GitHub app connected in ChatGPT?";
4. when the task names a model or thinking effort, choose them (§6.4);
5. `type` the work prompt after the connector (newlines are kept), check that the composer holds the
   text, click send;
6. the session URL is read on the next observation (`/c/<id>`).

The **answer's text** is the last turn's text after its last `ChatGPT said:`: a turn holds our
message too (with its example report), and an answer that used tools has several
`[data-final-response]` parts, the first of which may be a one-line preamble while the report ends
the last (seen 2026-12-13). Only without that mark is `[data-final-response]` read.

ChatGPT keeps **one draft for every new-chat composer, shared across tabs and projects** (seen
2026-12-13): a new chat can open with text typed in another tab, or with an old prompt. So a new
chat's composer is emptied before the connector is attached, and before the work prompt is sent the
composer is read back: it must hold the prompt and the connector's label (`GitHub`) and nothing else.
Anything else is emptied, the connector attached again and the prompt typed again, once; a second
mismatch fails with "the composer holds other text".

Every later message first empties the composer in a step of its own (`type` with `clear` on
chatgpt.com empties the editor **and drops the value**, seen 2026-12-13), then types without `clear`.
Text that did not arrive fails with "could not enter the text into the composer".

### 6.5 Projects and the chat menu (ChatGPT)

Seen on chatgpt.com 2026-12-13; the project list and creation 2026-12-14.

- The projects are the values of `data-app-action-sidebar-project-label` in the sidebar (read with
  `outline`, the sidebar expanded). *Add new project* is
  `button[data-app-action-sidebar-project-create]`; it opens a `[role="dialog"]` whose form has the
  name input `#chatgpt-project-name` and, in its `footer`, the button reading `Create project` (the
  second `button`, clicked only after its text reads so). The tab then shows the new project.

- Every project in the sidebar has a button `button[aria-label="New chat in <project>"]`, in the page
  only while the sidebar is expanded; a new tab may open with it collapsed, so a missing button is
  looked for again after `button[data-initial-home-action="app-shell-sidebar:expand"]` was clicked. Clicking it opens `/g/g-p-<id>-<slug>/project`, whose
  composer is labelled `New chat in <project>`; its chats live under `/g/g-p-…/c/<id>`.
- A conversation's menu opens from `header button[data-chat-title-menu="true"]` with `Enter` (a plain
  click does not open the Radix menu). Its `[role="menuitem"]` children carry no names: they are read
  by position (`:nth-of-type(k)`, with gaps, since one item is a link) and matched by their first
  line: `Rename`, `Pin`, `Lock`, `Share`, `Archive`, `Delete`, …; an item is chosen with `Enter`.
- `Archive` acts at once and the tab goes to `https://chatgpt.com/`.
- `Delete` opens `div[role="dialog"][data-state="open"]` with a form: a checkbox (also delete files,
  checked), `Cancel`, `Delete chat`. The buttons carry no names: the second
  `form button:not([role])` is clicked only after its text reads `Delete chat`; the tab then goes to
  `https://chatgpt.com/`.

### 6.4 Model and thinking (ChatGPT)

Seen on chatgpt.com 2026-12-13. The picker is `button[data-composer-navigation-target="reasoning"]`;
it opens a `[role="menu"]` with

- a **thinking slider** `[data-reasoning-slider]` (`role=menuitem`), moved one step by `ArrowLeft`
  and `ArrowRight`; the menu's `[role="status"]` names the level, `Instant, 1 of 3.`, `Medium, 2 of 3.`,
  `High, 3 of 3.`; the picker button carries the chosen level as `data-selected-reasoning-effort`;
- a **model list** behind `[data-model-picker-view-toggle]`: the `[role="menuitemradio"]` children
  of `[data-model-picker-list]`, the first line of each item's text its name (`GPT-6.2`, `GPT-6`,
  `GPT-5.6` with a second line `Leaving on December 23`), the chosen one `data-model-selected="true"`.
  The items carry no name attribute and the bridge's click-by-text does not match them.

Choosing moves the slider fully left, then right one step at a time until the status names the wanted
level; it reads the model items by position and clicks the one whose name matches; either failing raises "thinking level <x> not offered" /
"model <x> not offered". The menu is closed with `Escape`. The choice also becomes ChatGPT's
default in that browser, as when it is picked by hand.

Seen on chatgpt.com 2026-12-17: the slider has 5 steps (`High, 3 of 5.`; the status names the level
first); the model names carry a second word (`GPT-6.3 Astra`, `GPT-6.2 Sol`, `GPT-6.1 Terra`,
`GPT-6 Luna`, besides `Default`); and `[data-model-picker-list]` starts with a section label and two
`span`s before the items, so an item is found by its position among the list's children
(`:nth-child(k)` of a `[role="menuitemradio"]` child as `outline` shows them), not by
`:nth-of-type`. A model named `GPT-6.2` matches the item `GPT-6.2` or `GPT-6.2 <word>`, never
`GPT-6.2.1`. The menu can take a moment to open, or miss the first click of a fresh page: the
slider is awaited (5 s) and the picker clicked once more before "model picker did not open" is
raised. A menu just closed stays in the page while it fades, so every picker selector asks for
`[role="menu"][data-state="open"]`. The model is chosen first and the thinking in the menu opened
again: picking a model closes the menu and can change the slider's steps (`Instant`, `Medium`,
`High`, `Extra High`, 4 steps, with GPT-6.3; GPT-6 has no `Instant`). After picking a model it
waits 1 s; a menu that closes on its own while the model or the slider is chosen is opened once more. "thinking level <x>
not offered" lists the levels seen. A new tab whose composer never shows is closed before the error is raised.

Seen on chatgpt.com 2026-12-20: the slider has 4 steps for every model, and which they are depends on
the model — `GPT-6.2 Sol`: `Instant`, `Medium`, `High`, `Extra High`; `GPT-6.3 Astra`,
`GPT-6.1 Terra`, `GPT-6 Luna`: `Light`, `Medium`, `High`, `Extra High`. `Medium`, `High` and
`Extra High` are offered by all of them. The list ends with an `Older models` submenu
(`role=menuitem`), which is not looked into. The thinking levels offered in the basket are `Instant`,
`Light`, `Medium`, `High` and `Extra High`.

### 6.7 Gemini

Seen on gemini.google.com 2026-12-20 (German interface).

| What | Selector |
| --- | --- |
| new chat | `https://gemini.google.com/app`; a conversation's URL is `/app/<hex id>` |
| composer | `[data-test-id="prompt-input"]` (a Lexical editor; `type` works in the front) |
| send / stop | `[data-test-id="send-button"]` / `[data-test-id="stop-button"]` (while it answers) |
| prompt / answer | `[data-test-id="user-query"]` / `[data-test-id="model-response"]`, `data-turn-status=settled` when done |
| answer's content | `[data-model-response-turn-id]`, whose value is the answer's id (the answer's own text leaves out the icon names) |
| retry | `[data-testid="response-regenerate-button"]` |
| upload menu | `button[aria-label^="Eingabemenü"]` opens a `[role="menu"]`; its third item (*Weitere Uploads*) a `[role="menu"][data-nested]` whose third item is *Code importieren* |
| import dialog | `[role="dialog"] form input[type="url"]` for the repository URL, `[role="dialog"] form > button` *Importieren* |

The **connector** is the import: the task's repository URL (`https://github.com/<repo>`) is imported
into the new chat before the work prompt is sent. Gemini's default model cannot open a GitHub URL by
itself (asked 2026-12-20, it answered it could not read the file). On first use Gemini asks
*Mit GitHub verknüpfen?* (link the owner's GitHub account, needed only for private repositories):
that is the owner's decision, never clicked; while it is open the import fails with "Gemini asks to
link GitHub: answer it once in the browser". Gemini keeps only the newest exchange in the page
(2026-12-20), so its copied conversation (S3.3d) holds that exchange only.

### 6.8 Claude

Seen on claude.ai 2026-12-20 (German interface).

| What | Selector |
| --- | --- |
| new chat | `https://claude.ai/new`; a conversation's URL is `/chat/<uuid>` |
| composer | `[data-testid="chat-input"]` (tiptap ProseMirror; `type` with `clear` works in the front) |
| send | `[data-testid="chat-input-send"]` |
| rows | `[data-testid="transcript-row"][data-index=<k>]`, counted from 0; the newest answer is the one in the highest row (`[data-last-message=true]` comes seconds late, 2026-12-20) |
| answer | `[data-testid="assistant-message"]`, `data-is-streaming=true` while it answers; its text is the whole element's: the prose comes in several `[data-reply-words]` parts around its code blocks |
| prompt | `[data-testid="user-message"]` |
| retry | `[data-testid="action-bar-retry"]` |
| conversation | `[data-testid="transcript-list"]` |

After the first message of a new chat the page can stay without its conversation, though Claude
answers (2026-12-20, until reloaded): after sending, the conversation is waited for 10 s and the tab
reloaded once when it does not come.

The attach menu (`[data-testid="chat-input-attach"]`) does not open on a synthetic click even in
the front (2026-12-20), so no connector is attached: Claude reads public repositories on github.com
through its web access, which its fetch service sometimes refuses for a while ("reached its limit
for GitHub", seen 2026-12-20); the work prompt asks it to retry then. Private repositories are not
supported for Claude.

For both, **archive and delete are not supported yet**: a settled task's chat is kept and a note
says so (S3.3c); its tab is still closed and its conversation copied.

### 6.6 Transcript (ChatGPT)

Seen on chatgpt.com 2026-12-14. Each `[data-virtualized-turn]` holds a `[data-turn-transcript]` whose
children each wrap one entry `[data-transcript-key]`:

- a **prompt**: the key starts `user-message`; its text is that of `[data-user-message-bubble]`;
- an **answer**: it holds `[data-chatgpt-assistant-response]`; its parts are the children of each
  `[data-dil-response]`, of a kind given by `data-d-component` (`text`, `title`, `table`, …), by tag
  (`ul`, `ol`, `blockquote`) or by being a code block: `[data-code-block][data-language=<lang>]`,
  whose code is the text of its `pre`, else its text without the language label and the `Run`
  control. A Mermaid diagram is drawn (`[data-chatgpt-mermaid-preview]`); its *Diagram options* menu's
  `Show source` turns it into a code block of language `mermaid` first;
- **activity**: any other entry (thinking, tool steps such as "Creating specification commit"); its
  text as shown. Collapsed thinking is not opened.

The copy is a list of entries `{role: prompt|answer|activity, blocks: [{kind, text, lang}]}`. When the
structure cannot be read, each turn's whole text is kept as one block, so something is always kept.

## 7. Review

The review reads the pull request through `gh` and yields findings, each **blocking** or a **note**:

| Check | Finding |
| --- | --- |
| the pull request exists and belongs to the task's repository | blocking |
| it is open (merged counts as done) | blocking when closed unmerged |
| its base is the task's base branch | blocking |
| for `direct`, the head is in the repository; for `fork`, in the fork | blocking |
| for an issue task, the body references `#n` | blocking |
| every commit subject starts with `+ - * # !` and a space | blocking (`--commit-style any` turns it off) |
| no AI trace in title, body, branch or commits (`Co-Authored-By` naming an AI, `Generated with`, ChatGPT, OpenAI, Codex, Claude, Copilot, Gemini; see S7.3) | blocking |
| at least one changed file is a test (path or name contains `test` or `spec`) | blocking |
| checks: any failed | blocking, naming the checks |
| checks: any pending | wait (polled each minute, at most 2 h, then a note) |
| commits not signed (after S3.9, when asked for) | note |
| with local tests (S7.4): the tests of the head commit fail | blocking, with the output's tail |

- **S7.1** No blocking finding: the task is `done`. With `--ready` the draft is marked ready for review.
  Notes are kept in the task and printed.
- **S7.2** Blocking findings: a review follow-up (§4.2); after `maxReviews` the task is `needs-input`
  with the findings.

- **S7.3** **Given** `--allow-term TERM` on `run` or `issues`, **when** a task is reviewed,
  **then** ordinary whole-word mentions of that term in the title, body, branch and commit messages
  do not block. The option is repeatable and matches terms literally, case-insensitively; other
  prohibited terms still block. Explicit attribution (`Co-Authored-By` naming an AI or `Generated
  with`/`Generated by`) always blocks, even when it contains only allowed terms. Without the option
  the existing checks are unchanged. Each new task stores its allowed terms (including across
  resume); older task files without the setting allow no terms.
- **S7.4 Local tests.** The chat cannot build or run tests; with `--local-tests` (the basket's
  "run the tests here") WebAiAgent does. **Given** a task with local tests and a reported pull
  request, **when** it is reviewed, **then** the head commit of its branch is cloned into
  `~/tmp/webaiagent/worktrees/<task>-<sha>`, the test command runs there in the background (the
  other tasks go on; at most 30 min), and the folder is removed afterwards. A failure is a blocking
  finding, `local tests failed: <command>` with the last 40 lines (at most 3000 characters) of its
  output, and goes back into the chat like every finding; a later head commit is tested again. The
  command is `--test-command`, else the first inline code span or fenced line of the repository's
  `AGENTS.md`, `CONTRIBUTING.md` or `README.md` that runs a known test runner (`pytest`, `tox`,
  `dotnet test`, `npm test`, `npm run test`, `yarn test`, `pnpm test`, `cargo test`, `go test`,
  `mvn test`, `gradle test`, `./gradlew test`, `make test`, `ctest`, `phpunit`, `rspec`) — a guess,
  so a repository without one gets the note "no test command found" and no finding; a command whose
  tool is missing on this machine (exit code 127) gets the note "could not run the tests here: …"
  and no finding either. Running a pull
  request's tests runs its code on this machine: it is never on by default.

## 8. Command line

| Command | Behaviour |
| --- | --- |
| `webaiagent run <owner/repo#n>… [--text T --repo R] [--parallel N] [--browser B] [--fork] [--ready] [--base B] [--chat-url U] [--file-issue] [--model M] [--thinking T] [--project P] [--cleanup keep|archive|delete] [--allow-term TERM]… [--patch] [--resign]` | create the tasks and supervise until all are settled |
| `webaiagent issues <owner/repo> [--label L] [--limit N] [run options]` | create a task for each open issue (oldest first) that has no open pull request referencing it, then supervise |
| `webaiagent watch <owner/repo>… --label L [--interval S] [run options]` | keep watching the label and supervise what it brings (S3.7) |
| `webaiagent stats [--days N] [--json]` | each model's runs, success rate, minutes, reviews and nudges from the ledger (U12) |
| `webaiagent status [task] [--json]` | the tasks, their states, sessions, pull requests and findings; optionally as JSON (S8.1) |
| `webaiagent [ui] [--port P] [--bridge-port B] [--parallel N] [--no-open] [--demo]` | the local page, opened in the browser, and while it runs the supervisor (§9) |
| `webaiagent answer <task> <text>` | send the owner's answer into a `needs-input` task's session; its recoveries and backoff start anew |
| `webaiagent resume [task…] [--watch]` (`run`, `issues`, `resume`, `answer` also take `--ui-port P` and `--no-ui`, U0) | supervise the unsettled tasks again (also lifts `paused`) |
| `webaiagent cancel <task>` | mark a task `failed` ("cancelled"); its chat and branch stay |
| `webaiagent retry <task>…` | put `failed` tasks back in the queue as a fresh attempt (S3.5a) |
| `webaiagent doctor` | check that the bridge listens, which browsers are connected, and that `gh` is logged in |

**S8.1 — Task status.** Given tasks in the state directory, when `webaiagent status --json`
runs, stdout contains a single JSON array of task objects in the same order as the human-readable
list (an empty array if there are no tasks). With a task id, stdout contains just that task as a
JSON object, not an array. Each object always contains exactly `id`, `repo`, `issue`, `title`,
`state`, `reason`, `pr`, `chat`, `question`, `findings`, and `notes`. `title` is the issue title,
`state` is the task state's string value, and `chat` is the session URL. Missing scalar values
are JSON null (including empty titles and reasons); findings and notes are arrays, empty when
absent. Successful status commands exit 0. An unknown task id in either output mode exits 2,
writes a diagnostic to stderr, and leaves stdout empty. Without `--json`, the existing
human-readable format is unchanged.

**S8.2 — Run for another program.** `webaiagent run … --json` lets a program such as
GitHubIssueWorker hand an issue to a chat: one task, one session, one result.

- **Given** issues that can be worked, **when** `run --json` ends, **then** stdout holds nothing but
  one JSON array: the tasks of this call in the order given, each with the fields of S8.1. Progress
  goes to stderr. No page is served or opened, and nothing is asked on the terminal.
- It ends as soon as none of **its own** tasks can go on by itself: `done`, `failed`, `needs-input`
  (the question is in the result; `webaiagent answer <task> <text> --no-ui` goes on with it), or
  `paused` until the owner acts (signed out, no browser chosen). While it supervises it works the
  other tasks of the state directory too (S5.3a), but does not wait for them.
- **Given** another supervisor holds the lock, **then** it leaves the tasks to that one and waits for
  their results; when that supervisor ends first, it takes over. So several calls at once share one
  browser and its limits.
- Exit code 0 when all its tasks are `done`, 1 when not. When no task could be made (a wrong
  argument, an unknown issue, several browsers and none named), it is 2, the reason is on stderr and
  stdout is empty. A task the owner removes meanwhile is reported `failed`, "removed".
- **Who pushes.** WebAiAgent's side always pushes and opens the draft pull request; the calling
  program takes `pr` from the result and never pushes the chat's work itself. The chat's connector
  cannot sign, so a caller whose commit gate wants signed commits passes `--patch` (S3.8): every
  commit is then made and signed on this machine, and nothing unsigned is pushed.

Exit code: 0 when every supervised task is `done`, 1 when any is `failed` or `needs-input`, 2 on a
usage error.

## 9. Local UI

`webaiagent ui` — and `webaiagent` on its own — serves a page on `127.0.0.1` (`--port`, default
8766), opens it in the default browser (`--no-open` does not) and runs the supervisor inside the same
process (`resume --watch` semantics), so work started from the page is picked up at once.

- **U0 The page comes along.** `run`, `issues`, `resume` and `answer` serve the same page while they
  supervise (`--ui-port`, default 8766) and open it; `--no-ui` leaves it out. When that port is taken
  (most likely by a running `ui`), they open the page there and carry on.
 While another `webaiagent` holds the supervisor lock,
the page shows that and takes the lock over once it is free. The page arrives with the current state
inlined (and the issues of `?repo=`), so it renders without waiting.

- **U1 Repositories.** The owner adds repositories (`owner/name`) and removes them; the list is kept in
  `<state dir>/repos.json`. Typing suggests the owner's own repositories, and once an `owner/` is
  typed, that owner's (`gh repo list`). Each listed repository shows its number of open issues.
- **U2 Issues.** Choosing a repository lists all its open issues (oldest first; no cap: PNGCrushCS had
  875 on 2026-12-16), number, title, labels,
  age, and a mark when an open pull request already references the issue, an unsettled task works
  on it, or earlier tasks settled on it (their state emojis, newest first, each with its PR or
  reason on hover; clicking one shows that task in the list below). An issue only settled tasks
  touched can be picked again. An issue a task finished as `done` is hidden: its pull request is
  waiting for review; below the list, "<n> done hidden" says how many. Labels are chips in their GitHub colour. Hovering a title shows the issue's whole text. A
  filter narrows the list by text; below the list, "<shown> of <all> issues". Issues in milestones are
  grouped under them (by due date, then title; issues without one last): a group can be collapsed and
  expanded (remembered), and its checkbox picks or drops all its shown, free issues at once.
- **U3 Basket.** Issues are checked and added to the **basket**. Picking works as in a file
  manager: a click on an issue's row picks only that issue; Ctrl- or ⌘-click picks or drops one and
  keeps the rest; Shift-click picks every free issue shown between the last clicked one and this one
  in place of the rest, Ctrl+Shift-click adds them to the rest. An issue's box picks or drops it
  alone (Shift on the box adds the range). Double-clicking a free issue adds it to the basket at
  once. A text issue — a text, no title of
  its own: its first line stands for it, the whole text shows on hover — can be added for any listed
  repository. The basket lists its items and drops one on ×; it is kept in the
  page while it is open.
- **U4a Work is instant.** A repository's push right, default branch and fork are asked of GitHub
  once and kept for 10 minutes, not once per basket item: forty issues of one repository become
  forty queued tasks in about the time of one.
- **U4 Work.** The basket's options — chat (provider), browser, model, thinking, project, cleanup,
  parking, fork, ready — apply to all its items. Choosing Gemini or Claude empties and locks model,
  thinking and project and ticks the patch option for good (S3.3g). With several browsers connected a browser must be chosen: *Work* is
  refused without one, and the page remembers the last choice. The project field is a dropdown that
  can be typed into: it lists the chosen browser's ChatGPT projects (read from the sidebar, §6.5)
  and the ones used before, filters while typing, and a new name is created when the first task
  opens.
  *Work* creates one task per item exactly as `run` does (§3) and empties the basket; the supervisor
  works them, `parallel` at a time.
- **U5 Task grid.** Every task is a row, refreshed every 3 s, newest first, sortable by any column:

  | Column | Content |
  | --- | --- |
  | state | an emoji and the state's name on the state's background colour (below); hovering a failed task shows why it failed and the chat's explanation |
  | repository | `owner/name` |
  | issue | `#n` linked to the issue, or `text` |
  | title | shortened to 60 characters; the full title as tooltip |
  | status | the last reason, shortened to 80 characters; the full reason, the chat's explanation (S3.3e), question or findings as tooltip |
  | runtime | from the start of work (`opening`) to now, or to `done`/`failed`; `h:mm:ss` |
  | change | the pull request linked as `#n`, `draft` or `ready`, and the last review's checks as ✅ ⏳ ❌ counts |
  | chat | 📜 opens the copied conversation (S3.3d) when there is one: prompts, answers and activity each in their own colour, code highlighted, Mermaid drawn, activity dimmed; else 💬 links to the session |
  | actions | *Answer* (needs-input), *Resume* (paused), *Cancel* (not settled), *Retry* (failed, S3.5a) |

  | State | Emoji | Colour |
  | --- | --- | --- |
  | queued | ⏳ | grey |
  | opening, prompting | 🚪 ✍️ | light blue |
  | working | 🤖 | blue |
  | reviewing | 🔍 | violet |
  | needs-input | ❓ | amber |
  | paused | ⏸️ | orange |
  | done | ✅ | green |
  | failed | ❌ | red |

- **U5c Picking tasks.** Tasks are picked in the grid as issues are (U3): a click on a row picks only
  it, Ctrl/⌘-click picks or drops one, Shift-click picks the shown rows from the last clicked one,
  Ctrl+Shift-click adds them; a click on a link or button in a row is not a pick. Above the grid,
  "<n> picked" offers *Retry*, *Remove*, *Resume* and *Cancel* for every picked task that allows it
  (with its count; *Remove* and *Cancel* ask first), and *Clear*. A right-click on a row opens a
  context menu for the picked tasks (a row not yet picked becomes the only pick): 🔁 Retry,
  ▶️ Resume, 🗑️ Remove, ⏹️ Cancel, each with how many picked tasks allow it (greyed at 0), and for a
  single task 🔗 open its pull request, 💬 open its chat, 📜 read the copied conversation, 📋 copy its
  id. `Escape` or a click elsewhere closes it.
- **U5a Parallel workers.** The header shows how many tasks run at once (`--parallel`, default 3) in
  a number field (1–50). **Given** the owner raises it, **then** queued tasks start on the
  supervisor's next tick; **given** they lower it, **then** no task is stopped: running tasks finish
  and queued ones wait until fewer than the new number run. The number holds until the process ends.
- **U5b Schedule.** The header has a **schedule**: a week of half-hour blocks (local time), each one
  green (queued tasks may start) or red (they wait). The dialog shows it as a grid, one row per day
  Monday to Sunday and one column per half hour, with the hours above it and the current block
  outlined. A click on a block turns it the other colour; pressing and dragging paints every block it
  passes with the colour the first block took; a click on a day paints its whole row and a click on an
  hour paints that hour's two blocks on every day, each turning to green unless all of them were
  green already. *All green* and *All red* fill the grid. **Given** the time falls in a red block,
  **then** no queued task starts ("waiting for the schedule" in the header); tasks already running go
  on until they settle, and a pause that ends in a red block still resumes its task. All green is
  always. The header names the green times, days with the same blocks joined ("Mon-Fri 00:00-06:00,
  22:00-24:00 · Sun 22:00-24:00"). It is kept in `<state dir>/settings.json` as `week`, seven strings
  of 48 `1` (green) or `0` (red), and read by the supervisor on every tick, so a change applies at once
  and survives a restart. An older schedule kept as a daily window with weekdays (`start`, `end`,
  `days`; a window across midnight belonging to the day it starts) is read as the blocks it covered,
  times rounded down to the half hour.
- **U9 Dashboard.** Above everything, the page shows at a glance how the work goes:
  - a **pipeline** of the stages a task passes, `queued` → `starting` (`opening`, `prompting`) →
    `working` → `reviewing` → `done`, each with its count, and beside it what has left the stream:
    `needs you` (`needs-input`), `paused` and `failed`;
  - **tiles**: in flight (every task neither settled nor waiting: `opening` to `reviewing`), done
    in the last 24 hours, pull requests opened, the success rate (`done` of `done` + `failed`, none while neither
    exists) and the median runtime of the `done` tasks;
  - a **chart** of the last 24 hours, one bar an hour, of the tasks that settled in it (`done` and
    `failed` stacked).
  The numbers come from the domain (`dashboard`), never from the page counting rows.
  **Given** no task yet, **then** the dashboard shows the three steps instead: pick issues, put
  them in the basket, press *Work*.
- **U10 Calm grid.** A task's state is a coloured pill and a coloured edge of its row, not a
  coloured row. A row shows only its next action (*Answer*, *Resume*, *Retry*), others are behind
  its `⋯` button, which opens the context menu (U5c). The basket's less used options (project,
  when done, delivery, tabs) are folded under *More options*, opened by itself when one of them is
  set.
- **U6 Safety.** The page and its API answer only on the loopback interface and only to a `Host` of
  `127.0.0.1:<port>` or `localhost:<port>` (no DNS rebinding); every request that changes something
  must carry `X-WebAiAgent: 1`, which a cross-site form cannot send.
- **U7 Demo.** `webaiagent ui --demo` serves the page on fixed, invented data (repositories, issues,
  a task in every state) without a supervisor, the bridge or GitHub. In the demo only, `?scene=basket`
  fills the basket, `?scene=answer` opens a task's question, `?scene=conversation` a copied
  conversation, `?scene=schedule` the schedule's clock, `?scene=menu` the context menu of two
  picked tasks and `?scene=models` the Models section.
- **U7a Screenshots.** The README's screenshots are taken from the demo:
  `webaiagent ui --demo --screenshots <dir>` writes `main` (the hero: one screen of the dark
  theme, dashboard first), `light` (the whole page), `basket`, `answer`, `conversation`,
  `schedule`, `menu` and `models` (`.png`) with headless Chromium through Playwright, a dev
  dependency only. The page's clock and the demo's are frozen at one moment, so an unchanged page gives
  the same image. The *Generate* workflow takes them on every push to a working branch and commits
  the changed images back onto it through the contents API, so GitHub signs those commits; the
  README shows exactly the captured images.
- **U8 Changes go through the supervisor.** What the page changes on a task (an answer, a cancel, a
  resume, with a browser for a task paused by S5.9a) is handed to the supervisor's own thread, so it never races the supervisor's writes.
  A handed-over change takes effect at once: it wakes a supervisor waiting between ticks, and one in
  the middle of a tick applies it before the next task; every task is read again right before it is
  stepped, so a task removed or changed meanwhile is never written back as it was.

- **U11 Model ledger.** Every task that settles (`done` or `failed`) appends one line to
  `history.jsonl` in the state directory: when, provider, model and thinking as asked for
  (`default` when the provider's own was used), repository, issue, outcome (`done`, `failed`, or
  `skipped` for S3.5b), minutes from the first `opening` to settling, nudges, review rounds, the
  pull request and the reason. The ledger is never rewritten and outlives removed tasks; when it
  does not exist yet it is filled once from the tasks already settled. A model is
  `provider · model · thinking`.
- **U12 Models.** The page's *Models* section and `webaiagent stats [--days N] [--json]` read the
  ledger: per model its runs, done, failed, success rate (`done` of `done`+`failed`; skipped ones
  count for neither), median minutes of the done runs, review rounds and nudges per run, first and
  last use, over the last 30, 90 or 365 days or all time. A chart shows each model's success rate
  week by week over the last 26 weeks, each point over that week and the three before it (a point
  with fewer than 3 runs is left out of its line, so a few runs do not swing it), with a tooltip per
  point. Every model keeps one colour everywhere, from
  its maker's hue (OpenAI, Anthropic, Google, others) and its name's place in it, so a new model
  never repaints an old one (after GitHubIssueWorker's model colours, same owner, LGPL-3.0).

## 10. Sources

- Bridge protocol: AiShellExtension `docs/SPEC.md` §4–§5 (same owner, LGPL-3.0-or-later).
- ChatGPT selectors: AiShellExtension `extension/src/domain/providers.js` for composer, send and
  stop; the rest observed on chatgpt.com 2026-12-13 (§6.2).
- House rules: the owner's working agreement as distilled in GitHubIssueWorker's `AGENTS.md`.

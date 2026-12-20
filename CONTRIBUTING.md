# Contributing

Thanks for helping improve **WebAiAgent**. Coding agents must also read [`AGENTS.md`](AGENTS.md).

## Prerequisites

- Python 3.12+ (CI runs 3.12 and 3.13 on Linux and Windows).
- For real runs only: `gh` logged in, and AiShellExtension with its bridge and a signed-in browser.

## Build and test

```bash
uv venv && uv pip install -e '.[dev]'      # or: python -m venv .venv && pip install -e '.[dev]'
ruff check . && ruff format --check . && mypy
pytest -q
pytest -m live        # opt-in: the selectors against the real chatgpt.com (bridge + signed-in browser)
```

New behaviour is test-first: write the requirement into `docs/SPEC.md`, add the failing test named
after its scenario (and requirement id), then make it pass. Keep test data deterministic: fixed
clocks (`tests/application/fakes.py`), scripted bridge answers, recorded `gh` JSON shapes with no
tokens or private content.

When chatgpt.com changes, take a fresh `outline` of the part that changed through the bridge, update
the selector table and SPEC §6.2 with the date, and cut the outline down into a test fixture.

## Pull requests

- One feature per branch, a pull request to `main`, squash merge only.
- Subjects and body lines start with `+ - * # !`; commits are signed; no AI attribution anywhere.
- CI must be green: lint, types, tests on every OS, and the house README check.

### The merge train

`main` takes changes only through the merge train of
[RepositoryTemplate](https://github.com/Hawkynt/RepositoryTemplate) (`train.yml`): it batches the
pull requests that are not drafts, target `main` and passed Smoke, runs the full `ci.yml` once on the
batch and merges it. Drafts never board — so the drafts WebAiAgent opens wait for a human (or
`--ready`). The owner's `/merge` comment requeues a pull request after a failure; the `train:hold`
label keeps one off the train. The details are in RepositoryTemplate's CONTRIBUTING.md, "The merge
train".

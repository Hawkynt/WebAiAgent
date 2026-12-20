"""U7a: the README shows exactly the screenshots CI takes, and Generate commits each of them."""

from __future__ import annotations

import re
from pathlib import Path

from web_ai_agent.adapters.screenshots import SHOTS

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text(encoding="utf-8")
GENERATE = (ROOT / ".github" / "workflows" / "generate.yml").read_text(encoding="utf-8")
IMAGE = re.compile(r"!\[[^\]]*\]\(screenshots/([^)]+\.png)\)")
TAKEN = {name for name, _scene, _whole, _scheme in SHOTS}


def test_the_readme_shows_exactly_the_taken_screenshots_U7a() -> None:
    assert set(IMAGE.findall(README)) == TAKEN


def test_the_hero_image_is_the_whole_page_U7a() -> None:
    first = IMAGE.search(README)
    assert first is not None and first.group(1) == "main.png"


def test_generate_checks_and_commits_every_screenshot_U7a() -> None:
    checked = re.search(r"for file in ([\w ]+); do", GENERATE)
    assert checked is not None and {f + ".png" for f in checked.group(1).split()} == TAKEN
    committed = set(re.findall(r"file: screenshots/([\w]+\.png)", GENERATE))
    assert committed == TAKEN


def test_every_screenshot_exists_U7a() -> None:
    for name in TAKEN:
        assert (ROOT / "screenshots" / name).stat().st_size > 10_000

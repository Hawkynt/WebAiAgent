"""The README's screenshots, taken from the demo with headless Chromium (SPEC §9 U7a).

Playwright is a dev dependency only: it is imported when screenshots are asked for. The approach
follows GitHubIssueWorker's `capture_screenshots` (same owner, same licence).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

# The moment the demo and the page are frozen at: an unchanged page gives the same image.
CLOCK = 1_797_500_000.0  # 2026-12-18, mid-afternoon UTC

# file, demo scene ("" for none), whole page or one screen, colour scheme
SHOTS: tuple[tuple[str, str, bool, str], ...] = (
    ("main.png", "", False, "dark"),  # the hero: one screen, the dashboard first
    ("light.png", "", True, "light"),
    ("basket.png", "basket", False, "light"),
    ("answer.png", "answer", False, "light"),
    ("conversation.png", "conversation", False, "light"),
    ("schedule.png", "schedule", False, "light"),
    ("menu.png", "menu", False, "light"),
    ("models.png", "models", False, "dark"),
)


def capture(serve: Callable[[], Any], directory: Path) -> list[Path]:
    """Every shot of the page `serve()` puts up (on a free port) as a PNG in `directory`."""
    from playwright.sync_api import sync_playwright

    directory.mkdir(parents=True, exist_ok=True)
    server = serve()
    threading.Thread(target=server.serve_forever, name="screenshots", daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    written = []
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            for name, scene, whole, scheme in SHOTS:
                page = browser.new_page(
                    viewport={"width": 1280, "height": 860},
                    color_scheme=scheme,  # type: ignore[arg-type]
                    locale="en-US",
                    reduced_motion="reduce",
                )
                page.clock.install(time=CLOCK)
                page.clock.pause_at(CLOCK)
                page.goto(url + (f"?scene={scene}" if scene else ""), wait_until="networkidle")
                page.clock.run_for(1500)  # the boot and the scene's own timers, short of a refresh
                page.wait_for_timeout(800 if scene == "conversation" else 200)  # a diagram draws
                target = directory / name
                page.screenshot(path=str(target), full_page=whole, animations="disabled")
                written.append(target)
                page.close()
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
    return written

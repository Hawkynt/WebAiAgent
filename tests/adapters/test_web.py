"""SPEC §9 U6 — the UI's HTTP side: loopback only, Host checked, changes need the header."""

from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from typing import Any

import pytest

from web_ai_agent.adapters.web import make_server


class Service:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def state(self) -> dict[str, Any]:
        return {"repos": ["octo/widgets"], "tasks": []}

    def issues(self, repo: str) -> list[dict[str, Any]]:
        if repo == "bad":
            raise ValueError("not owner/name: bad")
        return [{"number": 1, "title": "x"}]

    def add_repo(self, repo: str) -> None:
        self.calls.append(("add_repo", repo))

    def remove_repo(self, repo: str) -> None:
        self.calls.append(("remove_repo", repo))

    def work(self, items: list[dict[str, Any]], options: dict[str, Any]) -> dict[str, Any]:
        self.calls.append(("work", (items, options)))
        return {"created": ["t1"], "errors": []}

    def answer(self, task_id: str, text: str) -> None:
        self.calls.append(("answer", (task_id, text)))

    def cancel(self, task_id: str) -> None:
        self.calls.append(("cancel", task_id))

    def retry(self, task_id: str) -> None:
        self.calls.append(("retry", task_id))

    def set_parallel(self, n: int) -> None:
        self.calls.append(("parallel", n))

    def remove(self, task_id: str) -> None:
        self.calls.append(("remove", task_id))

    def remove_queued(self) -> int:
        self.calls.append(("remove_queued", None))
        return 2

    def set_schedule(self, schedule: dict[str, Any]) -> None:
        self.calls.append(("schedule", schedule))

    def set_watch(self, repo: str, label: str, options: dict[str, Any]) -> None:
        self.calls.append(("watch", (repo, label, options)))

    def resume(self, task_id: str, browser: str | None = None) -> None:
        self.calls.append(("resume", (task_id, browser) if browser else task_id))

    def repo_counts(self) -> dict[str, int | None]:
        return {"octo/widgets": 8}

    def repo_names(self, owner: str = "") -> list[str]:
        return [f"{owner or 'me'}/x"]

    def projects(self, browser: str | None) -> list[str]:
        return ["GitHub", str(browser)]

    def transcript(self, task_id: str) -> dict[str, Any]:
        if task_id != "t1":
            raise KeyError("no copy")
        return {"id": "t1", "entries": []}


@pytest.fixture
def served() -> Iterator[tuple[Service, int]]:
    service = Service()
    server = make_server(service, 0, "<!DOCTYPE html><title>WebAiAgent</title><!--BOOT-->")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield service, server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


def call(
    port: int,
    method: str,
    path: str,
    body: Any = None,
    host: str | None = None,
    header: bool = True,
) -> tuple[int, Any]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {"Host": host or f"127.0.0.1:{port}", "Content-Type": "application/json"}
    if header:
        headers["X-WebAiAgent"] = "1"
    conn.request(method, path, json.dumps(body) if body is not None else None, headers)
    r = conn.getresponse()
    data = r.read()
    conn.close()
    kind = r.getheader("Content-Type") or ""
    return r.status, json.loads(data) if "json" in kind else data.decode()


def test_the_page_is_served(served: tuple[Service, int]) -> None:
    _, port = served
    status, page = call(port, "GET", "/")
    assert status == 200
    assert "WebAiAgent" in page


def test_the_state_is_served_as_json(served: tuple[Service, int]) -> None:
    _, port = served
    assert call(port, "GET", "/api/state") == (200, {"repos": ["octo/widgets"], "tasks": []})


def test_a_foreign_host_is_refused_against_dns_rebinding(served: tuple[Service, int]) -> None:
    _, port = served
    status, _ = call(port, "GET", "/api/state", host=f"evil.example:{port}")
    assert status == 403
    assert call(port, "GET", "/", host=f"localhost:{port}")[0] == 200


def test_a_change_without_the_header_is_refused(served: tuple[Service, int]) -> None:
    service, port = served
    status, _ = call(port, "POST", "/api/repos", {"repo": "a/b"}, header=False)
    assert status == 403
    assert service.calls == []


def test_repositories_are_added_and_removed(served: tuple[Service, int]) -> None:
    service, port = served
    assert call(port, "POST", "/api/repos", {"repo": "a/b"})[0] == 200
    assert call(port, "POST", "/api/repos/remove", {"repo": "a/b"})[0] == 200
    assert service.calls == [("add_repo", "a/b"), ("remove_repo", "a/b")]


def test_issues_are_listed_and_a_bad_request_says_why(served: tuple[Service, int]) -> None:
    _, port = served
    assert call(port, "GET", "/api/issues?repo=octo%2Fwidgets") == (
        200,
        [{"number": 1, "title": "x"}],
    )
    assert call(port, "GET", "/api/issues?repo=bad") == (400, {"error": "not owner/name: bad"})


def test_work_hands_the_basket_over(served: tuple[Service, int]) -> None:
    service, port = served
    body = {"items": [{"repo": "a/b", "number": 1}], "options": {"model": "GPT-6"}}
    assert call(port, "POST", "/api/work", body) == (200, {"created": ["t1"], "errors": []})
    assert service.calls == [("work", (body["items"], body["options"]))]


def test_task_actions_are_routed_by_id(served: tuple[Service, int]) -> None:
    service, port = served
    call(port, "POST", "/api/tasks/t1/answer", {"text": "B"})
    call(port, "POST", "/api/tasks/t1/cancel", {})
    call(port, "POST", "/api/tasks/t1/resume", {})
    assert service.calls == [("answer", ("t1", "B")), ("cancel", "t1"), ("resume", "t1")]


def test_an_unknown_path_is_not_found(served: tuple[Service, int]) -> None:
    _, port = served
    assert call(port, "GET", "/nope")[0] == 404
    assert call(port, "POST", "/api/tasks/t1/explode", {})[0] == 404


def test_the_page_carries_the_state_so_it_renders_at_once(served: tuple[Service, int]) -> None:
    _, port = served
    _, page = call(port, "GET", "/?repo=octo%2Fwidgets")
    assert '<script id="boot" type="application/json">' in page
    assert '"repos": ["octo/widgets"]' in page
    assert '"octo/widgets": [{"number": 1' in page


def test_inlined_data_cannot_close_the_script_element() -> None:
    from web_ai_agent.adapters.web import inline_json

    assert "</script>" not in inline_json({"title": "</script><script>alert(1)</script>"})


def test_counts_names_projects_and_copies_are_served_U1_U4_S3_3d(
    served: tuple[Service, int],
) -> None:
    _, port = served
    assert call(port, "GET", "/api/repo-counts") == (200, {"octo/widgets": 8})
    assert call(port, "GET", "/api/repo-names?owner=octo") == (200, ["octo/x"])
    assert call(port, "GET", "/api/projects?browser=vivaldi") == (200, ["GitHub", "vivaldi"])
    assert call(port, "GET", "/api/tasks/t1/transcript") == (200, {"id": "t1", "entries": []})
    assert call(port, "GET", "/api/tasks/t2/transcript")[0] == 400


def test_resume_carries_the_chosen_browser_S5_9a(served: tuple[Service, int]) -> None:
    service, port = served
    call(port, "POST", "/api/tasks/t1/resume", {"browser": "vivaldi"})
    assert service.calls == [("resume", ("t1", "vivaldi"))]


def test_retry_reaches_the_service_S3_5a(served: tuple[Service, int]) -> None:
    service, port = served
    call(port, "POST", "/api/tasks/t1/retry", {})
    assert service.calls == [("retry", "t1")]


def test_the_parallel_number_reaches_the_service_U5a(served: tuple[Service, int]) -> None:
    service, port = served
    call(port, "POST", "/api/parallel", {"parallel": 6})
    assert service.calls == [("parallel", 6)]


def test_remove_and_remove_queued_reach_the_service_S3_5c(served: tuple[Service, int]) -> None:
    service, port = served
    call(port, "POST", "/api/tasks/t1/remove", {})
    call(port, "POST", "/api/remove-queued", {})
    assert service.calls == [("remove", "t1"), ("remove_queued", None)]


def test_a_watch_reaches_the_service_S3_7(served: tuple[Service, int]) -> None:
    service, port = served
    call(port, "POST", "/api/watch", {"repo": "octo/widgets", "label": "web-ai", "options": {}})
    assert service.calls == [("watch", ("octo/widgets", "web-ai", {}))]


def test_the_schedule_reaches_the_service_U5b(served: tuple[Service, int]) -> None:
    service, port = served
    s = {"start": "22:00", "end": "06:00", "days": [0]}
    call(port, "POST", "/api/schedule", s)
    assert service.calls == [("schedule", s)]

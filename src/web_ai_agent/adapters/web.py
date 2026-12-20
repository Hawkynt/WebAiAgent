"""The local UI's HTTP side (SPEC §9 U6): loopback only, Host checked, changes need a header."""

from __future__ import annotations

import contextlib
import json
import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

HEADER = "X-WebAiAgent"
_TASK_ACTION = re.compile(r"^/api/tasks/(t[0-9a-f]+)/(answer|cancel|resume|retry|remove)$")
_TRANSCRIPT = re.compile(r"^/api/tasks/(t[0-9a-f]+)/transcript$")


class UiPort(Protocol):
    def state(self) -> dict[str, Any]: ...

    def issues(self, repo: str) -> list[dict[str, Any]]: ...

    def add_repo(self, repo: str) -> None: ...

    def remove_repo(self, repo: str) -> None: ...

    def work(self, items: list[dict[str, Any]], options: dict[str, Any]) -> dict[str, Any]: ...

    def answer(self, task_id: str, text: str) -> None: ...

    def cancel(self, task_id: str) -> None: ...

    def resume(self, task_id: str, browser: str | None = None) -> None: ...

    def retry(self, task_id: str) -> None: ...

    def set_parallel(self, n: int) -> None: ...

    def set_schedule(self, data: dict[str, Any]) -> None: ...

    def set_watch(self, repo: str, label: str, options: dict[str, Any]) -> None: ...

    def remove(self, task_id: str) -> None: ...

    def remove_queued(self) -> int: ...

    def repo_counts(self) -> dict[str, int | None]: ...

    def repo_names(self, owner: str = "") -> list[str]: ...

    def projects(self, browser: str | None) -> list[str]: ...

    def transcript(self, task_id: str) -> dict[str, Any]: ...


def page() -> str:
    return resources.files("web_ai_agent.adapters").joinpath("ui.html").read_text("utf-8")


def inline_json(data: Any) -> str:
    """JSON safe inside a <script> element: no `<` can start `</script>` or `<!--`."""
    return (
        json.dumps(data, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


class _NotFound(Exception):
    pass


def make_server(service: UiPort, port: int, html: str | None = None) -> ThreadingHTTPServer:
    """Bound to 127.0.0.1; `port` 0 picks a free one (see `server_address`)."""
    template = html if html is not None else page()

    def boot(repo: str) -> bytes:
        """The page with its first state inlined, so it renders without waiting (and so a
        headless browser's screenshot shows it whole)."""
        data: dict[str, Any] = {"state": service.state(), "issues": {}}
        if repo:
            # On failure the page fetches them again and says why.
            with contextlib.suppress(Exception):
                data["issues"][repo] = service.issues(repo)
        script = f'<script id="boot" type="application/json">{inline_json(data)}</script>'
        return template.replace("<!--BOOT-->", script).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        server_version = "WebAiAgent"

        def log_message(self, format: str, *args: Any) -> None:
            pass

        def _host_ok(self) -> bool:
            bound = server.server_address[1]
            return self.headers.get("Host", "") in {f"127.0.0.1:{bound}", f"localhost:{bound}"}

        def _send(self, status: int, data: Any, kind: str = "application/json") -> None:
            raw = data if isinstance(data, bytes) else json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            if kind == "text/html":
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                    # Mermaid is fetched only to draw a copied conversation's diagram (S3.3d).
                    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
                    "img-src 'self' data:; "
                    "frame-ancestors 'none'",
                )
            self.end_headers()
            self.wfile.write(raw)

        def _run(self, act: Any) -> None:
            if not self._host_ok():
                self._send(403, {"error": "unknown host"})
                return
            try:
                self._send(200, act())
            except _NotFound:
                self._send(404, {"error": "not found"})
            except (ValueError, KeyError, FileNotFoundError) as e:
                self._send(400, {"error": str(e).strip("'\"")})
            except Exception as e:
                self._send(500, {"error": f"{type(e).__name__}: {e}"})

        def do_GET(self) -> None:
            url = urlsplit(self.path)
            if url.path in ("/", "/index.html"):
                if not self._host_ok():
                    self._send(403, {"error": "unknown host"})
                    return
                query = parse_qs(url.query)
                self._send(200, boot(query.get("repo", [""])[0]), "text/html")
                return
            query = parse_qs(url.query)

            def act() -> Any:
                if url.path == "/api/state":
                    return service.state()
                if url.path == "/api/issues":
                    return service.issues(query.get("repo", [""])[0])
                if url.path == "/api/repo-counts":
                    return service.repo_counts()
                if url.path == "/api/repo-names":
                    return service.repo_names(query.get("owner", [""])[0])
                if url.path == "/api/projects":
                    return service.projects(query.get("browser", [""])[0] or None)
                m = _TRANSCRIPT.match(url.path)
                if m:
                    return service.transcript(m.group(1))
                raise _NotFound

            self._run(act)

        def do_POST(self) -> None:
            if self.headers.get(HEADER) != "1":
                # A cross-site form cannot send a custom header.
                self._send(403, {"error": f"missing {HEADER} header"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(min(length, 1_000_000)) if length else b"{}"
            path = urlsplit(self.path).path

            def act() -> Any:
                body = json.loads(raw or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("a JSON object is expected")
                if path == "/api/repos":
                    service.add_repo(str(body.get("repo", "")))
                    return {"ok": True}
                if path == "/api/repos/remove":
                    service.remove_repo(str(body.get("repo", "")))
                    return {"ok": True}
                if path == "/api/parallel":
                    service.set_parallel(int(body.get("parallel", 0)))
                    return {"ok": True}
                if path == "/api/schedule":  # U5b
                    service.set_schedule(body)
                    return {"ok": True}
                if path == "/api/watch":  # S3.7
                    service.set_watch(
                        str(body.get("repo", "")),
                        str(body.get("label") or ""),
                        dict(body.get("options") or {}),
                    )
                    return {"ok": True}
                if path == "/api/remove-queued":  # S3.5c
                    return {"removed": service.remove_queued()}
                if path == "/api/work":
                    return service.work(
                        list(body.get("items") or []), dict(body.get("options") or {})
                    )
                m = _TASK_ACTION.match(path)
                if not m:
                    raise _NotFound
                task_id, action = m.groups()
                if action == "answer":
                    service.answer(task_id, str(body.get("text", "")))
                elif action == "cancel":
                    service.cancel(task_id)
                elif action == "retry":
                    service.retry(task_id)
                elif action == "remove":
                    service.remove(task_id)
                else:
                    service.resume(task_id, str(body.get("browser") or "") or None)
                return {"ok": True}

            self._run(act)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    return server

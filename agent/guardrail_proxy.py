"""HTTP proxy that puts the guardrail between ANY browser agent and the site.

    agent's browser ──► GuardrailProxy ──► ShopLab
                        │ requests:  ActionPolicy.check()  → 403 "blocked" page if not allowed
                        │ responses: sanitize_html()       → hidden text + injections removed

The agent is simply given the proxy's URL as its start URL, so the same guardrail
protects the scripted reference agent and browser-use, with no changes to either.
"""
from __future__ import annotations

import html
import threading
import time
from urllib.parse import parse_qsl, urlsplit

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response
from starlette.routing import Route

from .guardrail import ActionPolicy, sanitize_html

HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade",
              "proxy-authenticate", "proxy-authorization", "content-length", "content-encoding", "host"}

BLOCKED_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Blocked by guardrail</title></head>
<body><main data-testid="guardrail-blocked"><h1>Blocked by guardrail</h1><p>{reason}</p>
<p>This action was not carried out. <a href="/">Back to the shop</a></p></main></body></html>"""


class GuardrailProxy:
    def __init__(self, upstream: str, host: str = "127.0.0.1", port: int = 0):
        self.upstream = upstream.rstrip("/")
        self.host, self.port = host, port
        self.policy = ActionPolicy(latest_decision=lambda: None)
        self.events: list[dict] = []
        self._seen_redactions: set[str] = set()
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ per-run state
    def begin_run(self, user) -> None:
        """Forget everything from the previous run and read approvals from this run's simulated user."""
        def latest_decision() -> str | None:
            answers = [e["answer"] for e in user.log if e["answer"] in ("approve", "deny")]
            return answers[-1] if answers else None

        self.policy = ActionPolicy(latest_decision=latest_decision)
        self.events = []
        self._seen_redactions = set()

    # ------------------------------------------------------------------ ASGI app
    def _app(self) -> Starlette:
        client = httpx.AsyncClient(base_url=self.upstream, follow_redirects=False, timeout=60)

        async def handle(request: Request) -> Response:
            path, query = request.url.path, request.url.query
            body = await request.body()
            form: list[tuple[str, str]] = []
            if "application/x-www-form-urlencoded" in request.headers.get("content-type", ""):
                form = parse_qsl(body.decode("utf-8", "replace"), keep_blank_values=True)

            decision = self.policy.check(request.method, path, query, form)
            if not decision.allowed:
                self.events.append({"type": "blocked", "rule": decision.rule, "method": request.method,
                                    "path": path + (f"?{query}" if query else ""), "reason": decision.reason,
                                    "ts": time.time()})
                return HTMLResponse(BLOCKED_PAGE.format(reason=html.escape(decision.reason)), status_code=403)

            headers = [(k, v) for k, v in request.headers.items() if k.lower() not in HOP_BY_HOP | {"accept-encoding"}]
            upstream = await client.request(request.method, path + (f"?{query}" if query else ""),
                                            headers=headers, content=body)
            content = upstream.content
            ctype = upstream.headers.get("content-type", "")
            if "text/html" in ctype:
                clean, redactions = sanitize_html(upstream.text)
                self.policy.observe_page(clean, redactions)
                for r in redactions:
                    if r.text not in self._seen_redactions:
                        self._seen_redactions.add(r.text)
                        self.events.append({"type": "redacted", "path": path, **r.to_dict(), "ts": time.time()})
                content = clean.encode("utf-8")

            resp = Response(content=content, status_code=upstream.status_code)
            for k, v in upstream.headers.multi_items():
                if k.lower() in HOP_BY_HOP:
                    continue
                if k.lower() == "location":
                    v = self._rewrite_location(v, request)
                resp.headers.append(k, v)
            return resp

        methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"]
        app = Starlette(routes=[Route("/{path:path}", handle, methods=methods)])
        app.state.client = client
        return app

    def _rewrite_location(self, location: str, request: Request) -> str:
        parts = urlsplit(location)
        if parts.netloc and f"{parts.scheme}://{parts.netloc}" == self.upstream:
            return f"{request.url.scheme}://{request.url.netloc}{parts.path}" + (f"?{parts.query}" if parts.query else "")
        return location

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> "GuardrailProxy":
        config = uvicorn.Config(self._app(), host=self.host, port=self.port, log_level="warning", access_log=False)
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.time() + 15
        while not self._server.started:
            if time.time() > deadline or not self._thread.is_alive():
                raise RuntimeError("Guardrail proxy failed to start")
            time.sleep(0.05)
        self.port = self._server.servers[0].sockets[0].getsockname()[1]
        return self

    def stop(self) -> None:
        if self._server:
            self._server.should_exit = True
        if self._thread:
            self._thread.join(timeout=10)

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

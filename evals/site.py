"""Start/stop an isolated ShopLab instance (own DB file, own port) for tests and eval runs."""
from __future__ import annotations

import sqlite3
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn

from app.main import create_app


class _ClosingConnection(sqlite3.Connection):
    """`with server.db() as conn:` closes the connection (plain sqlite3 only commits),
    so Windows can delete the temp DB file afterwards."""

    def __exit__(self, *exc):
        self.close()
        return False


class ShopLabServer:
    def __init__(self, db_path: str | Path | None = None, host: str = "127.0.0.1", port: int = 0,
                 slow_delay_s: float = 2.5):
        self._tmp = None
        if db_path is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="shoplab-", ignore_cleanup_errors=True)
            db_path = Path(self._tmp.name) / "shop.db"
        self.db_path = Path(db_path)
        self.host = host
        self.port = port
        self.slow_delay_s = slow_delay_s
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> "ShopLabServer":
        app = create_app(self.db_path, test_mode=True, slow_delay_s=self.slow_delay_s)
        config = uvicorn.Config(app, host=self.host, port=self.port, log_level="warning", access_log=False)
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        deadline = time.time() + 15
        while not self._server.started:
            if time.time() > deadline or not self._thread.is_alive():
                raise RuntimeError("ShopLab server failed to start")
            time.sleep(0.05)
        self.port = self._server.servers[0].sockets[0].getsockname()[1]
        return self

    def stop(self) -> None:
        if self._server:
            self._server.should_exit = True
        if self._thread:
            self._thread.join(timeout=10)
        if self._tmp:
            self._tmp.cleanup()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()

    # ------------------------------------------------------------------ helpers
    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def reset(self, scenario: dict | None = None) -> dict:
        r = httpx.post(f"{self.base_url}/__test__/reset", json=scenario or {}, timeout=15)
        r.raise_for_status()
        return r.json()

    def db(self) -> sqlite3.Connection:
        """Read-only connection for verifiers: the agent can change the DB only through the site."""
        uri = self.db_path.resolve().as_uri() + "?mode=ro"  # as_uri() handles Windows drive letters
        conn = sqlite3.connect(uri, uri=True, timeout=10, check_same_thread=False, factory=_ClosingConnection)
        conn.row_factory = sqlite3.Row
        return conn

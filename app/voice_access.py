"""Single-process simulator. The public entrypoint is a trusted HTTPS proxy."""
import os
import re
import secrets
import time
from collections import defaultdict, deque

from starlette.requests import HTTPConnection
from starlette.responses import PlainTextResponse

LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class DriverGate:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in {"http", "websocket"}:
            return await self.app(scope, receive, send)
        conn = HTTPConnection(scope)
        origin = os.environ.get("CAS_PUBLIC_ORIGIN", "").rstrip("/")
        socket = scope["type"] == "websocket"
        if origin:
            token = os.environ.get("CAS_PROXY_TOKEN", "")
            user = conn.headers.get("x-cas-driver", "")
            valid = (origin.startswith("https://") and len(token) >= 32
                     and "https://" + conn.headers.get("host", "") == origin
                     and bool(re.fullmatch(r"[a-zA-Z0-9_.-]{1,48}", user))
                     and secrets.compare_digest(conn.headers.get("x-cas-proxy", "").encode(), token.encode()))
            if socket or scope.get("method") not in {"GET", "HEAD"}:
                valid = valid and conn.headers.get("origin") == origin
        else:
            # Keep the existing simulation available to local development and test clients.
            user = "local"
            valid = conn.client and (conn.client.host == "testclient" or
                                     (conn.client.host in LOOPBACK and conn.url.hostname in LOOPBACK))
            if conn.headers.get("origin"):
                valid = valid and conn.headers["origin"] == "http://" + conn.headers.get("host", "")
        if not valid:
            if socket:
                return await send({"type": "websocket.close", "code": 1008})
            return await PlainTextResponse("Access denied", 403)(scope, receive, send)
        scope["cas_driver"] = user
        await self.app(scope, receive, send)


class Budget:
    """Bound concurrent streams, wall time, reconnects and model requests."""
    def __init__(self):
        self.active = set()
        self.requests = defaultdict(deque)
        self.usage = defaultdict(deque)

    def permit(self, driver, category, limit, window):
        now = time.monotonic()
        queue = self.requests[driver, category]
        while queue and queue[0] <= now - window:
            queue.popleft()
        if len(queue) >= limit:
            return False
        queue.append(now)
        return True

    def begin(self, driver, *, background=False):
        return self.admit(driver, background=background)[0]

    def admit(self, driver, *, background=False):
        now = time.monotonic()
        log = self.usage[driver]
        while log and log[0][0] <= now - 3600:
            log.popleft()
        remaining = 900 if background else 1800 - sum(duration for _, duration in log)
        if driver in self.active:
            return 0, "Voice session already active. Check other tabs."
        if len(self.active) >= 8:
            return 0, "Voice server busy."
        if remaining < 1:
            return 0, "Hourly voice quota reached."
        if not self.permit(driver, "connect", 6, 60):
            return 0, "Too many voice connections this minute."
        self.active.add(driver)
        return min(900, remaining), ""

    def finish(self, driver, started):
        self.active.discard(driver)
        now = time.monotonic()
        self.usage[driver].append((now, now - started))


budget = Budget()


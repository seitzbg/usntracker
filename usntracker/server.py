"""HTTP server, the refresh controller and the daily scheduler."""

import json
import logging
import os
import signal
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import stats
from .source import fetch_page
from .store import Store
from .sync import sync

log = logging.getLogger("usntracker")
STATIC_DIR = Path(__file__).parent / "static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/static/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/static/style.css": ("style.css", "text/css; charset=utf-8"),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def utcnow():
    return datetime.now(timezone.utc)


def iso(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class Tracker:
    """Owns the store and makes sure only one sync runs at a time."""

    def __init__(
        self, store, fetch=fetch_page, *, cooldown=600, clock=utcnow, pause=lambda: time.sleep(0.2), pass_gap=5.0
    ):
        self.store = store
        self.pass_gap = pass_gap
        self.fetch = fetch
        self.cooldown = cooldown
        self.clock = clock
        self.pause = pause
        self._run_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._running = None  # {"mode", "pages", "added"} while a sync runs
        self._last_started = None

    def window_start(self):
        return stats.window(self.clock())[0] + "-01"

    def needs_initial_sync(self):
        return self.store.get_meta("last_full_at") is None

    def run(self, mode, passes=2):
        """Run a sync now, waiting for any sync already in progress to finish.

        Upstream serves pages from a cache and may hand out a stale copy while
        it refreshes in the background. Pages of different ages disagree about
        offsets, so one walk can skip notices. The first pass triggers those
        refreshes and the second reads the result.
        """
        with self._run_lock:
            with self._state_lock:
                self._running = {"mode": mode, "pages": 0, "added": 0}
                self._last_started = self.clock()
            try:
                pages = added = 0
                for index in range(passes):
                    if index and self.pass_gap:
                        time.sleep(self.pass_gap)

                    def progress(result, pages=pages, added=added):
                        with self._state_lock:
                            self._running.update(pages=pages + result.pages, added=added + result.added)

                    result = sync(
                        self.store,
                        self.fetch,
                        mode=mode,
                        window_start=self.window_start(),
                        progress=progress,
                        pause=self.pause,
                    )
                    pages += result.pages
                    added += result.added
                finished = iso(self.clock())
                self.store.set_meta("last_sync_at", finished)
                self.store.set_meta("last_sync_mode", mode)
                self.store.set_meta("last_sync_added", added)
                self.store.set_meta("last_error", "")
                if mode == "full":
                    self.store.set_meta("last_full_at", finished)
                log.info("%s sync finished: %d pages, %d new notices", mode, pages, added)
                return True
            except Exception as exc:
                log.exception("%s sync failed", mode)
                self.store.set_meta("last_error", f"{iso(self.clock())} {exc}"[:300])
                return False
            finally:
                with self._state_lock:
                    self._running = None

    def request_refresh(self):
        """Start a quick sync in the background unless one is running or one ran recently.

        Returns (outcome, seconds until a refresh is allowed again).
        """
        with self._state_lock:
            if self._running is not None:
                return "running", 0
            wait = self._cooldown_left()
            if wait > 0:
                return "cooldown", wait
            # Claim the slot before the thread starts so two requests cannot both pass.
            self._running = {"mode": "quick", "pages": 0, "added": 0}
            self._last_started = self.clock()
        threading.Thread(target=self.run, args=("quick",), daemon=True).start()
        return "started", self.cooldown

    def _cooldown_left(self):
        if self._last_started is None:
            return 0
        elapsed = (self.clock() - self._last_started).total_seconds()
        return max(0, int(self.cooldown - elapsed))

    def status(self):
        with self._state_lock:
            running = dict(self._running) if self._running else None
            wait = self._cooldown_left()
        return {
            "running": running,
            "refresh_available_in": wait,
            "initial_sync_pending": self.needs_initial_sync(),
            "last_sync_at": self.store.get_meta("last_sync_at"),
            "last_sync_mode": self.store.get_meta("last_sync_mode"),
            "last_full_at": self.store.get_meta("last_full_at"),
            "last_error": self.store.get_meta("last_error") or None,
            "notices_stored": self.store.count(),
        }


def seconds_until(daily_at, now):
    """Seconds from now until the next HH:MM (UTC)."""
    hour, minute = (int(part) for part in daily_at.split(":"))
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds()


def run_scheduler(tracker, daily_at, stop):
    """Catch up at startup, then run a full sync every day at daily_at (UTC)."""
    if tracker.needs_initial_sync():
        tracker.run("full")
    else:
        last_full = datetime.strptime(tracker.store.get_meta("last_full_at"), "%Y-%m-%dT%H:%M:%SZ")
        if tracker.clock() - last_full.replace(tzinfo=timezone.utc) > timedelta(hours=24):
            tracker.run("full")
    while not stop.wait(seconds_until(daily_at, tracker.clock())):
        tracker.run("full")


def make_handler(tracker, daily_at):
    static = {
        route: (content_type, (STATIC_DIR / name).read_bytes())
        for route, (name, content_type) in STATIC_FILES.items()
    }

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def version_string(self):
            return "usntracker"

        def log_message(self, fmt, *args):
            log.info("%s %s", self.address_string(), fmt % args)

        def _send(self, status, body, content_type, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for name, value in {**SECURITY_HEADERS, **(extra or {})}.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status, payload, extra=None):
            headers = {"Cache-Control": "no-store", **(extra or {})}
            self._send(status, json.dumps(payload).encode(), "application/json", headers)

        def _status(self):
            status = tracker.status()
            status["daily_at_utc"] = daily_at
            status["now"] = iso(tracker.clock())
            return status

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in static:
                content_type, body = static[path]
                self._send(200, body, content_type, {"Cache-Control": "no-cache"})
            elif path == "/api/data":
                payload = stats.build(tracker.store, tracker.clock())
                payload["status"] = self._status()
                self._json(200, payload)
            elif path == "/api/status":
                self._json(200, self._status())
            elif path == "/favicon.ico":
                self._send(204, b"", "image/x-icon", {"Cache-Control": "max-age=86400"})
            elif path == "/healthz":
                self._send(200, b"ok\n", "text/plain; charset=utf-8")
            else:
                self._json(404, {"error": "not found"})

        do_HEAD = do_GET

        def do_POST(self):
            # Discard any body so the connection can be reused.
            length = min(int(self.headers.get("Content-Length") or 0), 65536)
            if length:
                self.rfile.read(length)
            if self.path.split("?", 1)[0] != "/api/refresh":
                self._json(404, {"error": "not found"})
                return
            # A custom header cannot be sent by a cross-site form, so other
            # sites cannot make a visitor's browser trigger refreshes.
            if self.headers.get("X-Requested-With") != "usntracker":
                self._json(403, {"error": "missing X-Requested-With header"})
                return
            outcome, wait = tracker.request_refresh()
            if outcome == "started":
                self._json(202, {"outcome": outcome, "status": self._status()})
            elif outcome == "running":
                self._json(409, {"outcome": outcome, "status": self._status()})
            else:
                self._json(429, {"outcome": outcome, "status": self._status()}, {"Retry-After": str(wait)})

    return Handler


def make_server(tracker, host, port, daily_at):
    server = ThreadingHTTPServer((host, port), make_handler(tracker, daily_at))
    server.daemon_threads = True
    return server


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    db_path = os.environ.get("USN_DB", "/data/usntracker.db")
    host, _, port = os.environ.get("USN_LISTEN", "0.0.0.0:8000").rpartition(":")
    daily_at = os.environ.get("USN_DAILY_AT", "06:30")
    cooldown = int(os.environ.get("USN_REFRESH_COOLDOWN", "600"))
    seconds_until(daily_at, utcnow())  # fail fast on a malformed time

    tracker = Tracker(Store(db_path), cooldown=cooldown)
    stop = threading.Event()
    threading.Thread(target=run_scheduler, args=(tracker, daily_at, stop), daemon=True).start()

    server = make_server(tracker, host or "0.0.0.0", int(port), daily_at)

    def shutdown(signum, frame):
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)
    log.info("listening on %s:%s, daily sync at %s UTC, db %s", host or "0.0.0.0", port, daily_at, db_path)
    server.serve_forever()
    server.server_close()

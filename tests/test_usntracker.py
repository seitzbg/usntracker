import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from usntracker import stats
from usntracker.server import Tracker, make_server, seconds_until
from usntracker.source import SourceError, fetch_page, parse_page
from usntracker.store import Store
from usntracker.sync import sync

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


def notice(number, published, kind="USN"):
    return {"id": f"{kind}-{number}-1", "published": published, "title": "t"}


def paged(notices, drop=()):
    """A fetch function over a newest-first list, optionally hiding some ids."""
    ordered = sorted(notices, key=lambda n: n["published"], reverse=True)

    def fetch(offset):
        return [n for n in ordered[offset:offset + 20] if n["id"] not in drop]

    return fetch


def history(count=100):
    """`count` notices, one a day going back from 9 Dec 2026."""
    days = [datetime(2026, 12, 9, tzinfo=timezone.utc).timestamp() - 86400 * i for i in range(count)]
    return [
        notice(9000 - i, datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S"))
        for i, ts in enumerate(days)
    ]


class TempStore(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.store = Store(str(Path(self._dir.name) / "t.db"))


class SourceTest(unittest.TestCase):
    def test_parses_notices_and_skips_malformed_entries(self):
        payload = json.dumps({"notices": [
            {"id": "USN-9638-1", "published": "2026-12-07T20:32:10.734455", "title": "Expat"},
            {"id": "LSN-0120-1", "published": "2026-12-01T10:00:00+02:00"},
            {"id": "not an id", "published": "2026-12-01T10:00:00"},
            {"id": "USN-1-1", "published": "garbage"},
        ]})
        self.assertEqual(parse_page(payload), [
            {"id": "USN-9638-1", "published": "2026-12-07T20:32:10", "title": "Expat"},
            {"id": "LSN-0120-1", "published": "2026-12-01T08:00:00", "title": ""},
        ])

    def test_error_response_raises(self):
        with self.assertRaises(SourceError):
            parse_page(json.dumps({"errors": "limit too large"}))

    def test_gives_up_after_repeated_network_failures(self):
        calls = []

        def opener(request, timeout):
            calls.append(request.full_url)
            raise OSError("down")

        with self.assertRaises(SourceError):
            fetch_page(40, opener=opener, sleep=lambda s: None)
        self.assertEqual(len(calls), 4)
        self.assertIn("offset=40", calls[0])


class SyncTest(TempStore):
    def test_full_sync_stops_once_past_the_window(self):
        result = sync(self.store, paged(history(100)), mode="full", window_start="2026-11-01")
        # 39 notices fall inside the window; the walk ends on the page that crosses it.
        self.assertEqual(result.pages, 2)
        self.assertEqual(self.store.count(), 40)

    def test_quick_sync_stops_after_pages_with_nothing_new(self):
        notices = history(200)
        sync(self.store, paged(notices), mode="full", window_start="2026-01-01")
        newer = [notice(9500 + i, f"2026-12-10T0{i}:00:00") for i in range(3)]
        result = sync(self.store, paged(notices + newer), mode="quick", window_start="2026-01-01")
        self.assertEqual(result.added, 3)
        self.assertEqual(result.pages, 4)

    def test_notices_skipped_by_one_pass_are_kept_from_another(self):
        notices = history(60)
        sync(self.store, paged(notices, drop={"USN-8990-1"}), mode="full", window_start="2026-01-01")
        self.assertEqual(self.store.count(), 59)
        sync(self.store, paged(notices, drop={"USN-8970-1"}), mode="full", window_start="2026-01-01")
        self.assertEqual(self.store.count(), 60)


class StatsTest(TempStore):
    def test_window_is_24_full_months_plus_the_current_one(self):
        months = stats.window(datetime(2026, 1, 15))
        self.assertEqual(len(months), 25)
        self.assertEqual((months[0], months[-2], months[-1]), ("2024-01", "2025-12", "2026-01"))

    def test_summary_counts_full_months_and_keeps_the_current_month_apart(self):
        self.store.add(
            [notice(i, "2026-11-05T00:00:00") for i in range(30)]
            + [notice(100 + i, "2025-11-05T00:00:00") for i in range(10)]
            + [notice(200, "2025-11-06T00:00:00", kind="LSN")]
            + [notice(300 + i, "2026-12-02T00:00:00") for i in range(7)]
            + [notice(400, "2024-11-30T23:59:59")]  # before the window
        )
        result = stats.build(self.store, NOW)
        summary = result["summary"]
        self.assertEqual(summary["total"], 41)
        self.assertEqual((summary["last12"], summary["prior12"]), (30, 11))
        self.assertEqual(summary["change_pct"], 173)
        self.assertEqual((summary["peak_month"], summary["peak_total"]), ("2026-11", 30))
        self.assertEqual((summary["current_month"], summary["current_total"]), ("2026-12", 7))
        nov25 = next(r for r in result["months"] if r["month"] == "2025-11")
        self.assertEqual((nov25["usn"], nov25["lsn"], nov25["total"]), (10, 1, 11))
        self.assertTrue(result["months"][-1]["partial"])


class TrackerTest(TempStore):
    def test_a_sync_reads_twice_so_a_stale_first_read_is_corrected(self):
        notices = history(60)
        reads = []

        def fetch(offset):
            # The first walk sees a stale list that hides one notice.
            first_walk = reads.count(0) < 2 if offset else not reads.count(0)
            reads.append(offset)
            return paged(notices, drop={"USN-8990-1"} if first_walk else ())(offset)

        tracker = Tracker(self.store, fetch, clock=lambda: NOW, pause=lambda: None, pass_gap=0)
        self.assertTrue(tracker.run("full"))
        self.assertEqual(self.store.count(), 60)


class SchedulerTest(unittest.TestCase):
    def test_next_run_is_today_or_tomorrow(self):
        self.assertEqual(seconds_until("12:30", NOW), 1800)
        self.assertEqual(seconds_until("06:30", NOW), 18.5 * 3600)


class ServerTest(TempStore):
    def setUp(self):
        super().setUp()
        self.release = threading.Event()
        self.release.set()
        fetch = paged(history(50))

        def gated_fetch(offset):
            self.release.wait(5)
            return fetch(offset)

        self.tracker = Tracker(self.store, gated_fetch, cooldown=600, clock=lambda: NOW, pause=lambda: None, pass_gap=0)
        self.server = make_server(self.tracker, "127.0.0.1", 0, "06:30")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def request(self, path, method="GET", headers=None):
        req = urllib.request.Request(self.base + path, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.headers, err.read()

    def wait_idle(self):
        for _ in range(200):
            if self.tracker.status()["running"] is None:
                return
            time.sleep(0.02)
        self.fail("sync did not finish")

    def test_page_and_data_are_served(self):
        self.tracker.run("full")
        status, headers, body = self.request("/")
        self.assertEqual(status, 200)
        self.assertIn(b"Ubuntu security notices", body)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        status, _, body = self.request("/api/data")
        payload = json.loads(body)
        self.assertEqual(status, 200)
        self.assertEqual(len(payload["months"]), 25)
        self.assertEqual(payload["summary"]["current_total"], 9)
        self.assertFalse(payload["status"]["initial_sync_pending"])
        self.assertEqual(self.request("/healthz")[0], 200)
        self.assertEqual(self.request("/static/../server.py")[0], 404)

    def test_refresh_runs_once_then_is_rate_limited(self):
        self.release.clear()
        headers = {"X-Requested-With": "usntracker"}
        self.assertEqual(self.request("/api/refresh", "POST", headers)[0], 202)
        self.assertEqual(self.request("/api/refresh", "POST", headers)[0], 409)
        self.release.set()
        self.wait_idle()
        self.assertEqual(self.store.count(), 50)
        status, response_headers, _ = self.request("/api/refresh", "POST", headers)
        self.assertEqual(status, 429)
        self.assertEqual(response_headers["Retry-After"], "600")

    def test_refresh_needs_the_custom_header(self):
        self.assertEqual(self.request("/api/refresh", "POST")[0], 403)
        self.assertEqual(self.store.count(), 0)

    def test_failed_sync_is_reported_and_does_not_mark_the_data_complete(self):
        def broken(offset):
            raise SourceError("upstream down")

        self.tracker.fetch = broken
        self.assertFalse(self.tracker.run("full"))
        status = self.tracker.status()
        self.assertIn("upstream down", status["last_error"])
        self.assertTrue(status["initial_sync_pending"])


if __name__ == "__main__":
    unittest.main()

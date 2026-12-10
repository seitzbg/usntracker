"""SQLite storage for notices. Notices are only ever added, never removed."""

import sqlite3
import time
from contextlib import closing

SCHEMA = """
CREATE TABLE IF NOT EXISTS notices (
    id        TEXT PRIMARY KEY,
    kind      TEXT NOT NULL,
    published TEXT NOT NULL,
    title     TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS notices_published ON notices (published);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path):
        self.path = path
        with closing(self._connect()) as conn:
            # WAL lets page views read while a sync is writing.
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            conn.commit()

    def _connect(self):
        return sqlite3.connect(self.path, timeout=30)

    def _write(self, fn):
        """Run fn(conn) and commit, retrying while another writer holds the lock."""
        delay = 0.2
        for attempt in range(6):
            try:
                with closing(self._connect()) as conn:
                    result = fn(conn)
                    conn.commit()
                    return result
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc) or attempt == 5:
                    raise
                time.sleep(delay)
                delay *= 2

    def add(self, notices):
        """Insert notices not yet stored. Returns how many were new."""
        rows = [(n["id"], n["id"].split("-", 1)[0], n["published"], n.get("title", "")) for n in notices]
        if not rows:
            return 0

        def insert(conn):
            before = conn.total_changes
            conn.executemany(
                "INSERT OR IGNORE INTO notices (id, kind, published, title) VALUES (?, ?, ?, ?)", rows
            )
            return conn.total_changes - before

        return self._write(insert)

    def count(self):
        with closing(self._connect()) as conn:
            return conn.execute("SELECT COUNT(*) FROM notices").fetchone()[0]

    def monthly_counts(self, first_month, last_month):
        """Rows of (month 'YYYY-MM', kind, count) for months in the inclusive range."""
        with closing(self._connect()) as conn:
            return conn.execute(
                "SELECT substr(published, 1, 7) AS month, kind, COUNT(*) FROM notices "
                "WHERE substr(published, 1, 7) BETWEEN ? AND ? GROUP BY month, kind ORDER BY month",
                (first_month, last_month),
            ).fetchall()

    def newest_published(self):
        with closing(self._connect()) as conn:
            return conn.execute("SELECT MAX(published) FROM notices").fetchone()[0]

    def get_meta(self, key, default=None):
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
            return row[0] if row else default

    def set_meta(self, key, value):
        self._write(
            lambda conn: conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
        )

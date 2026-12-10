"""Client for the public Ubuntu security notices API."""

import json
import re
import time
import urllib.request
from datetime import datetime, timezone

API_URL = "https://ubuntu.com/security/notices.json"
PAGE_SIZE = 20  # the API rejects anything larger
USER_AGENT = "usntracker/1.0"
_ID = re.compile(r"^[A-Z]{2,5}-\d+-\d+$")


class SourceError(Exception):
    pass


def _normalise_published(value):
    """Return the timestamp as a UTC 'YYYY-MM-DDTHH:MM:SS' string.

    The API gives naive timestamps, which are UTC.
    """
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S")


def parse_page(payload):
    """Turn one API response body into a list of notices."""
    try:
        items = json.loads(payload)["notices"]
    except (ValueError, KeyError, TypeError) as exc:
        raise SourceError(f"unexpected response: {exc}") from exc
    notices = []
    for item in items:
        try:
            notice_id = str(item["id"])
            if not _ID.match(notice_id):
                continue
            notices.append(
                {
                    "id": notice_id,
                    "published": _normalise_published(item["published"]),
                    "title": str(item.get("title") or "")[:300],
                }
            )
        except (KeyError, TypeError, ValueError):
            continue
    return notices


def fetch_page(offset, *, timeout=60, attempts=4, opener=urllib.request.urlopen, sleep=time.sleep):
    """Fetch the page of notices starting at offset, newest first."""
    url = f"{API_URL}?limit={PAGE_SIZE}&offset={int(offset)}&order=newest"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    last_error = None
    for attempt in range(attempts):
        try:
            with opener(request, timeout=timeout) as response:
                return parse_page(response.read())
        except SourceError:
            raise
        except Exception as exc:  # network errors, HTTP errors, timeouts
            last_error = exc
            if attempt < attempts - 1:
                sleep(2 + 3 * attempt)
    raise SourceError(f"could not fetch offset {offset}: {last_error}")

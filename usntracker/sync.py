"""Walks the notice list and stores what it finds.

The upstream list is paged 20 at a time and served from a cache, so pages read
in one walk can be of different ages and skip a few notices between them. One
pass is therefore not guaranteed complete. Stored notices are never deleted,
which makes repeated passes converge on the full set.
"""

from dataclasses import dataclass

from .source import PAGE_SIZE


@dataclass
class SyncResult:
    mode: str
    pages: int = 0
    seen: int = 0
    added: int = 0


def sync(store, fetch, *, mode, window_start, settle=3, max_pages=600, progress=None, pause=None):
    """Walk pages newest-first and store every notice seen.

    mode "full" walks back until notices are older than window_start
    ('YYYY-MM-DD'). mode "quick" stops earlier, once `settle` pages in a row
    held nothing new, which is enough to pick up recently published notices.
    """
    result = SyncResult(mode=mode)
    quiet_pages = 0
    for page in range(max_pages):
        notices = fetch(page * PAGE_SIZE)
        if not notices:
            break
        added = store.add(notices)
        result.pages += 1
        result.seen += len(notices)
        result.added += added
        if progress:
            progress(result)
        if min(n["published"] for n in notices) < window_start:
            break
        quiet_pages = 0 if added else quiet_pages + 1
        if mode == "quick" and quiet_pages >= settle:
            break
        if pause:
            pause()
    return result

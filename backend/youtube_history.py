"""The YouTube watch history: what the extension reads off the history page,
and the list the clients show to turn a video into a journal entry.

Capture is the browser's job (extension/youtube.html scrapes
youtube.com/feed/history in the signed-in browser); this module only stores and
serves. Downloading is not here either: a video becomes an entry by being
attached to one through the ordinary journal link route, and that route calls
`mark_journaled` so the list can tell what has already been written about.
"""
import re
import time
from datetime import date, datetime, timedelta

from ulid import ULID

from backend.db.connection import get_db

VIDEO_ID = re.compile(r'^[A-Za-z0-9_-]{11}$')
MAX_BATCH = 1000
MAX_TITLE = 300
MAX_CHANNEL = 200
MAX_LIST = 500
MAX_LOOKBACK_DAYS = 5 * 366  # nothing older is a plausible heading


def watch_url(video_id: str) -> str:
    return f'https://www.youtube.com/watch?v={video_id}'


def thumbnail_url(video_id: str) -> str:
    return f'https://i.ytimg.com/vi/{video_id}/mqdefault.jpg'


def _clean_day(value) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        return None


def _clean_int(value, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = int(value)
    return value if low <= value <= high else None


def _text(value, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ''


def ingest(items) -> dict:
    """Store a batch scraped from the history page, newest first as the page
    lists it. Returns `{added, seen, skipped}`.

    Rows are inserted oldest-first so the rowid — which orders a day — ends up
    larger for what the page showed higher up. A video already recorded for its
    day only has its blanks filled and its progress raised (watching on
    changes it, never lowers it); an item with no readable day is filed under
    today's date, which is right for whatever is new at the top of the page and
    the only honest guess for anything else.

    Days are YouTube's own calendar dates, not the app's 4am days: the page
    names a watch "Today" from midnight, so keying by 4am day would file the
    same watch under two dates around 04:00. A day more than one day ahead of the
    server's date (browser and server may sit in different timezones) is
    clamped to today; one more than `MAX_LOOKBACK_DAYS` back is a heading read wrong and
    the item is skipped.
    """
    if not isinstance(items, list):
        raise ValueError('items must be a list')
    if len(items) > MAX_BATCH:
        raise ValueError(f'At most {MAX_BATCH} items per batch.')
    now = int(time.time())
    today_date = datetime.fromtimestamp(now).date()
    today = today_date.isoformat()
    # The browser's calendar date can be a day ahead of the server's (UTC+14
    # to UTC-12 is 26 hours), so tomorrow is a plausible "Today"; only beyond
    # that is a heading wrong.
    latest = (today_date + timedelta(days=1)).isoformat()
    oldest = (today_date - timedelta(days=MAX_LOOKBACK_DAYS)).isoformat()
    db = get_db()
    added = seen = skipped = 0
    for item in reversed(items):
        video_id = item.get('videoId') if isinstance(item, dict) else None
        if not isinstance(video_id, str) or not VIDEO_ID.match(video_id):
            skipped += 1
            continue
        day = _clean_day(item.get('day')) or today
        if day < oldest:
            skipped += 1
            continue
        if day > latest:  # a heading read wrong; the future has no history
            day = today
        title = _text(item.get('title'), MAX_TITLE)
        channel = _text(item.get('channel'), MAX_CHANNEL) or None
        duration = _clean_int(item.get('durationSeconds'), 0, 60 * 60 * 24 * 3)
        progress = _clean_int(item.get('progress'), 0, 100)
        cur = db.execute(
            'INSERT OR IGNORE INTO youtube_watch_history'
            '(id, video_id, watched_day, title, channel, duration_s, progress,'
            ' first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?,?)',
            (str(ULID()), video_id, day, title, channel, duration, progress, now, now),
        )
        if cur.rowcount:
            added += 1
        else:
            seen += 1
            db.execute(
                "UPDATE youtube_watch_history SET last_seen_at=?,"
                " title=CASE WHEN title='' THEN ? ELSE title END,"
                ' channel=COALESCE(channel, ?), duration_s=COALESCE(duration_s, ?),'
                ' progress=MAX(COALESCE(progress, 0), COALESCE(?, 0))'
                ' WHERE video_id=? AND watched_day=?',
                (now, title, channel, duration, progress, video_id, day),
            )
    db.commit()
    return {'added': added, 'seen': seen, 'skipped': skipped}


def _item(row) -> dict:
    video_id = row['video_id']
    return {
        'id': row['id'],
        'videoId': video_id,
        'url': watch_url(video_id),
        'thumbnailUrl': thumbnail_url(video_id),
        'title': row['title'] or video_id,
        'channel': row['channel'],
        'durationSeconds': row['duration_s'],
        'progress': row['progress'],
        'watchedDay': row['watched_day'],
        'journaled': row['journal_entry_id'] is not None,
        'journalEntryId': row['journal_entry_id'],
    }


def list_history(*, limit: int = 200, offset: int = 0, include_journaled: bool = True,
                 day: str | None = None) -> dict:
    """The history, newest day first and, within a day, in the order watched
    last-to-first. Dismissed rows are left out."""
    limit = max(1, min(int(limit), MAX_LIST))
    offset = max(0, int(offset))
    where = ['dismissed_at IS NULL']
    params: list = []
    if not include_journaled:
        where.append('journal_entry_id IS NULL')
    if day is not None:
        clean = _clean_day(day)
        if clean is None:
            raise ValueError('day must be YYYY-MM-DD')
        where.append('watched_day=?')
        params.append(clean)
    db = get_db()
    rows = db.execute(
        'SELECT * FROM youtube_watch_history WHERE ' + ' AND '.join(where)
        + ' ORDER BY watched_day DESC, rowid DESC LIMIT ? OFFSET ?',
        (*params, limit + 1, offset),
    ).fetchall()
    return {'items': [_item(r) for r in rows[:limit]], 'hasMore': len(rows) > limit,
            **status()}


def status() -> dict:
    row = get_db().execute(
        'SELECT COUNT(*) AS n, MAX(last_seen_at) AS last FROM youtube_watch_history'
        ' WHERE dismissed_at IS NULL'
    ).fetchone()
    return {'total': row['n'], 'lastSyncAt': row['last']}


def dismiss(history_id: str) -> bool:
    db = get_db()
    cur = db.execute(
        'UPDATE youtube_watch_history SET dismissed_at=? WHERE id=? AND dismissed_at IS NULL',
        (int(time.time()), history_id),
    )
    db.commit()
    return bool(cur.rowcount)


def restore(history_id: str) -> bool:
    db = get_db()
    cur = db.execute(
        'UPDATE youtube_watch_history SET dismissed_at=NULL WHERE id=? AND dismissed_at IS NOT NULL',
        (history_id,),
    )
    db.commit()
    return bool(cur.rowcount)


def purge(*, dismissed_only: bool = False, before: str | None = None,
          everything: bool = False) -> int:
    """Delete stored history and return the rows removed.

    By default rows that carry state the next sync cannot rebuild are kept:
    one linked to a journal entry (its `journal_entry_id`) and one the user
    hid. A row deleted is re-ingested from the YouTube page as brand new —
    un-journaled and un-hidden — so deleting those would make a written-about
    video look unwritten and bring hidden ones back. `everything=True` is the
    explicit full wipe and removes them too.

    `dismissed_only` narrows to hidden rows (still sparing journaled ones
    unless `everything`); note they reappear, visible, on the next sync while
    YouTube still lists them. `before` narrows to watches before a YYYY-MM-DD
    day.
    """
    where, params = [], []
    if dismissed_only:
        where.append('dismissed_at IS NOT NULL')
    if before is not None:
        clean = _clean_day(before)
        if clean is None:
            raise ValueError('before must be YYYY-MM-DD')
        where.append('watched_day<?')
        params.append(clean)
    if not everything:
        where.append('journal_entry_id IS NULL')
        if not dismissed_only:
            where.append('dismissed_at IS NULL')
    db = get_db()
    cur = db.execute(
        'DELETE FROM youtube_watch_history'
        + (' WHERE ' + ' AND '.join(where) if where else ''),
        params,
    )
    db.commit()
    return cur.rowcount


def mark_journaled(video_id: str | None, entry_id: str,
                   attachment_id: str | None = None) -> None:
    """Note that `video_id` was attached to `entry_id`. Marks the most recent
    watch of that video not yet written about — a video watched on three days
    is three lines, and each is journaled by its own attach. A link that is not
    a video marks nothing. With `attachment_id`, nothing is marked unless that
    attachment still exists, decided inside the UPDATE itself, so an attachment
    deleted while its import ran cannot leave a mark behind."""
    if not video_id:
        return
    db = get_db()
    row = db.execute(
        'SELECT id FROM youtube_watch_history WHERE video_id=? AND journal_entry_id IS NULL'
        ' ORDER BY watched_day DESC, rowid DESC LIMIT 1',
        (video_id,),
    ).fetchone()
    if row:
        guard, extra = '', ()
        if attachment_id is not None:
            guard = (' AND EXISTS (SELECT 1 FROM journal_attachments'
                     ' WHERE id=? AND entry_id=?)')
            extra = (attachment_id, entry_id)
        db.execute(
            'UPDATE youtube_watch_history SET journal_entry_id=? WHERE id=?'
            ' AND journal_entry_id IS NULL' + guard,
            (entry_id, row['id'], *extra))
        db.commit()


def unmark_journaled(video_id: str | None, entry_id: str) -> None:
    """The attachment that marked `video_id` for `entry_id` is gone, so the
    watch is not written about after all."""
    if not video_id:
        return
    db = get_db()
    db.execute(
        'UPDATE youtube_watch_history SET journal_entry_id=NULL'
        ' WHERE video_id=? AND journal_entry_id=?',
        (video_id, entry_id),
    )
    db.commit()

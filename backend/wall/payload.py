"""GET /api/wall: everything the Surface's wall dashboard draws, in one read.

Two modes, stored in `settings.wall_mode` and switched from the iPhone:

- `standard` — the whole day: weather, the 12-week trends, the morning
  briefing, today's and tomorrow's events, to-dos, habits and server status.
- `display` — for when company is over: weather and the clock only.

**Display mode leaves the private sections out of the response, not just off
the screen.** A page that hides what it was sent still has it in its memory,
its localStorage cache and anyone's devtools; a payload that never contained it
cannot leak it. The login display code is the one exception, kept on purpose
in both modes so the wall can still be used to sign a device in.
"""
import json
import re
import time
from datetime import date, timedelta

from backend import auth
from backend.day_boundary import day_key_for
from backend.wall import trends, weather

MODES = ('standard', 'display')
DEFAULT_MODE = 'standard'
# Every key a display-mode payload may carry. Tests assert on this set, so a
# section added to the standard payload stays private until it is listed here.
DISPLAY_KEYS = frozenset({'mode', 'generatedAt', 'displayCode', 'weather'})

MAX_TODOS = 12
HABIT_DAYS = 14
BRIEFING_CHARS = 320


def get_mode(db) -> str:
    row = db.execute('SELECT wall_mode FROM settings LIMIT 1').fetchone()
    mode = row['wall_mode'] if row else None
    return mode if mode in MODES else DEFAULT_MODE


def set_mode(db, mode: str) -> str:
    if mode not in MODES:
        raise ValueError(f'mode must be one of {", ".join(MODES)}')
    db.execute('UPDATE settings SET wall_mode=?, updated_at=?', (mode, int(time.time())))
    db.commit()
    return mode


def display_code(db) -> str | None:
    """The rotating login code, only where it means anything (network mode),
    exactly as GET /api/settings exposes it."""
    if not auth.NETWORK_MODE:
        return None
    row = db.execute('SELECT network_code FROM settings LIMIT 1').fetchone()
    return row['network_code'] if row else None


def _plain(markdown: str) -> str:
    text = re.sub(r'[*_`#>]+', '', markdown)
    text = re.sub(r'\[([^\]]*)\]\([^)]*\)', r'\1', text)
    return re.sub(r'\s+', ' ', text).strip()


def briefing(db, day_key: str) -> str | None:
    """The first paragraph of this morning's briefing, as plain text."""
    from backend.day_plan import find_day_conversation
    conv = find_day_conversation(db, day_key)
    if not conv:
        return None
    rows = db.execute(
        "SELECT content, metadata FROM messages WHERE conversation_id=? AND role='assistant'"
        " AND metadata LIKE '%briefing%' ORDER BY created_at",
        (conv,),
    ).fetchall()
    for r in rows:
        try:
            if not json.loads(r['metadata'] or '{}').get('briefing'):
                continue
        except (ValueError, TypeError, AttributeError):
            continue
        paragraphs = [p for p in (r['content'] or '').split('\n\n') if _plain(p)]
        if not paragraphs:
            return None
        text = _plain(paragraphs[0])
        if len(text) > BRIEFING_CHARS:
            text = text[:BRIEFING_CHARS - 1].rsplit(' ', 1)[0] + '…'
        return text
    return None


def events(db, day_key: str) -> dict:
    """Today's and tomorrow's events, timed ones in order and all-day first."""
    from backend.calendar_query import events_in_range
    tomorrow = (date.fromisoformat(day_key) + timedelta(days=1)).isoformat()
    out: dict[str, list] = {'today': [], 'tomorrow': []}
    for e in events_in_range(db, day_key, tomorrow):
        when = e.get('occurrenceDate') or e['date']
        bucket = 'today' if when == day_key else 'tomorrow' if when == tomorrow else None
        if bucket is None:
            continue
        out[bucket].append({
            'title': e.get('title') or '',
            'time': None if e.get('all_day') else e.get('time'),
            'endTime': None if e.get('all_day') else e.get('end_time'),
            'allDay': bool(e.get('all_day')),
        })
    for bucket in out.values():
        bucket.sort(key=lambda ev: (not ev['allDay'], ev['time'] or ''))
    return out


def todos(db) -> dict:
    rows = db.execute(
        "SELECT title FROM todos WHERE list='todo' AND done=0"
        ' ORDER BY due IS NULL, due, priority, created_at'
    ).fetchall()
    return {'items': [r['title'] for r in rows[:MAX_TODOS]], 'total': len(rows)}


def habits(db, day_key: str) -> list[dict]:
    """Each habit with its last two weeks: 1 done, 2 excused, 0 neither."""
    from backend import habit_streaks
    from backend.routes.tasks import excused_habit_days
    tasks = db.execute('SELECT id, title FROM daily_tasks ORDER BY position').fetchall()
    done: dict[str, list[str]] = {}
    for c in db.execute('SELECT task_id, date FROM daily_task_completions'):
        done.setdefault(c['task_id'], []).append(c['date'])
    excused = excused_habit_days(db)
    today = date.fromisoformat(day_key)
    window = [(today - timedelta(days=HABIT_DAYS - 1 - i)).isoformat() for i in range(HABIT_DAYS)]
    out = []
    for t in tasks:
        mine = set(done.get(t['id'], []))
        off = excused.get(t['id'], set()) | excused.get(None, set())
        out.append({
            'name': t['title'],
            'streak': habit_streaks.current_streak(sorted(mine), day_key, sorted(off)),
            'doneToday': day_key in mine,
            'days': [1 if d in mine else 2 if d in off else 0 for d in window],
        })
    return out


def status(db, now: float) -> dict:
    from backend.ai.jobs import pending_count
    return {'jobsQueued': pending_count(), 'backupAgeDays': _backup_age(db)}


def _backup_age(db) -> int | None:
    from pathlib import Path

    from backend.ops.backup_config import get_config
    from backend.ops.backup_status import snapshot_age_days, snapshot_dates
    path = get_config(db)['path']
    if not path:
        return None
    try:
        names = [p.name for p in (Path(path) / 'db').iterdir() if p.is_dir()]
    except OSError:
        return None
    dates = snapshot_dates(names)
    return snapshot_age_days(dates[-1] if dates else None, date.today())


def build(db, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    mode = get_mode(db)
    payload = {
        'mode': mode,
        'generatedAt': int(now),
        'displayCode': display_code(db),
        'weather': weather.for_wall(db, now),
    }
    if mode == 'display':
        return payload
    day_key = day_key_for(int(now))
    payload.update({
        'trends': trends.cached(db, int(now)),
        'briefing': briefing(db, day_key),
        'events': events(db, day_key),
        'todos': todos(db),
        'habits': habits(db, day_key),
        'status': status(db, now),
    })
    return payload

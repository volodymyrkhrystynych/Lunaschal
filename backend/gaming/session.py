"""A day's gaming session: how long it may run, and what more time costs.

An unlock (`review` on a workday, `start` on any other day) opens a session
with two ends, whichever comes first: the stop time the user picked on the
card, and a budget of play time. The budget starts at two hours and grows an
hour per to-do finished from a list of five open ones, up to a cap — five
hours on a workday, ten on any other day. An override opens no session at
all: it is the way round the lock, and is left unlimited until it is abused.

Play time is what the enforcer saw a game running, not the time since the
unlock, so a session the user walks away from is still there when they come
back. Everything here is derived from rows (`gaming_unlocks`,
`gaming_extensions`, the to-do tables) on every call; nothing is stored about
the session but what was played and what was bought.
"""
import json
from datetime import datetime, timedelta

from backend.day_boundary import DAY_ROLLOVER_HOUR, day_bounds

FREE_MINUTES = 120
HOUR = 60
WARN_MINUTES = 10
WORKDAY_CAP = 300
FREE_DAY_CAP = 600
CHOICES = 5


def parse_stop(value) -> str:
    """A stop time as "HH:MM", or ValueError."""
    if not isinstance(value, str):
        raise ValueError('Pick the time you will stop playing')
    try:
        parsed = datetime.strptime(value.strip(), '%H:%M')
    except ValueError:
        raise ValueError('Stop time must look like 23:00') from None
    return parsed.strftime('%H:%M')


def stop_moment(day: str, stop_at: str) -> int:
    """`stop_at` as a unix time inside the 4am day `day`: 01:30 is after midnight."""
    hour, minute = (int(p) for p in stop_at.split(':'))
    when = datetime.fromisoformat(day).replace(hour=hour, minute=minute)
    if hour < DAY_ROLLOVER_HOUR:
        when += timedelta(days=1)
    return int(when.timestamp())


def choices(db, day: str, limit: int = CHOICES) -> list[dict]:
    """The open to-dos one of which buys the next step: the Todos list and
    today's chat bar together, soonest due first, then highest priority (1),
    then oldest. A bar row that restates a listed to-do is left out, since
    ticking either ticks both."""
    rows = [{'kind': 'todo', 'id': r['id'], 'title': r['title'], 'due': r['due'],
             'priority': r['priority'], 'created': r['created_at']}
            for r in db.execute("SELECT id, title, due, priority, created_at FROM todos"
                                " WHERE list='todo' AND done=0")]
    listed = {r['id'] for r in rows}
    rows += [{'kind': 'chat_todo', 'id': r['id'], 'title': r['title'], 'due': r['due'],
              'priority': r['priority'], 'created': r['created_at']}
             for r in db.execute('SELECT id, title, due, priority, created_at, source_type, source_id'
                                 ' FROM chat_todos WHERE day_key=? AND done=0', (day,))
             if not (r['source_type'] == 'todo' and r['source_id'] in listed)]
    rows.sort(key=lambda r: (r['due'] is None, r['due'] or 0, r['priority'] or 3, r['created'] or 0))
    return [{'kind': r['kind'], 'id': r['id'], 'title': r['title']} for r in rows[:limit]]


def completed_since(db, choice: dict, since: int) -> bool:
    """Whether a to-do was finished at or after `since`. A to-do is read from
    the completion log, because a repeating one resets `done` the moment it
    is ticked."""
    kind, ref = choice.get('kind'), choice.get('id')
    if not isinstance(ref, str):
        return False
    if kind == 'todo':
        return db.execute("SELECT 1 FROM task_events WHERE kind='todo_completed' AND ref_id=?"
                          ' AND created_at >= ?', (ref, since)).fetchone() is not None
    if kind == 'chat_todo':
        return db.execute('SELECT 1 FROM chat_todos WHERE id=? AND done=1 AND completed_at >= ?',
                          (ref, since)).fetchone() is not None
    return False


def finished(db, since: int, used: set[tuple[str, str]], limit: int = CHOICES) -> list[dict]:
    """To-dos finished at or after `since` that have not bought anything yet,
    newest first, marked `done`. These go at the top of a gaming card, so a
    to-do ticked off before asking still pays for the step it was done for.
    Read from the completion log for the same reason as `completed_since`; a
    bar row that restates a to-do is left out, since ticking either ticks both."""
    rows = [('todo', r['ref_id'], r['title'], r['at']) for r in db.execute(
        "SELECT e.ref_id, COALESCE(t.title, e.title) AS title, MAX(e.created_at) AS at"
        " FROM task_events e LEFT JOIN todos t ON t.id = e.ref_id"
        " WHERE e.kind='todo_completed' AND e.ref_id IS NOT NULL AND e.created_at >= ?"
        " GROUP BY e.ref_id", (since,))]
    listed = {ref for _, ref, _, _ in rows}
    rows += [('chat_todo', r['id'], r['title'], r['completed_at']) for r in db.execute(
        'SELECT id, title, completed_at, source_type, source_id FROM chat_todos'
        ' WHERE done=1 AND completed_at >= ?', (since,))
        if not (r['source_type'] == 'todo' and r['source_id'] in listed)]
    rows = [r for r in rows if (r[0], r[1]) not in used]
    rows.sort(key=lambda r: -(r[3] or 0))
    return [{'kind': kind, 'id': ref, 'title': title or '', 'done': True} for kind, ref, title, _ in rows[:limit]]


def first_completed(db, offered: list, since: int) -> dict | None:
    for choice in offered:
        if isinstance(choice, dict) and completed_since(db, choice, since):
            return {'kind': choice['kind'], 'id': choice['id'], 'title': str(choice.get('title') or '')[:200]}
    return None


def extensions(db, day: str) -> list[dict]:
    return [dict(r) for r in db.execute('SELECT * FROM gaming_extensions WHERE day=? ORDER BY created_at',
                                        (day,))]


def spent(db, day: str, row: dict | None) -> set[tuple[str, str]]:
    """To-dos that already bought something today, which cannot buy twice."""
    used = {(e['source_kind'], e['source_id']) for e in extensions(db, day)}
    try:
        earned = json.loads(row.get('earned_by') or 'null') if row else None
    except (TypeError, ValueError):
        earned = None
    if isinstance(earned, dict) and earned.get('kind') and earned.get('id'):
        used.add((earned['kind'], earned['id']))
    return used


def state(db, row: dict, workday: bool, now: int) -> dict | None:
    """The session a non-override unlock row opened, as of `now`."""
    if row is None or row['method'] == 'override':
        return None
    day = row['day']
    bought = len(extensions(db, day))
    cap = WORKDAY_CAP if workday else FREE_DAY_CAP
    budget = min(FREE_MINUTES + HOUR * bought, cap)
    played = int(row.get('played_seconds') or 0)
    stop_at = row.get('stop_at')
    # A row from before stop times existed ends with its 4am day.
    stop = stop_moment(day, stop_at) if stop_at else day_bounds(day)[1]
    left_budget = max(0, budget * 60 - played)
    left_stop = max(0, stop - now)
    over_reason = 'stop' if left_stop == 0 else 'time' if left_budget == 0 else None
    limited_by = 'stop' if left_stop <= left_budget else 'time'
    return {
        'stopAt': stop_at,
        'playedMinutes': played // 60,
        'budgetMinutes': budget,
        'capMinutes': cap,
        'remainingMinutes': min(left_budget, left_stop) // 60,
        'limitedBy': limited_by,
        'over': over_reason is not None,
        'overReason': over_reason,
        'canExtend': limited_by == 'time' and budget < cap and left_stop > 0,
        'extensions': bought,
    }

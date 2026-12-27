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
# Minutes left at which the enforcer warns and offers another hour, each once
# per budget: early enough to finish a to-do before time runs out, then again
# as a last call.
WARN_AT = (45, 15)
WORKDAY_CAP = 300
FREE_DAY_CAP = 600
CHOICES = 5
GAMING_CARDS = ('unlock_gaming', 'start_gaming', 'extend_gaming')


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


def _excused_habits(db, day: str) -> set[str]:
    """Habits the user said were out of their hands today, or every habit when
    the whole day was: never asked for as the price of a game."""
    rows = db.execute("SELECT target_kind, target_id FROM day_excuses WHERE day=? AND kind != 'internal'"
                      " AND target_kind IN ('habit','day')", (day,)).fetchall()
    if any(r['target_kind'] == 'day' for r in rows):
        return {r['id'] for r in db.execute('SELECT id FROM daily_tasks')}
    return {r['target_id'] for r in rows if r['target_id']}


def _choice(kind: str, row, minutes=None) -> dict:
    choice = {'kind': kind, 'id': row['id'], 'title': row['title']}
    if minutes:
        choice['minutes'] = minutes
    return choice


def _smallest(rows: list[tuple]) -> list[dict]:
    """(choice, minutes, tiebreak) rows, quickest first; unestimated after the rest."""
    rows.sort(key=lambda r: (r[1] is None, r[1] or 0, r[2]))
    return [r[0] for r in rows]


def choices(db, day: str, limit: int = CHOICES) -> list[dict]:
    """What one of which buys the next step, in two tiers, quickest first in each:

    1. Today's open chat to-dos and the habits not yet ticked today. These
       are the day's own plan, so they come before anything else. A bar row
       restating a habit is offered as the habit, since ticking either ticks
       both.
    2. Todos-list items the assistant judged important
       (backend/ai/todo_assessment.py), only for the slots the first tier
       leaves. Items it judged unimportant are never offered; items not judged
       yet come last, so a list nobody has sized up still has something on it.

    An item that can't be finished on demand (`excluded`) is in neither tier.
    Anything still unestimated is queued for an estimate on the way.
    """
    from backend.ai import todo_assessment
    queued = False

    def note(table, row):
        nonlocal queued
        if todo_assessment.needs_assessment(table, row):
            todo_assessment.enqueue(db, table, row['id'])
            queued = True

    excused = _excused_habits(db, day)
    ticked = {r['task_id'] for r in db.execute('SELECT task_id FROM daily_task_completions WHERE date=?', (day,))}
    habits = {}
    for r in db.execute('SELECT id, title, cue, est_minutes, assessed_text, time_bound, position FROM daily_tasks'):
        note('daily_tasks', r)
        if r['id'] not in ticked and r['id'] not in excused and not excluded(db, 'habit', r['id']):
            habits[r['id']] = (_choice('habit', r, r['est_minutes']), r['est_minutes'], r['position'] or 0)
    first = list(habits.values())
    for r in db.execute('SELECT id, title, notes, est_minutes, assessed_text, time_bound, created_at, source_type,'
                        ' source_id FROM chat_todos WHERE day_key=? AND done=0', (day,)):
        if r['source_type'] == 'daily':
            continue  # the habit itself is offered, or was ticked
        note('chat_todos', r)
        if excluded(db, 'chat_todo', r['id']):
            continue
        first.append((_choice('chat_todo', r, r['est_minutes']), r['est_minutes'], r['created_at'] or 0))
    picked = _smallest(first)
    bar_todos = {r['source_id'] for r in db.execute(
        "SELECT source_id FROM chat_todos WHERE day_key=? AND source_type='todo'", (day,))}
    important, unjudged = [], []
    for r in db.execute("SELECT id, title, notes, due, est_minutes, important, assessed_text, assessment_source,"
                        " time_bound, created_at FROM todos WHERE list='todo' AND done=0"):
        note('todos', r)
        if r['id'] in bar_todos or excluded(db, 'todo', r['id']):
            continue  # already on the list as its bar row, or not doable on demand
        row = (_choice('todo', r, r['est_minutes']), r['est_minutes'], (r['due'] or float('inf'), r['created_at'] or 0))
        if r['important'] == 1:
            important.append(row)
        elif r['important'] is None:
            unjudged.append(row)
    picked += _smallest(important) + _smallest(unjudged)
    if queued:
        db.commit()
    return picked[:limit]


def required_list(db, day: str) -> list[dict]:
    """Habits marked as needed before games unlock (`daily_tasks.gaming_required`),
    as habit choices in list order: ticked ones marked `done`, excused ones left
    out. What an unlock or start card draws, as of now."""
    excused = _excused_habits(db, day)
    rows = db.execute(
        'SELECT t.id, t.title, t.est_minutes, c.id AS ticked FROM daily_tasks t'
        ' LEFT JOIN daily_task_completions c ON c.task_id = t.id AND c.date = ?'
        ' WHERE t.gaming_required = 1 ORDER BY t.position', (day,)).fetchall()
    out = []
    for r in rows:
        if r['id'] in excused:
            continue
        choice = _choice('habit', r, r['est_minutes'])
        if r['ticked']:
            choice['done'] = True
        out.append(choice)
    return out


def required_open(db, day: str) -> list[dict]:
    """The required habits still open on `day`. An unlock or start card is
    refused while any is left; the override is not."""
    return [c for c in required_list(db, day) if not c.get('done')]


def refresh_required(db, messages: list[dict], day: str) -> list[dict]:
    """Pending gaming cards for `day` with `data.required` (unlock and start)
    and `data.exercise` (all three) redrawn from the habits and the workout log
    as they are now. The list stored when a card was staged goes
    stale as habits are ticked or marked required, and the server checks the
    current list on accept; this keeps what the card shows the same as what
    accept will ask for. Read-time only: nothing is written back."""
    from backend.gaming import lock
    current = None
    row = lock.unlock_row(db, day)
    for message in messages:
        raw = message.get('metadata')
        if not isinstance(raw, str) or not any(f'"{k}"' in raw for k in GAMING_CARDS):
            continue
        try:
            meta = json.loads(raw)
        except (TypeError, ValueError):
            continue
        changed = False
        for card in meta.get('proposals') or []:
            if (isinstance(card, dict) and card.get('kind') in GAMING_CARDS
                    and card.get('status') == 'pending' and isinstance(card.get('data'), dict)
                    and card['data'].get('day') == day):
                if card['kind'] != 'extend_gaming':
                    if current is None:
                        current = required_list(db, day)
                    card['data']['required'] = current
                from backend.gaming import skips
                card['data']['skips'] = {'left': skips.left(db, day), 'allowance': skips.allowance(db, day)}
                state = lock.exercise_state(db, day, row)
                if state is not None:
                    card['data']['exercise'] = state
                else:
                    card['data'].pop('exercise', None)
                changed = True
        if changed:
            message['metadata'] = json.dumps(meta)
    return messages


def label(choice: dict) -> str:
    """A choice as the chat says it: "Stretch (~5 m)", so how small the step
    is comes across."""
    title = str(choice.get('title') or '')
    minutes = choice.get('minutes')
    return f'{title} (~{minutes} m)' if minutes else title


_TABLE = {'todo': 'todos', 'habit': 'daily_tasks', 'chat_todo': 'chat_todos'}


def excluded(db, kind: str, ref: str) -> bool:
    """Whether an item can't buy game time because it can't be finished on
    demand: the user's own say (`no_gaming`), else the assistant's
    `time_bound`. A bar row restating a to-do or habit goes by that row."""
    if kind == 'chat_todo':
        bar = db.execute('SELECT source_type, source_id FROM chat_todos WHERE id=?', (ref,)).fetchone()
        source = {'todo': 'todo', 'daily': 'habit'}.get(bar['source_type']) if bar else None
        if source and db.execute(f'SELECT 1 FROM {_TABLE[source]} WHERE id=?', (bar['source_id'],)).fetchone():
            kind, ref = source, bar['source_id']
    if kind not in _TABLE:
        return False
    row = db.execute(f'SELECT COALESCE(no_gaming, time_bound, 0) AS out FROM {_TABLE[kind]} WHERE id=?',
                     (ref,)).fetchone()
    return row is not None and bool(row['out'])


def pays(db, choice: dict) -> bool:
    """Whether finishing this can buy game time at all: not something that
    can't be done on demand (`excluded`), nor a Todos-list item the assistant
    judged unimportant (a hand-set estimate is the user's own say)."""
    if excluded(db, choice.get('kind'), choice.get('id')):
        return False
    if choice.get('kind') != 'todo':
        return True
    row = db.execute('SELECT important FROM todos WHERE id=?', (choice.get('id'),)).fetchone()
    return row is None or row['important'] != 0


def completed_since(db, choice: dict, since: int) -> bool:
    """Whether a to-do or habit was finished at or after `since`. To-dos and
    habits are read from the completion log, because a repeating to-do resets
    `done` the moment it is ticked, and a habit has no `done` at all. An
    unimportant to-do never counts (`pays`)."""
    kind, ref = choice.get('kind'), choice.get('id')
    if not isinstance(ref, str) or not pays(db, choice):
        return False
    if kind in ('todo', 'habit'):
        event = 'todo_completed' if kind == 'todo' else 'daily_completed'
        return db.execute('SELECT 1 FROM task_events WHERE kind=? AND ref_id=? AND created_at >= ?',
                          (event, ref, since)).fetchone() is not None
    if kind == 'chat_todo':
        return db.execute('SELECT 1 FROM chat_todos WHERE id=? AND done=1 AND completed_at >= ?',
                          (ref, since)).fetchone() is not None
    return False


def finished(db, since: int, used: set[tuple[str, str]], limit: int = CHOICES) -> list[dict]:
    """To-dos and habits finished at or after `since` that have not bought
    anything yet, newest first, marked `done`. These go at the top of a gaming
    card, so one ticked off before asking still pays for the step it was done
    for. Read from the completion log for the same reason as
    `completed_since`; a bar row that restates a to-do or a habit is left
    out, since ticking either ticks both. What never pays (`pays`) is left
    out too."""
    rows = [('todo', r['ref_id'], r['title'], r['at']) for r in db.execute(
        "SELECT e.ref_id, COALESCE(t.title, e.title) AS title, MAX(e.created_at) AS at"
        " FROM task_events e LEFT JOIN todos t ON t.id = e.ref_id"
        " WHERE e.kind='todo_completed' AND e.ref_id IS NOT NULL AND e.created_at >= ?"
        " AND COALESCE(t.important, 1) != 0 GROUP BY e.ref_id", (since,))]
    rows += [('habit', r['ref_id'], r['title'], r['at']) for r in db.execute(
        "SELECT e.ref_id, COALESCE(d.title, e.title) AS title, MAX(e.created_at) AS at"
        " FROM task_events e LEFT JOIN daily_tasks d ON d.id = e.ref_id"
        " WHERE e.kind='daily_completed' AND e.ref_id IS NOT NULL AND e.created_at >= ?"
        " GROUP BY e.ref_id", (since,))]
    listed = {(kind, ref) for kind, ref, _, _ in rows}
    rows += [('chat_todo', r['id'], r['title'], r['completed_at']) for r in db.execute(
        'SELECT id, title, completed_at, source_type, source_id FROM chat_todos'
        ' WHERE done=1 AND completed_at >= ?', (since,))
        if not ((r['source_type'] == 'todo' and ('todo', r['source_id']) in listed)
                or (r['source_type'] == 'daily' and ('habit', r['source_id']) in listed))]
    rows = [r for r in rows if (r[0], r[1]) not in used and pays(db, {'kind': r[0], 'id': r[1]})]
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

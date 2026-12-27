"""The gaming lock: games stay closed until a session is opened, and close
again when it ends.

Whether games are locked is **derived, never stored**: the lock is on and
today's 4am day either has no `gaming_unlocks` row or its session is over
(`backend/gaming/session.py`). So a new day locks itself at 4am with no job to
run, and a server that was off all night is right on its first tick — the same
reasoning as the Journal's filing flag.

The weekdays in settings are **workdays**. On a workday the way out is telling
the chat agent you're done with work (`end_workday` → the `unlock_gaming`
card): it stamps the day's provisional rating, and also needs a stop time and
one to-do finished from a list of five open ones. On any other day it is the
`start_gaming` card, which needs only the stop time. Either opens a session
with a play budget that more to-dos extend.

The override unlocks without any of that, takes a typed reason, and counts as
a missed item in that day's review (`backend/coach/day_facts.py`). Nothing
stops the override — a lock with no way out is a lock that gets switched off
for good — it just costs something you can see the next morning. It opens no
session: an override is unlimited, until that turns out to be abused.
"""
import json
import time
from datetime import date

from ulid import ULID

from backend.day_boundary import day_bounds, day_key_for
from backend.gaming import exercise, session, skips

DEFAULT_DAYS = [0, 1, 2, 3, 4]  # Monday–Friday, date.weekday()
# Matched against a process's name and its first argument's basename,
# case-insensitively. Wine processes show as the Windows exe name.
DEFAULT_PATTERNS = ['steam', 'steam.sh', 'steamwebhelper', 'Battle.net.exe', 'Battle.net Launcher.exe',
                    'Agent.exe', 'lutris', 'heroic', 'legendary']
METHODS = ('review', 'override', 'start')
CHOICE_KINDS = ('todo', 'chat_todo', 'habit')
MIN_REASON = 10


def _now(now):
    return int(now if now is not None else time.time())


def _json_list(raw, default):
    try:
        value = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        value = None
    return value if isinstance(value, list) else list(default)


def settings(db) -> dict:
    row = db.execute('SELECT * FROM settings WHERE id=1').fetchone()
    row = dict(row) if row else {}
    days = [d for d in _json_list(row.get('gaming_lock_days'), DEFAULT_DAYS)
            if isinstance(d, int) and 0 <= d <= 6]
    patterns = [p for p in _json_list(row.get('gaming_lock_patterns'), DEFAULT_PATTERNS)
                if isinstance(p, str) and p.strip()]
    return {'enabled': bool(row.get('gaming_lock_enabled')), 'days': sorted(set(days)),
            'patterns': patterns, 'exercise': bool(row.get('gaming_exercise_enabled', 1))}


def update_settings(db, changes: dict) -> dict:
    for key, value in changes.items():
        if key == 'enabled':
            if not isinstance(value, bool):
                raise ValueError('enabled must be true or false')
            db.execute('UPDATE settings SET gaming_lock_enabled=? WHERE id=1', (int(value),))
        elif key == 'exercise':
            if not isinstance(value, bool):
                raise ValueError('exercise must be true or false')
            db.execute('UPDATE settings SET gaming_exercise_enabled=? WHERE id=1', (int(value),))
        elif key == 'days':
            if (not isinstance(value, list)
                    or not all(isinstance(d, int) and not isinstance(d, bool) and 0 <= d <= 6 for d in value)):
                raise ValueError('days must be a list of weekdays 0 (Monday) to 6 (Sunday)')
            db.execute('UPDATE settings SET gaming_lock_days=? WHERE id=1', (json.dumps(sorted(set(value))),))
        elif key == 'patterns':
            if not isinstance(value, list) or not all(isinstance(p, str) for p in value):
                raise ValueError('patterns must be a list of process names')
            cleaned = [p.strip() for p in value if p.strip()][:50]
            if any(len(p) > 100 for p in cleaned):
                raise ValueError('a process name is too long')
            db.execute('UPDATE settings SET gaming_lock_patterns=? WHERE id=1', (json.dumps(cleaned),))
        else:
            raise ValueError(f'Unknown gaming lock setting {key!r}')
    db.commit()
    return settings(db)


def unlock_row(db, day: str) -> dict | None:
    row = db.execute('SELECT * FROM gaming_unlocks WHERE day=?', (day,)).fetchone()
    return dict(row) if row else None


def applies(db, day: str) -> bool:
    """Whether the lock covers `day`: every day, once it is switched on."""
    return settings(db)['enabled']


def workday(db, day: str) -> bool:
    """Whether `day` is a workday, which is unlocked by the end-of-work
    review rather than a plain start card."""
    return date.fromisoformat(day).weekday() in settings(db)['days']


def session_state(db, row: dict | None, now: int | None = None) -> dict | None:
    if row is None:
        return None
    return session.state(db, row, workday(db, row['day']), _now(now))


def locked(db, now: int | None = None) -> bool:
    now = _now(now)
    day = day_key_for(now)
    if not applies(db, day):
        return False
    row = unlock_row(db, day)
    if row is None:
        return True
    current = session_state(db, row, now)
    return bool(current and current['over'])


def work_end(db, day: str) -> str | None:
    """When the calendar says today's work ends ("HH:MM"), if it says.
    The location trail already moves the work occurrence to the real
    departure (backend/location/work_calendar.py), so this is the honest
    end whenever the phone was there."""
    from backend.calendar_query import events_in_range
    from backend.location.work_calendar import is_work_event
    ends = [e['end_time'] for e in events_in_range(db, day, day)
            if e.get('date') == day and e.get('end_time') and not e.get('all_day') and is_work_event(e)]
    return max(ends) if ends else None


def _earned(row: dict | None) -> dict | None:
    try:
        value = json.loads(row.get('earned_by') or 'null') if row else None
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def status(db, now: int | None = None) -> dict:
    now = _now(now)
    day = day_key_for(now)
    row = unlock_row(db, day)
    on = applies(db, day)
    current = session_state(db, row, now) if on else None
    is_locked = on and (row is None or bool(current and current['over']))
    # What the next step costs: shown while locked (the unlock card's list)
    # and while more time can be bought.
    wants = on and ((row is None and workday(db, day)) or bool(current and current['canExtend']))
    return {
        'day': day,
        'applies': on,
        'workday': workday(db, day),
        'locked': is_locked,
        'unlockedAt': row['unlocked_at'] if row else None,
        'method': row['method'] if row else None,
        'reason': row['reason'] if row else None,
        'ratingAtUnlock': row['rating_at_unlock'] if row else None,
        'earnedBy': _earned(row),
        'workEnd': work_end(db, day),
        'session': current,
        'choices': next_choices(db, day, row) if wants else [],
        # The exercise the next step costs, with progress; None when it is off.
        'exercise': exercise_state(db, day, row, now) if on and (row is None or wants) else None,
        # Habits still to tick before today's unlock or start card will take.
        'requiredHabits': session.required_open(db, day) if on and row is None else [],
        # The week's skip points, which the agent sets (backend/gaming/skips.py).
        'skips': skips.state(db, day) if on else None,
        'settings': settings(db),
    }


def exercise_state(db, day: str, row: dict | None, now: int | None = None) -> dict | None:
    """The exercise the next step costs and how far along it is, or None when
    exercise is switched off or there is no step to buy (an override opens no
    session). Step 0 is the unlock; the Nth hour bought is step N."""
    now = _now(now)
    # Only a step that can be bought has a plan: a read at an unbuyable one
    # (lock off, cap reached, stop time first) would otherwise store a plan
    # nobody ever does, and the next day's rotation would avoid it.
    if not exercise.enabled(db) or not applies(db, day):
        return None
    if row is None:
        step = 0
    elif row['method'] == 'override':
        return None
    else:
        current = session_state(db, row, now)
        if current is None or not current['canExtend']:
            return None
        step = len(session.extensions(db, day)) + 1
    return exercise.progress(db, day, step, min(paid_since(db, day, row), now), now)


def check_exercise(db, day: str, row: dict | None, now: int | None = None) -> dict | None:
    """ValueError naming the exercise still to do before the next step; else
    the step's exercise state (None when there is none), for `exercise.complete`."""
    state = exercise_state(db, day, row, now)
    if state is not None and not state['met']:
        raise ValueError('Do these exercises first: ' + exercise.left(state))
    return state


def log_exercise(db, name: str, reps: int, step: int | None = None, now: int | None = None) -> dict:
    """Set what the card logged for one of the next step's exercises to `reps`
    (0 takes it back) and return the step's exercise state afterwards. `step`,
    when given, must still be the next step: a card left open across an hour
    bought must not log toward the wrong one."""
    now = _now(now)
    day = day_key_for(now)
    state = exercise_state(db, day, unlock_row(db, day), now)
    if state is None:
        raise ValueError('No exercise is owed right now')
    if step is not None and step != state['step']:
        raise ValueError('That exercise was for an earlier step; reopen the card')
    exercise.set_reps(db, day, state['step'], name, reps, now)
    return exercise_state(db, day, unlock_row(db, day), now)


def next_choices(db, day: str, row: dict | None = None) -> list[dict]:
    """The five open to-dos on offer, less any that already bought something."""
    used = session.spent(db, day, row)
    return [c for c in session.choices(db, day, limit=session.CHOICES + len(used))
            if (c['kind'], c['id']) not in used][:session.CHOICES]


def paid_since(db, day: str, row: dict | None) -> int:
    """From when a finished to-do pays for the next step: the day's start for
    the unlock, else the unlock or the newest hour bought — so a to-do done
    before the step it could have bought cannot be saved up for a later one."""
    if row is None:
        return day_bounds(day)[0]
    return max([row['unlocked_at']] + [e['created_at'] for e in session.extensions(db, day)])


def card_choices(db, day: str, row: dict | None = None) -> list[dict]:
    """What a gaming card lists: to-dos already finished toward the next step
    first (`done`, so the card can be accepted as it is), then the open ones,
    five in all. A repeating to-do, open again once ticked, is listed once."""
    done = session.finished(db, paid_since(db, day, row), session.spent(db, day, row))
    seen = {(c['kind'], c['id']) for c in done}
    return (done + [c for c in next_choices(db, day, row) if (c['kind'], c['id']) not in seen])[:session.CHOICES]


def unlock(db, day: str, method: str, *, reason: str | None = None, rating: int | None = None,
           stop_at: str | None = None, earned_by: dict | None = None,
           now: int | None = None) -> dict:
    """Unlock `day`. Idempotent: a day already unlocked keeps its first row,
    so a review unlock after an override does not launder the override."""
    if method not in METHODS:
        raise ValueError(f'method must be one of {", ".join(METHODS)}')
    reason = (reason or '').strip() or None
    if method == 'override' and (reason is None or len(reason) < MIN_REASON):
        raise ValueError(f'Say why, in at least {MIN_REASON} characters')
    if reason and len(reason) > 500:
        raise ValueError('reason must be at most 500 characters')
    # OR IGNORE rather than check-then-insert: the card and the override can
    # land together (phone and web), and UNIQUE(day) keeps whichever came first.
    db.execute('INSERT OR IGNORE INTO gaming_unlocks'
               ' (id, day, method, reason, rating_at_unlock, work_end, unlocked_at, stop_at, earned_by)'
               ' VALUES (?,?,?,?,?,?,?,?,?)',
               (str(ULID()), day, method, reason, rating, work_end(db, day), _now(now), stop_at,
                json.dumps(earned_by) if earned_by else None))
    db.commit()
    return unlock_row(db, day)


def lift(db, method: str, *, reason: str | None = None, stop_at: str | None = None,
         earned_by: dict | None = None, skip: bool = False, now: int | None = None) -> dict:
    """Unlock today and bring today's review up to date with it.

    A review unlock stamps the rating the user was just shown; an override
    adds a missed item to the day (`day_facts.gather`), so the review is
    revised afterwards and any card already in the chat shows the new rating.
    `review` is for workdays and `start` for every other day; both need a
    stop time still ahead.
    """
    from backend.coach import review
    now = _now(now)
    day = day_key_for(now)
    if not applies(db, day):
        raise ValueError('The gaming lock is off')
    if method == 'review' and not workday(db, day):
        raise ValueError('Today is not a workday — start a session instead')
    if method == 'start' and workday(db, day):
        raise ValueError('Today is a workday — close out work first')
    if method in ('review', 'start'):
        stop_at = session.parse_stop(stop_at)
        if session.stop_moment(day, stop_at) <= now:
            raise ValueError('Pick a stop time later than now')
    state = None
    first = unlock_row(db, day) is None
    # A skip point stands in for the required habits, the exercise and the to-do.
    skip = skip and first and method in ('review', 'start')
    if skip:
        if skips.left(db, day) <= 0:
            raise ValueError(f'No skip points left this week ({skips.allowance(db, day)} a week)')
        earned_by = {'skipped': True}
    elif method in ('review', 'start') and first:
        check_required(db, day)
        state = check_exercise(db, day, None, now)
    rating = review.draft(day, now)['rating'] if method == 'review' else None
    row = unlock(db, day, method, reason=reason, rating=rating, stop_at=stop_at,
                 earned_by=earned_by, now=now)
    if skip and _earned(row) == {'skipped': True}:
        # Charged against step 0 itself, not against this request: when two
        # skipped accepts land in the same second both see the one row the
        # UNIQUE(day) kept, and UNIQUE(day, step) keeps it to one point.
        skips.spend(db, day, 0, now)
        db.commit()
    elif first and row['method'] != 'override':
        # A skipped step's exercise was not done, so its targets hold.
        exercise.complete(db, day, 0, now, state)
    if row['method'] == 'override':
        review.revise(day, now)
    return status(db, now)


def check_required(db, day: str) -> None:
    """ValueError naming the required habits still open on `day`: the habits
    the user marked as needed before games, ticked or excused first."""
    left = session.required_open(db, day)
    if left:
        raise ValueError('Do these habits before gaming: ' + ', '.join(c['title'] for c in left))


def extend(db, earned_by: dict | None, now: int | None = None, skip: bool = False) -> dict:
    """Buy an hour with a finished to-do (or `{"waived": true}` when none was
    open). Refused when there is no session to extend, the cap is reached, or
    the stop time is what ends it."""
    now = _now(now)
    day = day_key_for(now)
    row = unlock_row(db, day)
    if row is None:
        raise ValueError('Games are not unlocked today')
    current = session_state(db, row, now)
    if current is None:
        raise ValueError('An override has no time limit to extend')
    if not current['canExtend']:
        if current['budgetMinutes'] >= current['capMinutes']:
            raise ValueError(f"That's the {current['capMinutes'] // 60} hours for today")
        raise ValueError(f"Your stop time ({current['stopAt']}) comes first")
    step = len(session.extensions(db, day)) + 1
    if skip:
        # The hour is the skip point's: no to-do, no exercise, and its targets hold.
        skip_id, charged = skips.spend(db, day, step, now)
        if not charged:
            # Another accept bought this same hour a moment ago.
            raise ValueError('That hour was just bought — reopen the card')
        db.execute('INSERT INTO gaming_extensions (id, day, source_kind, source_id, title, created_at)'
                   " VALUES (?,?,'waived',?,'Skip point',?)", (str(ULID()), day, skip_id, now))
        db.commit()
        return status(db, now)
    state = check_exercise(db, day, row, now)
    if earned_by.get('waived'):
        kind, ref, title = 'waived', str(ULID()), None
    else:
        kind, ref, title = earned_by['kind'], earned_by['id'], earned_by.get('title')
        if (kind, ref) in session.spent(db, day, row):
            raise ValueError('That to-do already bought time today')
    db.execute('INSERT OR IGNORE INTO gaming_extensions (id, day, source_kind, source_id, title, created_at)'
               ' VALUES (?,?,?,?,?,?)', (str(ULID()), day, kind, ref, title, now))
    db.commit()
    exercise.complete(db, day, step, now, state)
    return status(db, now)


def extend_with(db, choice: dict | None, now: int | None = None) -> dict:
    """`extend`, for a to-do named directly rather than offered on a card:
    it must have been finished since the session last grew (the unlock or
    the newest hour bought), so one finished before then cannot be saved up."""
    now = _now(now)
    day = day_key_for(now)
    row = unlock_row(db, day)
    if row is None:
        raise ValueError('Games are not unlocked today')
    if choice is None:
        if next_choices(db, day, row):
            raise ValueError('Finish one of the open to-dos first')
        return extend(db, {'waived': True}, now)
    if not session.completed_since(db, choice, paid_since(db, day, row)):
        raise ValueError('That to-do has not been finished since your last hour')
    table = {'todo': 'todos', 'chat_todo': 'chat_todos', 'habit': 'daily_tasks'}[choice['kind']]
    found = db.execute(f'SELECT title FROM {table} WHERE id=?', (choice['id'],)).fetchone()
    return extend(db, {**choice, 'title': found['title'] if found else None}, now)


def record_play(db, day: str, now: int, interval: int) -> None:
    """Add the time since the last tick that saw a game running. Capped at
    two ticks, so a gap (games closed, server down) is never counted."""
    row = unlock_row(db, day)
    if row is None:
        return
    last = row.get('last_played_at')
    delta = min(max(0, now - last), 2 * interval) if last else 0
    db.execute('UPDATE gaming_unlocks SET played_seconds = played_seconds + ?, last_played_at=? WHERE day=?',
               (delta, now, day))
    db.commit()


def earned_for(db, day: str, data: dict, now: int) -> dict:
    """What a card's to-do requirement was met with: the first offered to-do
    finished since the step was last paid for (`paid_since`) that has not
    paid already, or a waiver when the card offered none and none is open
    now. Measured from the server's own rows rather than from when the card
    was staged, so a to-do ticked off just before asking still counts.
    ValueError names what is still to do."""
    row = unlock_row(db, day)
    used = session.spent(db, day, row)
    offered = [c for c in (data.get('choices') or [])
               if isinstance(c, dict) and c.get('kind') in CHOICE_KINDS and isinstance(c.get('id'), str)]
    if not offered:
        if next_choices(db, day, row):
            raise ValueError('There are open to-dos now — ask me again for a fresh card')
        return {'waived': True}
    since = min(paid_since(db, day, row), now)
    unspent = [c for c in offered if (c['kind'], c['id']) not in used]
    hit = session.first_completed(db, unspent, since)
    if hit is None:
        titles = ', '.join(str(c.get('title') or '') for c in unspent or offered)
        if len(unspent) < len(offered) and not unspent:
            raise ValueError('That to-do already bought time today')
        raise ValueError(f'Finish one of these first: {titles}')
    return hit


GAMING_SKIPPABLE = ('unlock_gaming', 'start_gaming', 'extend_gaming')


def _paid_already(db, kind: str, day: str, data: dict, now: int) -> bool:
    """Whether the step a card buys is already paid for without a skip
    point: the required habits ticked (unlock and start), the exercise met,
    and a to-do finished (unlock and extend). Read-only: the checks the
    ordinary accept runs, with nothing written."""
    row = unlock_row(db, day)
    if kind != 'extend_gaming' and session.required_open(db, day):
        return False
    state = exercise_state(db, day, row, now)
    if state is not None and not state['met']:
        return False
    if kind == 'start_gaming':
        return True
    try:
        earned_for(db, day, data, now)
    except ValueError:
        return False
    return True


def accept_card(db, kind: str, data: dict, now: int | None = None) -> dict:
    """Accept one of the three gaming cards. Model-free, since the GPU is
    about to be handed to a game. A card left over from yesterday cannot act
    on today."""
    now = _now(now)
    day = day_key_for(now)
    if data.get('day') != day:
        raise ValueError('this card was for another day — ask me again')
    # Spending a skip point is the user's choice on the card (`data.skip`).
    # An unlock or start card on a day already unlocked buys nothing, so its
    # skip costs nothing either and the accept stays the no-op it always was.
    first = unlock_row(db, day) is None
    skip = data.get('skip') is True and kind in GAMING_SKIPPABLE and (first or kind == 'extend_gaming')
    if skip and _paid_already(db, kind, day, data, now):
        # The step is paid for as it stands (reps logged on the card, a to-do
        # done): accept it the ordinary way, so the reps count toward its
        # plan and the point stays unspent.
        skip = False
    if skip and skips.left(db, day) <= 0:
        raise ValueError(f'No skip points left this week ({skips.allowance(db, day)} a week)')
    if kind in ('unlock_gaming', 'start_gaming') and first and not skip:
        check_required(db, day)
    if kind == 'unlock_gaming':
        stop_at = session.parse_stop(data.get('stopAt'))
        earned = None if skip else earned_for(db, day, data, now)
        return lift(db, 'review', stop_at=stop_at, earned_by=earned, skip=skip, now=now)
    if kind == 'start_gaming':
        return lift(db, 'start', stop_at=data.get('stopAt'), skip=skip, now=now)
    if kind == 'extend_gaming':
        return extend(db, None if skip else earned_for(db, day, data, now), now, skip=skip)
    raise ValueError(f'Unknown gaming card {kind!r}')

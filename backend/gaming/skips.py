"""Skip points: a weekly allowance for buying a step of game time without
paying for it.

A step (the day's unlock, or an hour bought later) normally costs a finished
to-do, the exercise and, for the unlock, the required habits. Spending a skip
point on a card waives all of that for that one step. It still opens an
ordinary session: a stop time and the usual budget, unlike the override.

**The agent sets the allowance, not the user** (`set_allowance`, the chat's
`set_gaming_skip_allowance` tool), and it reads the usage of recent weeks in
every chat prompt so it can see a pattern. Two guards keep that from being a
setting with extra steps: the allowance is 0-`MAX_ALLOWANCE`, and it can be
raised by at most `MAX_RAISE` a week (a cut is never limited), so being talked
into "give me ten" is not possible in one reply. Every change is a row with
the agent's reason, and that history is what Settings shows.

Weeks run Monday to Sunday over 4am days. Everything is derived from rows
(`gaming_skips`, `gaming_skip_allowances`); nothing is stored about a week.
"""
from datetime import date, timedelta

from ulid import ULID

DEFAULT_ALLOWANCE = 3
MAX_ALLOWANCE = 7
MAX_RAISE = 1
HISTORY_WEEKS = 4


def week_of(day: str) -> str:
    """The Monday (a 4am day key) of the week holding `day`."""
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


def _rows(db) -> list[dict]:
    return [dict(r) for r in db.execute('SELECT * FROM gaming_skip_allowances ORDER BY set_at, rowid')]


def allowance(db, day: str) -> int:
    """The points the week holding `day` has: the newest change made by the
    end of that week, else `DEFAULT_ALLOWANCE`. A change applies to the week
    it was made in."""
    end = (date.fromisoformat(week_of(day)) + timedelta(days=7)).isoformat()
    value = DEFAULT_ALLOWANCE
    for r in _rows(db):
        if r['week'] < end:
            value = r['allowance']
    return value


def used(db, day: str) -> list[dict]:
    """The points spent in the week holding `day`, oldest first."""
    start = week_of(day)
    end = (date.fromisoformat(start) + timedelta(days=7)).isoformat()
    return [dict(r) for r in db.execute(
        'SELECT * FROM gaming_skips WHERE day >= ? AND day < ? ORDER BY created_at', (start, end))]


def left(db, day: str) -> int:
    return max(0, allowance(db, day) - len(used(db, day)))


def spent_on(db, day: str, step: int) -> str | None:
    """The id of the point already spent on (day, step), if one was."""
    row = db.execute('SELECT id FROM gaming_skips WHERE day=? AND step=?', (day, step)).fetchone()
    return row['id'] if row else None


def spend(db, day: str, step: int, now: int) -> tuple[str, bool]:
    """Spend a point on (day, step): `(id, True)` for a new charge, `(id,
    False)` when that step already had one, or ValueError when none is left.
    UNIQUE(day, step) (`_ensure_gaming_skip_steps`) makes it one charge per
    step however many accepts land together. Does not commit: it goes in with
    the unlock or extension it paid for."""
    existing = spent_on(db, day, step)
    if existing is not None:
        return existing, False
    if left(db, day) <= 0:
        raise ValueError(f'No skip points left this week ({allowance(db, day)} a week)')
    skip_id = str(ULID())
    cur = db.execute('INSERT OR IGNORE INTO gaming_skips (id, day, week, step, created_at) VALUES (?,?,?,?,?)',
                     (skip_id, day, week_of(day), step, now))
    if not cur.rowcount:
        return spent_on(db, day, step), False
    return skip_id, True


def set_allowance(db, day: str, value, reason, now: int) -> dict:
    """The agent's change to the allowance, from the week holding `day` on.
    Refused outside 0-`MAX_ALLOWANCE`, without a reason, or when it raises
    the allowance by more than `MAX_RAISE` above what this week started with."""
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_ALLOWANCE:
        raise ValueError(f'perWeek must be a whole number from 0 to {MAX_ALLOWANCE}')
    reason = (reason or '').strip() if isinstance(reason, str) else ''
    if len(reason) < 10:
        raise ValueError('Give the reason for the change, in a sentence')
    week = week_of(day)
    # What the week started with: the allowance as of the week before.
    before = allowance(db, (date.fromisoformat(week) - timedelta(days=1)).isoformat())
    if value > before + MAX_RAISE:
        raise ValueError(f'The allowance can go up by at most {MAX_RAISE} a week '
                         f'(it started this week at {before}); it can be lowered any time')
    db.execute('INSERT INTO gaming_skip_allowances (id, week, allowance, reason, set_at) VALUES (?,?,?,?,?)',
               (str(ULID()), week, value, reason[:500], now))
    db.commit()
    return state(db, day)


def history(db, day: str, weeks: int = HISTORY_WEEKS) -> list[dict]:
    """This week and the `weeks` before it, newest first: allowance and use."""
    start = date.fromisoformat(week_of(day))
    out = []
    for n in range(weeks + 1):
        monday = (start - timedelta(days=7 * n)).isoformat()
        out.append({'week': monday, 'allowance': allowance(db, monday), 'used': len(used(db, monday))})
    return out


def state(db, day: str) -> dict:
    """What clients and the agent are shown: this week's allowance, what is
    left, the recent weeks, and the agent's latest change and its reason."""
    rows = _rows(db)
    latest = rows[-1] if rows else None
    return {
        'week': week_of(day),
        'allowance': allowance(db, day),
        'used': len(used(db, day)),
        'left': left(db, day),
        'history': history(db, day),
        'reason': latest['reason'] if latest else None,
        'changedAt': latest['set_at'] if latest else None,
    }


def say(db, day: str) -> str:
    """One line for the chat prompt: the week's use and the weeks before."""
    s = state(db, day)
    past = ', '.join(f"{w['used']}/{w['allowance']}" for w in s['history'][1:])
    line = (f"Skip points (skip a gaming step's to-do, exercise and required habits): {s['used']} of "
            f"{s['allowance']} used this week, {s['left']} left. Earlier weeks, newest first: {past}.")
    if s['reason']:
        line += f' Your last change: "{s["reason"]}".'
    return line

"""The one writing goal across every book: words or minutes a day.

Words are the net chapter words `writing_daily_words` already counts, summed
over books. Minutes are editor time: each client sends sessions with an id it
minted and the seconds so far, so a repeated or late report changes nothing.
A streak is judged against the goal as it is now, and a day still in progress
never breaks it.
"""
import time
from datetime import date, timedelta

from backend.day_boundary import day_key_for

UNITS = ('words', 'minutes')
MAX_AMOUNT = 100_000
MAX_SESSION_SECONDS = 86_400
STREAK_LOOKBACK_DAYS = 400


class GoalRejected(ValueError):
    """A goal or session that failed validation. The message is shown to the user."""


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def read_goal(db) -> tuple[str | None, int | None]:
    row = db.execute('SELECT writing_goal_unit, writing_goal_amount FROM settings LIMIT 1').fetchone()
    if row is None or not row['writing_goal_unit'] or not row['writing_goal_amount']:
        return None, None
    return row['writing_goal_unit'], row['writing_goal_amount']


def set_goal(db, unit, amount) -> None:
    """Both None clears the goal."""
    if unit is None and amount is None:
        pass
    elif unit not in UNITS:
        raise GoalRejected('unit must be words or minutes')
    elif not _whole(amount) or not 0 < amount <= MAX_AMOUNT:
        raise GoalRejected('amount must be a positive whole number')
    now = int(time.time())
    row = db.execute('SELECT id FROM settings LIMIT 1').fetchone()
    if row is None:
        db.execute('INSERT INTO settings(id, writing_goal_unit, writing_goal_amount, created_at, updated_at)'
                   " VALUES ('default',?,?,?,?)", (unit, amount, now, now))
    else:
        db.execute('UPDATE settings SET writing_goal_unit=?, writing_goal_amount=?, updated_at=? WHERE id=?',
                   (unit, amount, now, row['id']))
    db.commit()


def record_session(db, session_id: str, seconds, started_at) -> None:
    """Seconds only ever grow for one id, and the day is the one it began on."""
    if not _whole(seconds) or not 0 <= seconds <= MAX_SESSION_SECONDS:
        raise GoalRejected('seconds must be a whole number of seconds')
    now = int(time.time())
    at = min(started_at, now) if _whole(started_at) and started_at > 0 else now
    db.execute(
        'INSERT INTO writing_sessions(id, day, seconds, updated_at) VALUES (?,?,?,?)'
        ' ON CONFLICT(id) DO UPDATE SET seconds=MAX(seconds, excluded.seconds), updated_at=excluded.updated_at',
        (session_id, day_key_for(at), seconds, now),
    )
    db.commit()


def met(unit: str | None, amount: int | None, words: int, seconds: int) -> bool:
    if not unit or not amount:
        return False
    return (words if unit == 'words' else seconds // 60) >= amount


def streak(met_days: set[str], today: str) -> int:
    day = date.fromisoformat(today)
    if today not in met_days:
        day -= timedelta(days=1)
    count = 0
    while day.isoformat() in met_days:
        count += 1
        day -= timedelta(days=1)
    return count


def state(db, days: int = 14) -> dict:
    """The goal, today, the streak, and the last `days` days oldest first."""
    unit, amount = read_goal(db)
    today = day_key_for()
    first = (date.fromisoformat(today) - timedelta(days=STREAK_LOOKBACK_DAYS)).isoformat()
    words = {r['day']: r['total'] for r in db.execute(
        'SELECT day, SUM(words) AS total FROM writing_daily_words WHERE day>=? GROUP BY day', (first,))}
    seconds = {r['day']: r['total'] for r in db.execute(
        'SELECT day, SUM(seconds) AS total FROM writing_sessions WHERE day>=? GROUP BY day', (first,))}
    met_days = {d for d in words.keys() | seconds.keys()
                if met(unit, amount, words.get(d, 0), seconds.get(d, 0))}
    recent = [(date.fromisoformat(today) - timedelta(days=n)).isoformat() for n in range(days - 1, -1, -1)]
    return {
        'unit': unit,
        'amount': amount,
        'today': today,
        'todayWords': words.get(today, 0),
        'todaySeconds': seconds.get(today, 0),
        'streak': streak(met_days, today),
        'days': [{'day': d, 'words': words.get(d, 0), 'seconds': seconds.get(d, 0), 'met': d in met_days}
                 for d in recent],
    }

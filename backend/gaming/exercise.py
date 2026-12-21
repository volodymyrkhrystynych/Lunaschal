"""The exercise asked for before each step of game time.

Every step — the unlock, and each extra hour — costs three exercises done at
home, on top of the to-do and any required habits. They are counted from the
workout log (bodyweight sets such as `squats 10`), so logging a set anywhere —
phone, web, Watch — is what ticks them off.

Three rules shape the plan, and all of it is derived from rows:

* **An assortment, never the same set twice running.** The plan for a step
  excludes whatever the previous plan (this day's earlier step, else the last
  day's) asked for, and prefers what was asked for longest ago. The pool is
  the bodyweight exercises logged at home lately, topped up from `DEFAULTS`
  only until there are enough to rotate through. Ties break on a seed of the
  day and step, so the same step is the same set however often it is read.
* **A plan is kept once shown** (`gaming_exercise_plans`, UNIQUE(day, step)),
  so the card and the check can't disagree and the next plan has something to
  avoid.
* **Targets creep up.** An exercise starts at `START_FRACTION` of what a home
  session usually holds of it, and each later time it is asked for the target
  is the last one plus `PROGRESSION` (at least a rep) — but only when that
  last plan was completed. Missing one holds the target rather than raising it.

Reps count only from sets logged since the step was last paid for
(`lock.paid_since`), told apart by the time in a set's ULID because an
exercise row is reused through a session and only remembers its latest set.
"""
import json
import random
import statistics
from datetime import date, timedelta

from ulid import ULID

from backend.lifestyle.exercises import normalize_exercise

EXERCISES = 3
HISTORY_DAYS = 90
START_FRACTION = 0.6
PROGRESSION = 0.03
MIN_TARGET = 5
# Where a bodyweight session is "at home": quick entries start unassigned.
HOME_LOCATIONS = ('lifting_home', 'unassigned')
# Starting targets for when there is no history to draw on, in canonical form.
DEFAULTS = (('squat', 20), ('push up', 10), ('sit up', 15), ('lunge', 16), ('glute bridge', 15),
            ('calf raise', 20), ('mountain climber', 20), ('burpee', 5), ('jumping jack', 30))


def enabled(db) -> bool:
    row = db.execute('SELECT gaming_exercise_enabled FROM settings WHERE id=1').fetchone()
    return bool(row['gaming_exercise_enabled']) if row else True


def label(name: str) -> str:
    return name[:1].upper() + name[1:]


def _history(db, day: str) -> dict[str, int]:
    """Canonical name -> the usual reps of it in one home session, from the
    last `HISTORY_DAYS` days of bodyweight sets."""
    start = (date.fromisoformat(day) - timedelta(days=HISTORY_DAYS)).isoformat()
    totals: dict[str, list[int]] = {}
    for r in db.execute(
            'SELECT e.name_canonical AS name, SUM(s.reps) AS reps FROM workout_exercises e'
            ' JOIN workout_sessions w ON w.id = e.session_id'
            ' JOIN workout_sets s ON s.exercise_id = e.id'
            f' WHERE w.location_type IN ({",".join("?" * len(HOME_LOCATIONS))}) AND w.date >= ? AND w.date <= ?'
            ' AND (s.weight IS NULL OR s.weight = 0) AND s.reps > 0 GROUP BY e.id',
            (*HOME_LOCATIONS, start, day)):
        name = normalize_exercise(r['name'])
        if name:
            totals.setdefault(name, []).append(int(r['reps']))
    return {name: round(statistics.median(reps)) for name, reps in totals.items()}


def pool(db, day: str) -> dict[str, int]:
    """Exercises that may be asked for, each with the target it would start at."""
    found = {name: max(MIN_TARGET, round(usual * START_FRACTION)) for name, usual in _history(db, day).items()}
    for name, target in DEFAULTS:
        if len(found) >= 2 * EXERCISES:
            break
        found.setdefault(name, target)
    return found


def _before(db, day: str, step: int) -> list[dict]:
    """Plans before (day, step), newest first."""
    rows = db.execute('SELECT * FROM gaming_exercise_plans WHERE day < ? OR (day = ? AND step < ?)'
                      ' ORDER BY day DESC, step DESC', (day, day, step)).fetchall()
    return [dict(r) for r in rows]


def _target(plans: list[dict], name: str, start: int) -> int:
    """What `name` is asked for now: the last plan's target for it, up by
    `PROGRESSION` if that plan was completed, else where it starts."""
    for plan in plans:
        for item in json.loads(plan['items']):
            if item['name'] == name:
                target = int(item['target'])
                if plan['completed_at']:
                    target += max(1, round(target * PROGRESSION))
                return target
    return start


def _build(db, day: str, step: int) -> list[dict]:
    candidates = pool(db, day)
    plans = _before(db, day, step)
    age: dict[str, int] = {}
    for position, plan in enumerate(plans):
        for item in json.loads(plan['items']):
            age.setdefault(item['name'], position)
    last = {item['name'] for item in json.loads(plans[0]['items'])} if plans else set()
    rng = random.Random(f'{day}:{step}')
    # Longest ago first (never asked for first of all), a seeded shuffle among equals.
    ranked = sorted(candidates, key=lambda n: (-age.get(n, len(plans) + 1), rng.random()))
    fresh = [n for n in ranked if n not in last]
    chosen = (fresh + [n for n in ranked if n in last])[:EXERCISES]
    return [{'name': n, 'target': _target(plans, n, candidates[n])} for n in chosen]


def plan(db, day: str, step: int, now: int) -> dict:
    """The plan for one step, made the first time it is asked for."""
    row = db.execute('SELECT * FROM gaming_exercise_plans WHERE day=? AND step=?', (day, step)).fetchone()
    if row is None:
        db.execute('INSERT OR IGNORE INTO gaming_exercise_plans (id, day, step, items, created_at)'
                   ' VALUES (?,?,?,?,?)', (str(ULID()), day, step, json.dumps(_build(db, day, step)), now))
        db.commit()
        row = db.execute('SELECT * FROM gaming_exercise_plans WHERE day=? AND step=?', (day, step)).fetchone()
    return dict(row)


def reps_since(db, name: str, since: int) -> int:
    """Reps of `name` in sets logged at or after `since`. A set cannot have
    been logged after the latest time its exercise row was touched, so the
    earlier of that and the set's own ULID time is when it happened."""
    total = 0
    for r in db.execute(
            'SELECT s.id, s.reps, COALESCE(e.logged_at, w.created_at) AS at FROM workout_sets s'
            ' JOIN workout_exercises e ON e.id = s.exercise_id'
            ' JOIN workout_sessions w ON w.id = e.session_id'
            ' WHERE e.name_canonical = ? AND s.reps > 0 AND COALESCE(e.logged_at, w.created_at) >= ?',
            (name, since)):
        happened = r['at']
        try:
            happened = min(happened, ULID.from_str(r['id']).timestamp)
        except (ValueError, TypeError):
            pass
        if happened >= since:
            total += int(r['reps'])
    return total


def progress(db, day: str, step: int, since: int, now: int) -> dict:
    """The step's exercises with what has been done toward each since `since`.
    `met` when every one has reached its target."""
    items = []
    for item in json.loads(plan(db, day, step, now)['items']):
        done = reps_since(db, item['name'], since)
        items.append({'name': item['name'], 'label': label(item['name']), 'target': item['target'],
                      'done': done, 'met': done >= item['target']})
    return {'step': step, 'items': items, 'met': all(i['met'] for i in items)}


def left(state: dict) -> str:
    """What is still to do, as the refusal says it: "Squat: 12 more, Push up: 3 more"."""
    return ', '.join(f"{i['label']}: {i['target'] - i['done']} more" for i in state['items'] if not i['met'])


def complete(db, day: str, step: int, now: int) -> None:
    """Stamp the step's plan as done, which is what lets its targets go up."""
    db.execute('UPDATE gaming_exercise_plans SET completed_at=? WHERE day=? AND step=? AND completed_at IS NULL',
               (now, day, step))
    db.commit()

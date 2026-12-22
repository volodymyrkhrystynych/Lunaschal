"""The exercise asked for before each step of game time.

Every step — the unlock, and each extra hour — costs three exercises done at
home, on top of the to-do and any required habits. They are counted from the
workout log (bodyweight sets such as `squats 10`), so logging a set anywhere —
phone, web, Watch — is what ticks them off.

Three rules shape the plan, and all of it is derived from rows:

* **An assortment, never the same set twice running.** The pool is the
  library (`library.py`: things doable at home with two 20 lb dumbbells, each
  with a diagram and form cues). The plan for a step excludes whatever the
  previous plan (this day's earlier step, else the last day's) asked for,
  prefers what was asked for longest ago, and takes at most one per muscle
  group until it has to double up. Ties break on a seed of the day and step,
  so the same step is the same set however often it is read.
* **A plan is kept once shown** (`gaming_exercise_plans`, UNIQUE(day, step)),
  so the card and the check can't disagree and the next plan has something to
  avoid.
* **Targets creep up.** An exercise starts at `START_FRACTION` of what a home
  session usually holds of it (the library's own number when there is no
  history), and each later time it is asked for the target
  is the last one plus `PROGRESSION` (at least a rep) — but only when that
  last plan was completed. Missing one holds the target rather than raising it.

Reps count only from sets logged since the step was last paid for
(`lock.paid_since`), told apart by the time in a set's ULID because an
exercise row is reused through a session and only remembers its latest set.
A logged name counts toward an exercise through `library.matches`, not
equality, because the log folds names onto what was trained before.
"""
import json
import random
import statistics
from datetime import date, timedelta

from ulid import ULID

from backend.gaming import library
from backend.lifestyle.exercises import normalize_exercise

EXERCISES = 3
HISTORY_DAYS = 90
START_FRACTION = 0.6
PROGRESSION = 0.03
# However far a sibling has moved, the others follow by at most this factor.
FAMILY_CAP = 2.0
MIN_TARGET = 5
# Where a bodyweight session is "at home": quick entries start unassigned.
HOME_LOCATIONS = ('lifting_home', 'unassigned')


def enabled(db) -> bool:
    row = db.execute('SELECT gaming_exercise_enabled FROM settings WHERE id=1').fetchone()
    return bool(row['gaming_exercise_enabled']) if row else True


def label(name: str) -> str:
    entry = library.find(name)
    return entry.label if entry else name[:1].upper() + name[1:]


def _history(db, day: str) -> dict[str, int]:
    """Library name -> the usual reps of it in one home session, from the last
    `HISTORY_DAYS` days. Any weight counts: the dumbbell moves are logged with
    one."""
    start = (date.fromisoformat(day) - timedelta(days=HISTORY_DAYS)).isoformat()
    totals: dict[str, list[int]] = {}
    for r in db.execute(
            'SELECT e.name_canonical AS name, SUM(s.reps) AS reps FROM workout_exercises e'
            ' JOIN workout_sessions w ON w.id = e.session_id'
            ' JOIN workout_sets s ON s.exercise_id = e.id'
            f' WHERE w.location_type IN ({",".join("?" * len(HOME_LOCATIONS))}) AND w.date >= ? AND w.date <= ?'
            ' AND s.reps > 0 GROUP BY e.id',
            (*HOME_LOCATIONS, start, day)):
        entry = library.best_entry(r['name'])
        if entry:
            totals.setdefault(entry.name, []).append(int(r['reps']))
    return {name: round(statistics.median(reps)) for name, reps in totals.items()}


def pool(db, day: str) -> dict[str, int]:
    """Exercises that may be asked for, each with the target it would start at:
    60% of the usual session's reps of it. One never logged starts where its
    family says it should: the library's number, scaled by how far the
    siblings that were logged sit above (or below) theirs, so someone who does
    a lot of curls is not asked for hammer curls like a beginner."""
    usual = _history(db, day)
    base = {n: max(MIN_TARGET, round(reps * START_FRACTION)) for n, reps in usual.items()}
    out = dict(base)
    for entry in library.ENTRIES:
        if entry.name in base:
            continue
        levels = [base[s.name] / s.start for s in library.siblings(entry) if s.name in base]
        out[entry.name] = (max(MIN_TARGET, round(entry.start * _scale(max(levels)))) if levels
                           else entry.start)
    return out


def _scale(ratio: float) -> float:
    return max(1 / FAMILY_CAP, min(FAMILY_CAP, ratio))


def _before(db, day: str, step: int) -> list[dict]:
    """Plans before (day, step), newest first."""
    rows = db.execute('SELECT * FROM gaming_exercise_plans WHERE day < ? OR (day = ? AND step < ?)'
                      ' ORDER BY day DESC, step DESC', (day, day, step)).fetchall()
    return [dict(r) for r in rows]


def _canon(name: str) -> str:
    """A stored item's name as the library spells it: a plan made before the
    library held 'squat' and 'lunge', which are now goblet squat and reverse lunge."""
    entry = library.find(name)
    return entry.name if entry else name


def _target(plans: list[dict], name: str, start: int | None) -> int | None:
    """What `name` is asked for now: the last plan's target for it, up by
    `PROGRESSION` if that plan was completed, else where it starts."""
    for plan in plans:
        for item in json.loads(plan['items']):
            if _canon(item['name']) == _canon(name):
                target = int(item['target'])
                if plan['completed_at']:
                    target += max(1, round(target * PROGRESSION))
                return target
    return start


def _follow(entry, base: dict[str, int], plans: list[dict]) -> float:
    """How far its siblings have been moved up from where they started, as a
    factor of at least 1: an exercise in a family follows the others up by the
    same percentage, so curls creeping from 12 to 14 pull the hammer curl along
    even though it was never asked for."""
    moved = [now / base[s.name] for s in library.siblings(entry)
             if (now := _target(plans, s.name, None)) is not None]
    return _scale(max(moved, default=1.0)) if moved and max(moved) > 1 else 1.0


def _build(db, day: str, step: int) -> list[dict]:
    candidates = pool(db, day)
    plans = _before(db, day, step)
    age: dict[str, int] = {}
    for position, plan in enumerate(plans):
        for item in json.loads(plan['items']):
            age.setdefault(_canon(item['name']), position)
    last = {_canon(item['name']) for item in json.loads(plans[0]['items'])} if plans else set()
    rng = random.Random(f'{day}:{step}')
    # Longest ago first (never asked for first of all), a seeded shuffle among equals.
    ranked = sorted(candidates, key=lambda n: (-age.get(n, len(plans) + 1), rng.random()))
    fresh = [n for n in ranked if n not in last]
    # One of each muscle group first, then whatever is next in line.
    chosen: list[str] = []
    groups: set[str] = set()
    for n in fresh:
        group = library.find(n).group
        if len(chosen) < EXERCISES and group not in groups:
            chosen.append(n)
            groups.add(group)
    for n in fresh + [n for n in ranked if n in last]:
        if len(chosen) < EXERCISES and n not in chosen:
            chosen.append(n)
    items = []
    for n in chosen:
        followed = round(candidates[n] * _follow(library.find(n), candidates, plans))
        items.append({'name': n, 'target': max(_target(plans, n, candidates[n]), followed)})
    return items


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
    entry = library.find(name)
    wanted = normalize_exercise(name)
    total = 0
    for r in db.execute(
            'SELECT e.name_canonical AS name, s.id, s.reps, COALESCE(e.logged_at, w.created_at) AS at'
            ' FROM workout_sets s'
            ' JOIN workout_exercises e ON e.id = s.exercise_id'
            ' JOIN workout_sessions w ON w.id = e.session_id'
            ' WHERE s.reps > 0 AND COALESCE(e.logged_at, w.created_at) >= ?', (since,)):
        if not (library.matches(entry, r['name']) if entry else normalize_exercise(r['name']) == wanted):
            continue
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
        entry = library.find(item['name'])
        items.append({'name': item['name'], 'label': label(item['name']), 'target': item['target'],
                      'done': done, 'met': done >= item['target'],
                      'guide': library.guide(entry.id) if entry else None})
    return {'step': step, 'items': items, 'met': all(i['met'] for i in items)}


def left(state: dict) -> str:
    """What is still to do, as the refusal says it: "Squat: 12 more, Push up: 3 more"."""
    return ', '.join(f"{i['label']}: {i['target'] - i['done']} more" for i in state['items'] if not i['met'])


def complete(db, day: str, step: int, now: int) -> None:
    """Stamp the step's plan as done, which is what lets its targets go up."""
    db.execute('UPDATE gaming_exercise_plans SET completed_at=? WHERE day=? AND step=? AND completed_at IS NULL',
               (now, day, step))
    db.commit()

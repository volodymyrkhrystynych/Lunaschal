"""Storing one captured set or activity, and taking one set back out.

`POST /workouts/entries` and the gaming card's exercise tick both write
through `store_entry`, so a set ticked off on a card lands in the workout log
exactly as if it had been typed there: grouped into the strength session
still open (a capture less than an hour old), or a new `unassigned` one.
"""
from threading import RLock

from ulid import ULID

from backend.day_boundary import day_key_for

# Grouping reads the newest session, then writes into it: two captures at once
# must not both open a session.
LOCK = RLock()


def store_entry(db, entry: dict, raw_text: str, now: int, clock: int, entry_id: str | None = None) -> str:
    """Write `entry` (as `quick_entry.parse_entry` returns it) and commit.
    `now` is when it happened, `clock` the server's time. Returns the session
    id. A strength set is stored under `entry_id` when given."""
    with LOCK:
        session = None
        if entry['kind'] == 'strength':
            session = db.execute(
                "SELECT * FROM workout_sessions WHERE capture_kind='strength' "
                'AND ended_at > ? AND ended_at <= ? ORDER BY ended_at DESC LIMIT 1',
                (now - 3600, now),
            ).fetchone()
        try:
            if session:
                sid = session['id']
                db.execute(
                    'UPDATE workout_sessions SET ended_at=?, updated_at=?, duration_minutes=?, '
                    "raw_text=COALESCE(raw_text, '') || char(10) || ? WHERE id=?",
                    (now, clock, (now - session['started_at']) // 60, raw_text, sid),
                )
            else:
                sid = entry_id if entry_id and entry['kind'] == 'outdoor' else str(ULID())
                start = now - (entry['duration'] or 0) * 60
                db.execute(
                    'INSERT INTO workout_sessions '
                    '(id,date,location_type,raw_text,parse_status,created_at,updated_at,capture_kind,started_at,ended_at,duration_minutes) '
                    "VALUES (?,?,?,?, 'done',?,?,?,?,?,?)",
                    (sid, day_key_for(start), 'outside' if entry['kind'] == 'outdoor' else 'unassigned',
                     raw_text, now, clock, entry['kind'], start, now, entry['duration']),
                )
            ex = db.execute('SELECT id FROM workout_exercises WHERE session_id=? AND name_canonical=?',
                            (sid, entry['name'])).fetchone()
            if ex:
                eid = ex['id']
                db.execute('UPDATE workout_exercises SET logged_at=? WHERE id=?', (now, eid))
            else:
                eid = str(ULID())
                db.execute('INSERT INTO workout_exercises (id,session_id,name_raw,name_canonical,position,logged_at) '
                           'VALUES (?,?,?,?,(SELECT COUNT(*) FROM workout_exercises WHERE session_id=?),?)',
                           (eid, sid, entry['raw_name'], entry['name'], sid, now))
            if entry['kind'] == 'strength':
                db.execute('INSERT INTO workout_sets (id,exercise_id,weight,reps,set_order) '
                           'VALUES (?,?,?,?,(SELECT COUNT(*) FROM workout_sets WHERE exercise_id=?))',
                           (entry_id or str(ULID()), eid, entry['weight'], entry['reps'], eid))
            db.execute('UPDATE workout_exercises SET logged_order=(SELECT COALESCE(MAX(logged_order),0)+1 '
                       'FROM workout_exercises) WHERE id=?', (eid,))
            db.commit()
        except Exception:
            db.rollback()
            raise
    return sid


def remove_set(db, set_id: str, raw_text: str | None = None) -> None:
    """Delete one strength set (no commit), then its exercise if that was its
    last set and its session if that was its last exercise, and the set's line
    from the session's readable log when `raw_text` is given. A set already
    gone is not an error."""
    with LOCK:
        hit = db.execute('SELECT s.exercise_id, e.session_id FROM workout_sets s'
                         ' JOIN workout_exercises e ON e.id = s.exercise_id WHERE s.id=?', (set_id,)).fetchone()
        if hit is None:
            return
        db.execute('DELETE FROM workout_sets WHERE id=?', (set_id,))
        if db.execute('SELECT 1 FROM workout_sets WHERE exercise_id=?', (hit['exercise_id'],)).fetchone() is None:
            db.execute('DELETE FROM workout_exercises WHERE id=?', (hit['exercise_id'],))
        sid = hit['session_id']
        if db.execute('SELECT 1 FROM workout_exercises WHERE session_id=?', (sid,)).fetchone() is None:
            db.execute("DELETE FROM workout_sessions WHERE id=? AND capture_kind='strength'", (sid,))
        elif raw_text:
            row = db.execute('SELECT raw_text FROM workout_sessions WHERE id=?', (sid,)).fetchone()
            lines = (row['raw_text'] or '').split('\n') if row else []
            if raw_text in lines:
                # The newest copy of the line: the one this set appended.
                del lines[len(lines) - 1 - lines[::-1].index(raw_text)]
                db.execute('UPDATE workout_sessions SET raw_text=? WHERE id=?', ('\n'.join(lines), sid))

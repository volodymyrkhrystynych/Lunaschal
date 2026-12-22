"""How long a to-do, chat to-do or habit takes, and whether a to-do matters.

The gaming lock offers five things to finish for its next step
(backend/gaming/session.py), smallest first, and offers only to-dos that are
worth doing — a Todos list grows odds and ends that should never buy an hour
of play. So every item gets a rough time estimate, and every Todos-list item
a yes/no on importance, judged against the user's own memory document and
goals rather than in the abstract.

Every item is also judged `time_bound`: it can't be finished at whatever
moment it is asked for ("in bed by 10"), so it can't be the price of a game.
The user's own say (`no_gaming`) wins over that and is never written here.

One `todo.assess` job per row, queued when the row is created or its words
change. The estimate is tied to the text it was made from (`assessed_text`):
a row edited while the job waited is assessed again rather than given a
verdict on words it no longer has. On `todos`, an estimate the user set
(`assessment_source = 'user'`) is never replaced; such a row is still judged
`time_bound`.
"""
import time

from backend.ai.llm import chat_json
from backend.ai.provider import is_ai_configured
from backend.ai.service import InferencePaused, Preempted
from backend.db.connection import get_db

MINUTES = (5, 10, 15, 30, 60, 120, 240)
TABLES = ('todos', 'chat_todos', 'daily_tasks')

_SYSTEM = (
    'You size up one item from a personal to-do list. Estimate how many minutes it takes to do '
    'once, picking the nearest of the allowed values; most small chores are 5–15. '
    'When asked whether it is important, answer true when doing it moves something that matters '
    'to this person forward — their goals, health, money, work, people, anything with a deadline '
    'or a cost to leaving it — and false for idle ideas, maybe-somedays and nice-to-haves. '
    'time_bound is true when it cannot be finished at whatever moment the person chooses, because it '
    'belongs to a set time or a later point of the day or night, or is only met once that time has '
    'passed: going to bed by ten, brushing teeth before bed, getting up at seven, no phone after '
    'nine, not snacking today, an appointment or a meeting. It is false for anything they could sit '
    'down and finish now, including things that merely have a deadline. '
    'Give a one-line reason.')


def _schema(with_importance: bool) -> dict:
    props = {'minutes': {'type': 'integer', 'enum': list(MINUTES)},
             'reason': {'type': 'string'},
             'time_bound': {'type': 'boolean'}}
    if with_importance:
        props['important'] = {'type': 'boolean'}
    return {'type': 'object', 'properties': props, 'required': list(props), 'additionalProperties': False}


def text_of(row) -> str:
    """The words an estimate is made from, and checked against afterwards."""
    notes = row['notes'] if 'notes' in row.keys() else None
    cue = row['cue'] if 'cue' in row.keys() else None
    return '\n'.join(p for p in ((row['title'] or '').strip(), (notes or '').strip(), (cue or '').strip()) if p)


def _read(db, table: str, row_id: str):
    if table == 'todos':
        return db.execute('SELECT id, title, notes, due, priority, done, assessed_text, assessment_source, time_bound'
                          ' FROM todos WHERE id=?', (row_id,)).fetchone()
    if table == 'chat_todos':
        return db.execute('SELECT id, title, notes, due, priority, done, assessed_text, time_bound FROM chat_todos'
                          ' WHERE id=?', (row_id,)).fetchone()
    return db.execute('SELECT id, title, cue, assessed_text, time_bound FROM daily_tasks WHERE id=?', (row_id,)).fetchone()


def _context() -> str:
    from backend.goals.service import context_text
    from backend.memory import get_memory
    parts = []
    memory = get_memory()
    if memory:
        parts.append('About this person:\n' + memory)
    goals = context_text()
    if goals:
        parts.append(goals)
    return '\n\n'.join(parts)


def _prompt(table: str, row) -> str:
    lines = [f"Item: {row['title']}"]
    keys = row.keys()
    if 'notes' in keys and row['notes']:
        lines.append(f"Notes: {row['notes']}")
    if 'cue' in keys and row['cue']:
        lines.append(f"A daily habit, done {row['cue']}.")
    elif table == 'daily_tasks':
        lines.append('A daily habit.')
    if 'due' in keys and row['due']:
        lines.append('It has a due date.')
    if 'priority' in keys and row['priority'] and row['priority'] <= 2:
        lines.append('The user marked it high priority.')
    if table == 'todos':
        lines.append('Answer minutes, important, time_bound and reason.')
    else:
        lines.append('Answer minutes, time_bound and reason.')
    context = _context()
    return (context + '\n\n' if context else '') + '\n'.join(lines)


def needs_assessment(table: str, row) -> bool:
    """Whether a row's judgement is missing or was made from other words."""
    if row['time_bound'] is None and text_of(row):
        return True
    return (row['assessed_text'] or None) != (text_of(row) or None)


def enqueue(db, table: str, row_id: str) -> None:
    """Queue the estimate for one row. Pending jobs dedupe per row, so
    queueing again costs nothing."""
    from backend.ai import jobs
    jobs.enqueue('todo.assess', f'{table}:{row_id}', None, commit=False)


def enqueue_unjudged() -> None:
    """Queue every open row never judged `time_bound`, at startup: rows from
    before the column would otherwise be offered until a gaming card had
    already listed them."""
    from backend.day_boundary import day_key_for
    db = get_db()
    for table, where, args in (('daily_tasks', '1', ()),
                               ('todos', "list='todo' AND done=0", ()),
                               ('chat_todos', 'day_key=? AND done=0', (day_key_for(),))):
        for row in db.execute(f'SELECT id FROM {table} WHERE time_bound IS NULL AND {where}', args).fetchall():
            enqueue(db, table, row['id'])
    db.commit()


def assess(target: str) -> None:
    """The `todo.assess` job. A pause or preemption propagates, so the job
    waits; any other model failure leaves the row unassessed."""
    table, _, row_id = target.partition(':')
    if table not in TABLES or not row_id or not is_ai_configured():
        return
    db = get_db()
    row = _read(db, table, row_id)
    if row is None or not needs_assessment(table, row):
        return
    text = text_of(row)
    try:
        answer = chat_json(_prompt(table, row), system=_SYSTEM, schema=_schema(table == 'todos'))
    except (InferencePaused, Preempted):
        raise
    except Exception as e:
        print(f'To-do assessment failed for {target}: {e}')
        return
    minutes = answer.get('minutes')
    if minutes not in MINUTES:
        return
    # Read again: the model call can take a while, and an edit or a hand-set
    # estimate made meanwhile wins.
    row = _read(db, table, row_id)
    if row is None or text_of(row) != text or not needs_assessment(table, row):
        return
    now = int(time.time())
    # Never NULL once judged: NULL is what gets a row asked about again.
    time_bound = int(bool(answer.get('time_bound')))
    if table == 'todos' and row['assessment_source'] == 'user':
        db.execute('UPDATE todos SET time_bound=?, assessed_text=? WHERE id=?', (time_bound, text, row_id))
    elif table == 'todos':
        important = answer.get('important')
        db.execute("UPDATE todos SET est_minutes=?, important=?, time_bound=?, assessed_text=?, assessed_at=?,"
                   " assessment_source='ai' WHERE id=? AND COALESCE(assessment_source,'') != 'user'",
                   (minutes, None if important is None else int(bool(important)), time_bound, text, now, row_id))
    else:
        db.execute(f'UPDATE {table} SET est_minutes=?, time_bound=?, assessed_text=?, assessed_at=? WHERE id=?',
                   (minutes, time_bound, text, now, row_id))
    db.commit()

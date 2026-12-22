"""Which five things a gaming card offers, and which of them pay: today's chat
to-dos and habits first, then Todos-list items judged important, quickest
first; an unimportant to-do is never offered and never pays
(backend/gaming/session.py's choices/pays, backend/ai/todo_assessment.py)."""
from datetime import datetime

import pytest
from ulid import ULID

from backend.db.connection import get_db
from backend.gaming import lock, session

NOW = int(datetime(2026, 11, 11, 18).timestamp())
DAY = '2026-11-11'


@pytest.fixture(autouse=True)
def no_push(monkeypatch):
    from backend.coach import deliver
    monkeypatch.setattr(deliver, 'push', lambda *a, **kw: {'pushed': 0, 'errors': []})


def enable():
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4], 'exercise': False})


def todo(title, *, minutes=None, important=None, due=None, created=NOW - 1000):
    tid = str(ULID())
    get_db().execute('INSERT INTO todos (id,title,done,list,due,priority,created_at,updated_at,est_minutes,'
                     "important,assessed_text,assessment_source) VALUES (?,?,0,'todo',?,3,?,?,?,?,?,?)",
                     (tid, title, due, created, created, minutes, important,
                      title if important is not None else None, 'ai' if important is not None else None))
    get_db().commit()
    return tid


def habit(title, *, minutes=None, position=1):
    hid = str(ULID())
    get_db().execute('INSERT INTO daily_tasks (id,title,position,created_at,updated_at,est_minutes,assessed_text,'
                     'time_bound) VALUES (?,?,?,?,?,?,?,?)', (hid, title, position, NOW - 9000, NOW - 9000, minutes,
                                                             title if minutes else None, 0 if minutes else None))
    get_db().commit()
    return hid


def chat_todo(title, *, minutes=None, source=None):
    cid = str(ULID())
    kind, ref = source or (None, None)
    get_db().execute('INSERT INTO chat_todos (id,day_key,title,created_at,updated_at,source_type,source_id,'
                     'est_minutes,assessed_text) VALUES (?,?,?,?,?,?,?,?,?)',
                     (cid, DAY, title, NOW - 500, NOW - 500, kind, ref, minutes, title if minutes else None))
    get_db().commit()
    return cid


def tick_habit(hid, at=NOW + 60):
    db = get_db()
    db.execute('INSERT INTO daily_task_completions (id,task_id,date,created_at) VALUES (?,?,?,?)',
               (str(ULID()), hid, DAY, at))
    db.execute("INSERT INTO task_events (id,kind,title,ref_id,created_at) VALUES (?,'daily_completed','x',?,?)",
               (str(ULID()), hid, at))
    db.commit()


def finish(tid, at=NOW + 60):
    db = get_db()
    db.execute('UPDATE todos SET done=1, completed_at=? WHERE id=?', (at, tid))
    db.execute("INSERT INTO task_events (id,kind,title,ref_id,created_at) VALUES (?,'todo_completed','x',?,?)",
               (str(ULID()), tid, at))
    db.commit()


def titles(picked):
    return [c['title'] for c in picked]


def test_chat_todos_and_habits_come_before_the_todo_list_quickest_first():
    todo('Taxes', minutes=5, important=1)
    habit('Stretch', minutes=10)
    habit('Read', minutes=30, position=2)
    chat_todo('Call mum', minutes=15)
    chat_todo('Plan the week')  # not estimated yet: after the estimated ones
    picked = session.choices(get_db(), DAY)
    assert titles(picked) == ['Stretch', 'Call mum', 'Read', 'Plan the week', 'Taxes']
    assert picked[0]['kind'] == 'habit' and picked[0]['minutes'] == 10
    assert 'minutes' not in picked[3]


def test_the_todo_list_fills_only_what_is_left_and_never_offers_unimportant_items():
    for n in range(4):
        chat_todo(f'Bar {n}', minutes=5)
    todo('Junk', minutes=5, important=0)
    todo('Big', minutes=120, important=1)
    todo('Small', minutes=15, important=1)
    todo('Unjudged')
    picked = session.choices(get_db(), DAY)
    assert titles(picked) == ['Bar 0', 'Bar 1', 'Bar 2', 'Bar 3', 'Small']
    get_db().execute('DELETE FROM chat_todos')
    assert titles(session.choices(get_db(), DAY)) == ['Small', 'Big', 'Unjudged']


def test_ticked_and_excused_habits_are_not_offered():
    db = get_db()
    done, excused = habit('Stretch'), habit('Run', position=2)
    habit('Read', position=3)
    tick_habit(done)
    db.execute("INSERT INTO day_excuses (id,day,target_kind,target_id,reason,kind,created_at)"
               " VALUES (?,?,'habit',?,'sprained ankle','external',?)", (str(ULID()), DAY, excused, NOW))
    db.commit()
    assert titles(session.choices(db, DAY)) == ['Read']


def test_a_bar_row_restating_a_habit_or_todo_is_offered_once():
    hid = habit('Stretch', minutes=10)
    tid = todo('Taxes', minutes=30, important=1)
    chat_todo('Stretch', source=('daily', hid))
    bar = chat_todo('Taxes', minutes=30, source=('todo', tid))
    picked = session.choices(get_db(), DAY)
    assert [(c['kind'], c['id']) for c in picked] == [('habit', hid), ('chat_todo', bar)]


def test_unestimated_items_are_queued_for_an_estimate():
    db = get_db()
    tid = todo('Taxes')
    habit('Stretch', minutes=10)
    session.choices(db, DAY)
    queued = {r['target_id'] for r in db.execute("SELECT target_id FROM llm_jobs WHERE kind='todo.assess'")}
    assert f'todos:{tid}' in queued
    assert not any(t.startswith('daily_tasks:') for t in queued)


def test_an_unimportant_todo_buys_nothing():
    db = get_db()
    enable()
    junk = todo('Junk', minutes=5, important=0)
    finish(junk)
    assert not session.completed_since(db, {'kind': 'todo', 'id': junk}, NOW)
    assert session.finished(db, NOW, set()) == []
    with pytest.raises(ValueError):
        lock.accept_card(db, 'unlock_gaming', {'day': DAY, 'stopAt': '23:00', 'choices': [
            {'kind': 'todo', 'id': junk, 'title': 'Junk'}]}, now=NOW + 120)


def test_a_ticked_habit_pays_for_the_unlock_and_cannot_pay_twice():
    db = get_db()
    enable()
    hid = habit('Stretch', minutes=10)
    habit('Read', position=2)
    tick_habit(hid)
    card = {'day': DAY, 'stopAt': '23:00', 'choices': lock.card_choices(db, DAY)}
    assert card['choices'][0] == {'kind': 'habit', 'id': hid, 'title': 'Stretch', 'done': True}
    state = lock.accept_card(db, 'unlock_gaming', card, now=NOW + 120)
    assert state['earnedBy']['kind'] == 'habit'
    # The tick that paid for the unlock cannot pay for an hour as well.
    with pytest.raises(ValueError):
        lock.extend_with(db, {'kind': 'habit', 'id': hid}, NOW + 180)


def test_the_settings_screen_can_buy_an_hour_with_a_habit():
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at='03:59', now=NOW)
    hid = habit('Stretch')
    tick_habit(hid, at=NOW + 60)
    state = lock.extend_with(db, {'kind': 'habit', 'id': hid}, NOW + 120)
    assert state['session']['budgetMinutes'] == 180


def test_the_chat_says_how_long_each_choice_takes():
    assert session.label({'title': 'Stretch', 'minutes': 5}) == 'Stretch (~5 m)'
    assert session.label({'title': 'Stretch'}) == 'Stretch'
    from backend.coach import tools
    note = tools.answer_note([{'kind': 'extend_gaming', 'data': {'choices': [
        {'kind': 'habit', 'id': 'h', 'title': 'Stretch', 'minutes': 5}]}}])
    assert 'Stretch (~5 m)' in note


def test_an_old_extensions_table_gains_habit_keeping_its_rows():
    from backend.db.connection import _ensure_todo_estimates
    db = get_db()
    db.execute('DROP TABLE gaming_extensions')
    db.execute("CREATE TABLE gaming_extensions (id TEXT PRIMARY KEY, day TEXT NOT NULL, source_kind TEXT NOT NULL"
               " CHECK(source_kind IN ('todo','chat_todo','waived')), source_id TEXT NOT NULL, title TEXT,"
               " created_at INTEGER NOT NULL, UNIQUE(day, source_kind, source_id))")
    db.execute("INSERT INTO gaming_extensions VALUES ('a','2026-11-10','todo','t1','Taxes',1)")
    db.commit()
    _ensure_todo_estimates(db)
    _ensure_todo_estimates(db)
    assert db.execute("SELECT title FROM gaming_extensions WHERE id='a'").fetchone()['title'] == 'Taxes'
    db.execute("INSERT INTO gaming_extensions VALUES ('b','2026-11-10','habit','h1','Stretch',1)")

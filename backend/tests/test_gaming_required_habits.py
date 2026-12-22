"""Habits marked as required before gaming (`daily_tasks.gaming_required`),
and the session end that used to be announced only once a day
(backend/gaming/lock.py, session.py, enforcer.py)."""
import json
from datetime import datetime

import pytest
from ulid import ULID

from backend.ai.chat import _gaming_lines
from backend.coach import tools
from backend.db.connection import get_db
from backend.gaming import enforcer, lock

from backend.tests.test_gaming_session import (
    CLIENT, DAY, GAME, NOW, SATURDAY, STOP, closer, enable, fake_proc, finish, play, todo,
)

SAT = '2026-11-14'


@pytest.fixture(autouse=True)
def no_push(monkeypatch):
    from backend.coach import deliver
    monkeypatch.setattr(deliver, 'push', lambda *a, **kw: {'pushed': 0, 'errors': []})


def habit(title, *, required=False, position=1):
    hid = str(ULID())
    get_db().execute('INSERT INTO daily_tasks (id,title,position,gaming_required,created_at,updated_at)'
                     ' VALUES (?,?,?,?,?,?)', (hid, title, position, int(required), NOW - 1000, NOW - 1000))
    get_db().commit()
    return hid


def tick(hid, day=DAY, at=NOW + 30):
    db = get_db()
    db.execute('INSERT INTO daily_task_completions (id,task_id,date,created_at) VALUES (?,?,?,?)',
               (str(ULID()), hid, day, at))
    db.execute("INSERT INTO task_events (id,kind,title,ref_id,task_list,created_at)"
               " VALUES (?,'daily_completed','x',?,'daily',?)", (str(ULID()), hid, at))
    db.commit()


def excuse(hid, day=DAY, kind='external'):
    get_db().execute('INSERT INTO day_excuses (id,day,target_kind,target_id,kind,reason,created_at)'
                     " VALUES (?,?,'habit',?,?,'away',?)", (str(ULID()), day, hid, kind, NOW))
    get_db().commit()


def _messages():
    return [(r['content'], json.loads(r['metadata'])) for r in get_db().execute(
        "SELECT content, metadata FROM messages WHERE role='assistant' ORDER BY created_at, id")]


# --- the habit flag ----------------------------------------------------------------

def test_the_flag_is_listed_and_set_through_the_habit_routes(client):
    hid = habit('Stretch')
    [row] = client.get('/api/tasks').json
    assert row['gamingRequired'] is False
    assert client.patch(f'/api/tasks/{hid}', json={'gamingRequired': True}).status_code == 200
    [row] = client.get('/api/tasks').json
    assert row['gamingRequired'] is True and row['title'] == 'Stretch'
    assert client.patch(f'/api/tasks/{hid}', json={'gamingRequired': 'yes'}).status_code == 400


# --- the gate ---------------------------------------------------------------------------

def test_a_workday_unlock_waits_for_every_required_habit():
    db = get_db()
    enable()
    stretch = habit('Stretch', required=True, position=1)
    read = habit('Read', required=True, position=2)
    habit('Floss', position=3)
    dishes = todo('Dishes')
    finish(dishes)
    status = lock.status(db, NOW)
    assert [c['title'] for c in status['requiredHabits']] == ['Stretch', 'Read']
    card = {'day': DAY, 'stopAt': '23:00', 'choices': lock.card_choices(db, DAY)}
    with pytest.raises(ValueError, match='Do these habits before gaming: Stretch, Read'):
        lock.accept_card(db, 'unlock_gaming', card, now=NOW + 120)
    tick(stretch)
    with pytest.raises(ValueError, match='before gaming: Read$'):
        lock.accept_card(db, 'unlock_gaming', card, now=NOW + 120)
    assert lock.locked(db, NOW + 120)
    tick(read)
    assert lock.status(db, NOW + 120)['requiredHabits'] == []
    state = lock.accept_card(db, 'unlock_gaming', card, now=NOW + 120)
    assert state['locked'] is False and state['requiredHabits'] == []


def test_a_day_off_start_waits_for_them_too():
    db = get_db()
    enable()
    stretch = habit('Stretch', required=True)
    with pytest.raises(ValueError, match='Stretch'):
        lock.accept_card(db, 'start_gaming', {'day': SAT, 'stopAt': '23:00'}, now=SATURDAY)
    tick(stretch, day=SAT, at=SATURDAY)
    assert lock.accept_card(db, 'start_gaming', {'day': SAT, 'stopAt': '23:00'}, now=SATURDAY)['method'] == 'start'


def test_an_excused_habit_is_not_required_but_an_internal_reason_is_no_excuse():
    db = get_db()
    enable()
    stretch = habit('Stretch', required=True)
    excuse(stretch, day=SAT, kind='internal')
    assert lock.status(db, SATURDAY)['requiredHabits']
    excuse(stretch, day=SAT, kind='external')
    assert lock.status(db, SATURDAY)['requiredHabits'] == []
    assert lock.accept_card(db, 'start_gaming', {'day': SAT, 'stopAt': '23:00'}, now=SATURDAY)['locked'] is False


def test_the_override_still_goes_round_them():
    db = get_db()
    enable()
    habit('Stretch', required=True)
    state = lock.lift(db, 'override', reason='friends are over tonight', now=NOW)
    assert state['locked'] is False and state['requiredHabits'] == []


def test_extending_a_running_session_does_not_ask_again():
    db = get_db()
    enable()
    stretch = habit('Stretch', required=True)
    tick(stretch)
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    get_db().execute('DELETE FROM daily_task_completions')
    get_db().commit()
    dishes = todo('Dishes')
    finish(dishes, at=NOW + 60)
    state = lock.extend_with(db, {'kind': 'todo', 'id': dishes}, now=NOW + 90)
    assert state['session']['budgetMinutes'] == 180


def test_the_card_and_the_chat_say_which_habits_are_left():
    db = get_db()
    enable()
    habit('Stretch', required=True)
    text, event = tools.end_workday({}, now=NOW)
    assert event['proposal']['data']['required'] == [{'kind': 'habit', 'id': event['proposal']['data']['required'][0]['id'],
                                                      'title': 'Stretch'}]
    assert 'Stretch' in json.loads(text)['gaming']
    _, event = tools.end_workday({}, now=SATURDAY)
    assert [c['title'] for c in event['proposal']['data']['required']] == ['Stretch']
    assert 'Stretch' in ' '.join(_gaming_lines(db, NOW))


def test_a_refused_card_names_the_habit_over_the_route(client):
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4, 5, 6], 'exercise': False})
    from backend.day_boundary import day_key_for
    from backend.tests.test_gaming_session import _card
    hid = habit('Stretch', required=True)
    url = _card('unlock_gaming', {'day': day_key_for(), 'stopAt': STOP, 'choices': []})
    r = client.post(url, json={'action': 'accept'})
    assert r.status_code == 400 and 'Stretch' in r.json['error']
    assert client.post(f'/api/tasks/{hid}/complete').status_code in (200, 201)
    r = client.post(url, json={'action': 'accept'})
    assert r.status_code == 200, r.json


# --- running out more than once -----------------------------------------------------------

def test_every_time_the_budget_runs_out_is_announced_with_a_fresh_card(tmp_path):
    """Keyed by reason alone, the second time-up closed games in silence:
    no message, no card for the next hour."""
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    first, second = todo('Dishes'), todo('Laundry')
    proc = fake_proc(tmp_path, [CLIENT, GAME])
    play(120 * 60)
    enforcer.tick(NOW, proc=proc, close=closer([]))
    finish(first, at=NOW + 10)
    lock.extend_with(db, {'kind': 'todo', 'id': first}, now=NOW + 20)
    play(180 * 60)
    enforcer.tick(NOW + 30, proc=proc, close=closer([]))
    finish(second, at=NOW + 40)
    lock.extend_with(db, {'kind': 'todo', 'id': second}, now=NOW + 50)
    play(240 * 60)
    enforcer.tick(NOW + 60, proc=proc, close=closer([]))
    ends = [m for _, m in _messages() if m['coach']['kind'] == 'gaming_session_end']
    assert [m['coach']['key'] for m in ends] == ['time:120', 'time:180', 'time:240']
    assert all(m['proposals'][0]['kind'] == 'extend_gaming' for m in ends[:2])
    # A third: nothing left on the list, so the hour is added rather than a dead end.
    assert 'proposals' not in ends[2]
    assert lock.status(db, NOW + 60)['session']['budgetMinutes'] == 300


def test_the_cap_is_said_once_and_ends_it(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    for _ in range(3):
        lock.extend(db, {'waived': True}, now=NOW)
    play(300 * 60)
    proc = fake_proc(tmp_path, [GAME])
    enforcer.tick(NOW, proc=proc, close=closer([]))
    enforcer.tick(NOW + 5, proc=proc, close=closer([]))
    ends = [c for c, m in _messages() if m['coach']['kind'] == 'gaming_session_end']
    assert len(ends) == 1 and '5 hours' in ends[0]
    assert lock.locked(db, NOW + 5)


def test_the_stop_time_is_still_said_once(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at='19:00', now=NOW)
    after = int(datetime(2026, 11, 11, 19, 1).timestamp())
    proc = fake_proc(tmp_path, [GAME])
    enforcer.tick(after, proc=proc, close=closer([]))
    enforcer.tick(after + 5, proc=proc, close=closer([]))
    assert [m['coach']['key'] for _, m in _messages()] == ['stop']


# --- the two prompts ---------------------------------------------------------------------

def test_another_hour_is_offered_at_45_and_again_at_15_minutes_left(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    todo('Dishes')
    proc = fake_proc(tmp_path, [GAME])
    play(60 * 60)  # an hour left: nothing yet
    enforcer.tick(NOW, proc=proc, close=closer([]))
    assert _messages() == []
    play(76 * 60)  # 44 left
    enforcer.tick(NOW + 5, proc=proc, close=closer([]))
    enforcer.tick(NOW + 10, proc=proc, close=closer([]))
    play(106 * 60)  # 14 left
    enforcer.tick(NOW + 15, proc=proc, close=closer([]))
    enforcer.tick(NOW + 20, proc=proc, close=closer([]))
    warnings = [(c, m) for c, m in _messages() if m['coach']['kind'] == 'gaming_warning']
    assert [m['coach']['key'] for _, m in warnings] == ['120:45', '120:15']
    assert all(m['proposals'][0]['kind'] == 'extend_gaming' for _, m in warnings)
    assert warnings[0][0].startswith('43 minutes') or warnings[0][0].startswith('44 minutes')


def test_the_prompts_start_over_for_each_hour_bought(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    proc = fake_proc(tmp_path, [GAME])
    lock.extend(db, {'waived': True}, now=NOW)  # 180
    todo('Dishes')
    play(136 * 60)  # 44 left of 180
    enforcer.tick(NOW, proc=proc, close=closer([]))
    keys = [m['coach']['key'] for _, m in _messages()]
    assert keys == ['180:45']


def test_the_stop_time_is_warned_at_both_and_only_the_last_says_save_point(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at='19:00', now=NOW)
    proc = fake_proc(tmp_path, [GAME])
    enforcer.tick(int(datetime(2026, 11, 11, 18, 16).timestamp()), proc=proc, close=closer([]))
    enforcer.tick(int(datetime(2026, 11, 11, 18, 46).timestamp()), proc=proc, close=closer([]))
    [(early, m1), (late, m2)] = _messages()
    assert m1['coach']['key'] == '120:45' and 'save point' not in early
    assert m2['coach']['key'] == '120:15' and 'save point' in late


def test_a_flip_from_the_budget_to_the_stop_time_is_not_a_second_warning(tmp_path):
    """The budget only runs during play and the stop time runs on the clock,
    so which is closer can change between ticks at the same threshold."""
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at='19:00', now=NOW)
    todo('Dishes')
    proc = fake_proc(tmp_path, [GAME])
    play(106 * 60)  # 14 left of the budget; 60 to the stop time
    enforcer.tick(NOW, proc=proc, close=closer([]))
    later = int(datetime(2026, 11, 11, 18, 50).timestamp())  # 10 to the stop time, the closer one now
    play(106 * 60)
    enforcer.tick(later, proc=proc, close=closer([]))
    assert [m['coach']['key'] for _, m in _messages()] == ['120:15']


def test_the_reply_is_told_the_required_habits_come_first():
    note = tools.answer_note([{'kind': 'unlock_gaming', 'data': {
        'rating': 3, 'open': [], 'choices': [{'kind': 'todo', 'id': 'x', 'title': 'Dishes', 'done': True}],
        'required': [{'kind': 'habit', 'id': 'h', 'title': 'Stretch'}]}}])
    assert 'Stretch' in note and 'works as it is' not in note
    note = tools.answer_note([{'kind': 'start_gaming', 'data': {
        'required': [{'kind': 'habit', 'id': 'h', 'title': 'Stretch'}]}}])
    assert 'Stretch' in note
    note = tools.answer_note([{'kind': 'unlock_gaming', 'data': {
        'rating': 3, 'open': [], 'choices': [{'kind': 'todo', 'id': 'x', 'title': 'Dishes', 'done': True}]}}])
    assert 'works as it is' in note


def test_a_refused_patch_writes_nothing(client):
    hid = habit('Stretch')
    assert client.patch(f'/api/tasks/{hid}', json={'gamingRequired': True, 'title': ''}).status_code == 400
    assert client.patch(f'/api/tasks/{hid}', json={'gamingRequired': True, 'cue': 5}).status_code == 400
    get_db().commit()
    [row] = client.get('/api/tasks').json
    assert row['gamingRequired'] is False


def test_time_up_with_nothing_open_adds_the_hour_and_says_so(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    play(120 * 60)
    enforcer.tick(NOW, proc=fake_proc(tmp_path, [GAME]), close=closer([]))
    [(content, meta)] = [(c, m) for c, m in _messages() if m['coach']['kind'] == 'gaming_session_end']
    assert 'added an hour' in content and 'proposals' not in meta
    state = lock.status(db, NOW)
    assert state['session']['budgetMinutes'] == 180 and state['locked'] is False


def test_a_pending_card_shows_the_required_habits_as_they_are_now(client):
    """The list stored when the card was staged goes stale; the chat routes
    redraw it on read, ticked ones marked done."""
    from backend.day_boundary import day_key_for
    from backend.tests.test_gaming_session import _card
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4, 5, 6], 'exercise': False})
    today = day_key_for()
    stretch = habit('Stretch', required=True, position=1)
    _card('start_gaming', {'day': today, 'stopAt': None, 'required': []})
    read = habit('Read', position=2)
    client.patch(f'/api/tasks/{read}', json={'gamingRequired': True})
    client.post(f'/api/tasks/{stretch}/complete')
    conv = get_db().execute('SELECT id FROM conversations').fetchone()['id']
    [message] = client.get(f'/api/chat/conversations/{conv}').json['messages']
    [card] = json.loads(message['metadata'])['proposals']
    assert [(c['title'], bool(c.get('done'))) for c in card['data']['required']] == [
        ('Stretch', True), ('Read', False)]
    stored = json.loads(get_db().execute('SELECT metadata FROM messages').fetchone()['metadata'])
    assert stored['proposals'][0]['data']['required'] == [], 'read-time only'

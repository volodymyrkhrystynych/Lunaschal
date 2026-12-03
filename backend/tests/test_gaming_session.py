"""The gaming session: a stop time, a play budget counted from running games,
the to-do that unlocks and the to-dos that buy more hours
(backend/gaming/session.py, lock.py's accept_card/extend, the enforcer)."""
import json
import time
from datetime import datetime

import pytest
from ulid import ULID

from backend.coach import tools
from backend.day_boundary import day_key_for
from backend.db.connection import get_db
from backend.gaming import enforcer, lock, processes, session

# Wednesday 2026-11-11 at 18:00; Saturday the 14th at 18:00.
NOW = int(datetime(2026, 11, 11, 18).timestamp())
DAY = '2026-11-11'
SATURDAY = int(datetime(2026, 11, 14, 18).timestamp())
STOP = '03:59'


@pytest.fixture(autouse=True)
def no_push(monkeypatch):
    from backend.coach import deliver
    sent = []
    monkeypatch.setattr(deliver, 'push', lambda *a, **kw: sent.append(kw) or {'pushed': 0, 'errors': []})
    return sent


def enable():
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4]})


def todo(title, *, due=None, priority=3, created=NOW - 1000):
    tid = str(ULID())
    get_db().execute('INSERT INTO todos (id,title,done,list,due,priority,created_at,updated_at)'
                     " VALUES (?,?,0,'todo',?,?,?,?)", (tid, title, due, priority, created, created))
    get_db().commit()
    return tid


def chat_todo(title, *, day=DAY, source=None):
    cid = str(ULID())
    get_db().execute('INSERT INTO chat_todos (id,day_key,title,created_at,updated_at,source_type,source_id)'
                     ' VALUES (?,?,?,?,?,?,?)',
                     (cid, day, title, NOW - 500, NOW - 500, 'todo' if source else None, source))
    get_db().commit()
    return cid


def finish(tid, at=NOW + 60):
    db = get_db()
    db.execute('UPDATE todos SET done=1, completed_at=? WHERE id=?', (at, tid))
    db.execute("INSERT INTO task_events (id,kind,title,ref_id,created_at) VALUES (?,'todo_completed','x',?,?)",
               (str(ULID()), tid, at))
    db.commit()


def play(seconds, day=DAY):
    get_db().execute('UPDATE gaming_unlocks SET played_seconds=? WHERE day=?', (seconds, day))
    get_db().commit()


def fake_proc(tmp_path, procs):
    root = tmp_path / 'proc'
    root.mkdir(parents=True)
    for pid, comm, cmdline in procs:
        d = root / str(pid)
        d.mkdir()
        (d / 'comm').write_text(comm + '\n')
        (d / 'cmdline').write_bytes('\0'.join(cmdline).encode() + b'\0')
    return root


GAME = (20, 'Hades', ['/home/u/.steam/steam/steamapps/common/Hades/Hades'])
CLIENT = (10, 'steam', ['/usr/bin/steam'])


def closer(log):
    def close(pids):
        log.append(pids)
        return pids
    return close


# --- the list of five -----------------------------------------------------------

def test_choices_are_soonest_due_then_priority_then_oldest_without_duplicates():
    db = get_db()
    late = todo('Late', due=NOW + 9000)
    soon = todo('Soon', due=NOW + 100)
    urgent = todo('Urgent', priority=1)
    old = todo('Old', created=NOW - 9000)
    todo('New', created=NOW - 10)
    chat_todo('Restates Soon', source=soon)
    bar = chat_todo('Bar only')
    picked = session.choices(db, DAY)
    assert [c['title'] for c in picked] == ['Soon', 'Late', 'Urgent', 'Old', 'Bar only']
    assert picked[0] == {'kind': 'todo', 'id': soon, 'title': 'Soon'}
    assert picked[4] == {'kind': 'chat_todo', 'id': bar, 'title': 'Bar only'}
    assert late and urgent and old


# --- unlocking ------------------------------------------------------------------

def test_the_unlock_card_needs_one_of_its_todos_finished_after_it_was_staged():
    db = get_db()
    enable()
    stretch, dishes = todo('Stretch'), todo('Dishes')
    card = {'day': DAY, 'stopAt': '23:00', 'stagedAt': NOW, 'choices': lock.status(db, NOW)['choices']}
    assert {c['id'] for c in card['choices']} == {stretch, dishes}
    with pytest.raises(ValueError, match='Finish one of these first'):
        lock.accept_card(db, 'unlock_gaming', card, now=NOW + 120)
    assert lock.locked(db, NOW + 120)
    finish(dishes, at=NOW + 60)
    state = lock.accept_card(db, 'unlock_gaming', card, now=NOW + 120)
    assert state['locked'] is False and state['method'] == 'review'
    assert state['earnedBy'] == {'kind': 'todo', 'id': dishes, 'title': 'Dishes'}
    assert state['session']['stopAt'] == '23:00' and state['session']['budgetMinutes'] == 120


def test_a_todo_finished_earlier_today_pays_for_the_unlock_and_is_listed_ticked():
    db = get_db()
    enable()
    stretch, dishes = todo('Stretch'), todo('Dishes')
    finish(stretch, at=NOW - 60)
    choices = lock.card_choices(db, DAY)
    assert choices[0] == {'kind': 'todo', 'id': stretch, 'title': 'Stretch', 'done': True}
    assert [c['id'] for c in choices] == [stretch, dishes]
    card = {'day': DAY, 'stopAt': '23:00', 'stagedAt': NOW, 'choices': choices}
    state = lock.accept_card(db, 'unlock_gaming', card, now=NOW + 120)
    assert state['locked'] is False and state['earnedBy']['id'] == stretch


def test_a_todo_finished_yesterday_does_not_count():
    db = get_db()
    enable()
    stretch = todo('Stretch')
    finish(stretch, at=NOW - 24 * 3600)
    assert lock.card_choices(db, DAY) == []
    card = {'day': DAY, 'stopAt': '23:00', 'stagedAt': float(NOW),
            'choices': [{'kind': 'todo', 'id': stretch, 'title': 'Stretch'}]}
    with pytest.raises(ValueError, match='Finish one of these first'):
        lock.accept_card(db, 'unlock_gaming', card, now=NOW + 120)


def test_a_todo_ticked_off_before_asking_for_another_hour_pays_for_it():
    """The reported bug: tick a to-do, then ask. The to-do was no longer open,
    so no card listed it, and the card only counted what came after it."""
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    dishes, stretch = todo('Dishes'), todo('Stretch')
    finish(dishes, at=NOW + 600)
    _, event = tools.end_workday({}, now=NOW + 630)
    data = event['proposal']['data']
    assert event['proposal']['kind'] == 'extend_gaming'
    assert data['choices'] == [{'kind': 'todo', 'id': dishes, 'title': 'Dishes', 'done': True},
                               {'kind': 'todo', 'id': stretch, 'title': 'Stretch'}]
    note = tools.answer_note([event['proposal']])
    assert 'already finished Dishes' in note and 'tap Another hour now' in note
    state = lock.accept_card(db, 'extend_gaming', data, now=NOW + 660)
    assert state['session']['budgetMinutes'] == 180
    # It paid once: the next card no longer lists it as done.
    assert all(not c.get('done') for c in lock.card_choices(db, DAY, lock.unlock_row(db, DAY)))


def test_a_todo_finished_before_the_last_hour_was_bought_cannot_be_saved_up():
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    dishes, stretch = todo('Dishes'), todo('Stretch')
    finish(dishes, at=NOW + 60)
    finish(stretch, at=NOW + 70)
    lock.extend_with(db, {'kind': 'todo', 'id': dishes}, now=NOW + 100)
    assert lock.card_choices(db, DAY, lock.unlock_row(db, DAY)) == []
    card = {'day': DAY, 'stagedAt': NOW + 200, 'choices': [{'kind': 'todo', 'id': stretch, 'title': 'Stretch'}]}
    with pytest.raises(ValueError, match='Finish one of these first'):
        lock.accept_card(db, 'extend_gaming', card, now=NOW + 300)


def test_a_card_offering_a_todo_that_already_paid_moves_on_to_the_next_one():
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    dishes, stretch = todo('Dishes'), todo('Stretch')
    finish(dishes, at=NOW + 60)
    card = {'day': DAY, 'stagedAt': NOW + 90, 'choices': lock.card_choices(db, DAY, lock.unlock_row(db, DAY))}
    lock.accept_card(db, 'extend_gaming', card, now=NOW + 100)
    finish(stretch, at=NOW + 110)
    # An older copy of the card, still pending, lists Dishes (spent) then Stretch.
    card['choices'].append({'kind': 'todo', 'id': stretch, 'title': 'Stretch'})
    state = lock.accept_card(db, 'extend_gaming', card, now=NOW + 120)
    assert state['session']['budgetMinutes'] == 240


def test_no_open_todos_waives_the_requirement_but_an_emptied_card_does_not():
    db = get_db()
    enable()
    card = {'day': DAY, 'stopAt': '23:00', 'stagedAt': NOW, 'choices': []}
    todo('Stretch')
    with pytest.raises(ValueError, match='open to-dos now'):
        lock.accept_card(db, 'unlock_gaming', card, now=NOW)
    get_db().execute('DELETE FROM todos')
    state = lock.accept_card(db, 'unlock_gaming', card, now=NOW)
    assert state['earnedBy'] == {'waived': True}


@pytest.mark.parametrize('stop, ok', [(None, False), ('late', False), ('17:00', False),
                                      ('18:30', True), ('01:30', True)])
def test_the_stop_time_is_required_and_still_ahead(stop, ok):
    db = get_db()
    enable()
    card = {'day': DAY, 'stopAt': stop, 'stagedAt': NOW, 'choices': []}
    if ok:
        assert lock.accept_card(db, 'unlock_gaming', card, now=NOW)['locked'] is False
    else:
        with pytest.raises(ValueError):
            lock.accept_card(db, 'unlock_gaming', card, now=NOW)


def test_after_midnight_belongs_to_the_same_4am_day():
    assert session.stop_moment(DAY, '01:30') == int(datetime(2026, 11, 12, 1, 30).timestamp())
    assert session.stop_moment(DAY, '23:00') == int(datetime(2026, 11, 11, 23).timestamp())


def test_a_day_off_starts_with_a_stop_time_and_no_todo():
    db = get_db()
    enable()
    todo('Stretch')
    state = lock.accept_card(db, 'start_gaming', {'day': '2026-11-14', 'stopAt': '23:00'}, now=SATURDAY)
    assert state['method'] == 'start' and state['earnedBy'] is None


# --- the budget -------------------------------------------------------------------

def test_play_time_ends_the_session_and_relocks():
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at='23:00', now=NOW)
    play(119 * 60)
    assert lock.locked(db, NOW) is False
    assert lock.status(db, NOW)['session']['remainingMinutes'] == 1
    play(120 * 60)
    state = lock.status(db, NOW)
    assert state['locked'] is True and state['session']['overReason'] == 'time'


def test_the_stop_time_ends_the_session_whatever_is_left():
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at='19:00', now=NOW)
    current = lock.status(db, NOW)['session']
    assert current['limitedBy'] == 'stop' and current['canExtend'] is False
    with pytest.raises(ValueError, match='stop time'):
        lock.extend(db, {'waived': True}, NOW)
    assert lock.locked(db, int(datetime(2026, 11, 11, 19).timestamp()))


def test_a_workday_caps_at_five_hours():
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    for _ in range(3):
        lock.extend(db, {'waived': True}, NOW)
    assert lock.status(db, NOW)['session']['budgetMinutes'] == 300
    with pytest.raises(ValueError, match='5 hours'):
        lock.extend(db, {'waived': True}, NOW)


def test_a_day_off_can_be_bought_up_to_ten_hours():
    db = get_db()
    enable()
    lock.lift(db, 'start', stop_at=STOP, now=SATURDAY)
    for _ in range(8):
        lock.extend(db, {'waived': True}, SATURDAY)
    assert lock.status(db, SATURDAY)['session']['budgetMinutes'] == 600
    with pytest.raises(ValueError, match='10 hours'):
        lock.extend(db, {'waived': True}, SATURDAY)


def test_a_todo_buys_one_hour_once():
    db = get_db()
    enable()
    dishes = todo('Dishes')
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    finish(dishes, at=NOW + 60)
    card = {'day': DAY, 'stagedAt': NOW, 'choices': [{'kind': 'todo', 'id': dishes, 'title': 'Dishes'}]}
    assert lock.accept_card(db, 'extend_gaming', card, now=NOW + 120)['session']['budgetMinutes'] == 180
    with pytest.raises(ValueError, match='already bought'):
        lock.accept_card(db, 'extend_gaming', card, now=NOW + 180)


def test_the_unlocking_todo_is_not_offered_again():
    db = get_db()
    enable()
    dishes, stretch = todo('Dishes'), todo('Stretch')
    finish(dishes, at=NOW + 60)
    # A repeating to-do comes straight back open; it still bought its step.
    get_db().execute('UPDATE todos SET done=0 WHERE id=?', (dishes,))
    lock.accept_card(db, 'unlock_gaming', {'day': DAY, 'stopAt': STOP, 'stagedAt': NOW, 'choices': [
        {'kind': 'todo', 'id': dishes, 'title': 'Dishes'}]}, now=NOW + 120)
    assert [c['id'] for c in lock.status(db, NOW + 120)['choices']] == [stretch]


def test_an_override_is_unlimited():
    db = get_db()
    enable()
    lock.lift(db, 'override', reason='Friends online for a raid', now=NOW)
    play(20 * 3600)
    state = lock.status(db, NOW)
    assert state['locked'] is False and state['session'] is None
    with pytest.raises(ValueError):
        lock.extend(db, {'waived': True}, NOW)


# --- the enforcer --------------------------------------------------------------------

def test_only_a_running_game_spends_play_time(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    idle = fake_proc(tmp_path / 'a', [CLIENT])
    for t in range(0, 30, 5):
        assert enforcer.tick(NOW + t, proc=idle, close=closer([])) == []
    assert lock.unlock_row(db, DAY)['played_seconds'] == 0
    gaming = fake_proc(tmp_path / 'b', [CLIENT, GAME])
    for t in range(0, 30, 5):
        enforcer.tick(NOW + 100 + t, proc=gaming, close=closer([]))
    assert lock.unlock_row(db, DAY)['played_seconds'] == 25
    # A gap (games closed, server down) counts as at most two ticks.
    enforcer.tick(NOW + 5000, proc=gaming, close=closer([]))
    assert lock.unlock_row(db, DAY)['played_seconds'] == 35


def test_playing(tmp_path):
    pats = lock.DEFAULT_PATTERNS
    assert not processes.playing(pats, proc=fake_proc(tmp_path / 'a', [CLIENT]))
    assert processes.playing(pats, proc=fake_proc(tmp_path / 'b', [GAME]))
    wine = [(30, 'Battle.net.exe', ['C:\\Battle.net\\Battle.net.exe']), (31, 'wineserver', ['wineserver']),
            (32, 'explorer.exe', ['C:\\windows\\explorer.exe'])]
    assert not processes.playing(pats, proc=fake_proc(tmp_path / 'c', wine))
    game = wine + [(33, 'Diablo IV.exe', ['C:\\Games\\Diablo IV\\Diablo IV.exe'])]
    assert processes.playing(pats, proc=fake_proc(tmp_path / 'd', game))


def _messages():
    return [(r['content'], json.loads(r['metadata'] or '{}'))
            for r in get_db().execute("SELECT content, metadata FROM messages WHERE role='assistant' ORDER BY id")]


def test_ten_minutes_left_warns_once_with_an_extend_card(tmp_path, no_push):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    dishes = todo('Dishes')
    play(111 * 60)
    proc = fake_proc(tmp_path, [GAME])
    enforcer.tick(NOW, proc=proc, close=closer([]))
    enforcer.tick(NOW + 5, proc=proc, close=closer([]))
    [(content, meta)] = _messages()
    assert 'Dishes' in content and meta['coach']['kind'] == 'gaming_warning'
    [card] = meta['proposals']
    assert card['kind'] == 'extend_gaming' and card['status'] == 'pending'
    assert card['data']['choices'] == [{'kind': 'todo', 'id': dishes, 'title': 'Dishes'}]
    assert len(no_push) == 1


def test_the_warning_says_when_a_finished_todo_already_pays(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    dishes = todo('Dishes')
    todo('Stretch')
    finish(dishes, at=NOW + 1)
    play(111 * 60)
    proc = fake_proc(tmp_path, [GAME])
    enforcer.tick(NOW + 2, proc=proc, close=closer([]))
    enforcer.tick(NOW + 7, proc=proc, close=closer([]))
    [(content, meta)] = _messages()
    assert 'Dishes is already done' in content
    assert meta['proposals'][0]['data']['choices'][0]['done'] is True


def test_with_no_todos_left_the_warning_adds_the_hour(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    play(111 * 60)
    enforcer.tick(NOW, proc=fake_proc(tmp_path, [GAME]), close=closer([]))
    assert lock.status(db, NOW)['session']['budgetMinutes'] == 180
    [(content, meta)] = _messages()
    assert 'added an hour' in content and 'proposals' not in meta


def test_time_up_closes_games_and_says_so_once(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    todo('Dishes')
    play(120 * 60)
    closed = []
    proc = fake_proc(tmp_path, [CLIENT, GAME])
    assert enforcer.tick(NOW, proc=proc, close=closer(closed))
    enforcer.tick(NOW + 5, proc=proc, close=closer(closed))
    assert len(closed) == 2
    ends = [(c, m) for c, m in _messages() if m['coach']['kind'] == 'gaming_session_end']
    assert len(ends) == 1 and "time's up" in ends[0][0]
    assert ends[0][1]['proposals'][0]['kind'] == 'extend_gaming'


def test_the_stop_time_closes_games(tmp_path):
    db = get_db()
    enable()
    lock.lift(db, 'review', stop_at='19:00', now=NOW)
    closed = []
    after = int(datetime(2026, 11, 11, 19, 1).timestamp())
    assert enforcer.tick(after, proc=fake_proc(tmp_path, [GAME]), close=closer(closed))
    [(content, meta)] = _messages()
    assert '19:00' in content and 'proposals' not in meta


def test_a_day_off_lock_message_asks_to_start_a_session(tmp_path):
    enable()
    enforcer.tick(SATURDAY, proc=fake_proc(tmp_path, [CLIENT]), close=closer([]))
    [(content, _)] = _messages()
    assert 'start a session' in content


# --- the chat tool ---------------------------------------------------------------------

def test_end_workday_stages_the_card_that_fits_the_day():
    db = get_db()
    enable()
    dishes = todo('Dishes')
    _, event = tools.end_workday({}, now=SATURDAY)
    assert event['proposal']['kind'] == 'start_gaming' and event['proposal']['data']['stopAt'] is None
    _, event = tools.end_workday({}, now=NOW)
    data = event['proposal']['data']
    assert event['proposal']['kind'] == 'unlock_gaming'
    assert data['choices'] == [{'kind': 'todo', 'id': dishes, 'title': 'Dishes'}] and data['stagedAt'] == NOW
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    _, event = tools.end_workday({}, now=NOW)
    assert event['proposal']['kind'] == 'extend_gaming'
    get_db().execute('DELETE FROM todos')
    text, event = tools.end_workday({}, now=NOW)
    assert 'proposal' not in event and 'added outright' in json.loads(text)['gaming']


def test_answer_note_quotes_the_todos_and_the_stop_time():
    note = tools.answer_note([{'kind': 'unlock_gaming', 'data': {
        'rating': 3, 'open': [], 'choices': [{'kind': 'todo', 'id': 'x', 'title': 'Dishes'}]}}])
    assert 'Dishes' in note and 'stop playing' in note
    note = tools.answer_note([{'kind': 'extend_gaming', 'data': {'choices': [{'title': 'Dishes'}]}}])
    assert 'Another hour' in note and 'Dishes' in note


# --- routes ------------------------------------------------------------------------------

def _card(kind, data):
    db = get_db()
    conv, msg, pid = str(ULID()), str(ULID()), str(ULID())
    db.execute('INSERT INTO conversations (id,title,created_at,updated_at) VALUES (?,?,?,?)', (conv, 'x', NOW, NOW))
    db.execute("INSERT INTO messages (id,conversation_id,role,content,metadata,created_at) VALUES (?,?,'assistant','',?,?)",
               (msg, conv, json.dumps({'proposals': [{'id': pid, 'status': 'pending', 'kind': kind, 'data': data}]}),
                NOW))
    db.commit()
    return f'/api/chat/proposals/{msg}/{pid}'


def test_a_refused_card_stays_pending_and_says_what_to_do(client):
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4, 5, 6]})
    dishes = todo('Dishes')
    url = _card('unlock_gaming', {'day': day_key_for(), 'stopAt': STOP, 'stagedAt': NOW - 10 ** 6,
                                  'choices': [{'kind': 'todo', 'id': dishes, 'title': 'Dishes'}]})
    r = client.post(url, json={'action': 'accept'})
    assert r.status_code == 400 and 'Dishes' in r.json['error']
    assert client.patch(f'/api/tasks/todos/{dishes}', json={'done': True}).status_code == 200
    r = client.post(url, json={'action': 'accept'})
    assert r.status_code == 200, r.json
    assert r.json['proposal']['result']['stopAt'] == STOP


def test_extend_route(client, monkeypatch):
    # The route reads the real clock. Pinned to NOW (18:00), because between
    # 03:00 and 04:00 the 03:59 stop is under an hour away and `extend`
    # rightly refuses ("Your stop time comes first").
    real, start = time.time, time.time()
    monkeypatch.setattr(time, 'time', lambda: NOW + (real() - start))
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4, 5, 6]})
    assert client.post('/api/gaming/extend', json={}).status_code == 400
    lock.lift(get_db(), 'review', stop_at=STOP)
    dishes = todo('Dishes')
    assert client.post('/api/gaming/extend', json={}).status_code == 400  # a to-do is open
    assert client.post('/api/gaming/extend', json={'kind': 'todo', 'id': dishes}).status_code == 400
    client.patch(f'/api/tasks/todos/{dishes}', json={'done': True})
    r = client.post('/api/gaming/extend', json={'kind': 'todo', 'id': dishes})
    assert r.status_code == 200 and r.json['session']['budgetMinutes'] == 180
    assert client.post('/api/gaming/extend', json={}).json['session']['budgetMinutes'] == 240


# --- migration ----------------------------------------------------------------------------

def test_an_old_table_is_rebuilt_keeping_its_rows():
    from backend.db.connection import _ensure_gaming_session
    db = get_db()
    db.execute('DROP TABLE gaming_unlocks')
    db.execute("CREATE TABLE gaming_unlocks (id TEXT PRIMARY KEY, day TEXT NOT NULL UNIQUE,"
               " method TEXT NOT NULL CHECK(method IN ('review','override')), reason TEXT,"
               " rating_at_unlock INTEGER, work_end TEXT, unlocked_at INTEGER NOT NULL)")
    db.execute("INSERT INTO gaming_unlocks VALUES ('a','2026-11-10','review',NULL,4,'17:00',1)")
    db.commit()
    _ensure_gaming_session(db)
    _ensure_gaming_session(db)
    row = lock.unlock_row(db, '2026-11-10')
    assert row['rating_at_unlock'] == 4 and row['played_seconds'] == 0 and row['stop_at'] is None
    db.execute("INSERT INTO gaming_unlocks (id,day,method,unlocked_at) VALUES ('b','2026-11-14','start',1)")

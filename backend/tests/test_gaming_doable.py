"""Things that can't be finished on demand ("in bed by ten") never buy game
time (backend/gaming/session.py's excluded, backend/ai/todo_assessment.py)."""
import time

import pytest

from backend.ai import todo_assessment
from backend.day_boundary import day_key_for
from backend.db.connection import get_db
from backend.gaming import session


@pytest.fixture(autouse=True)
def judge(monkeypatch):
    """The model: anything mentioning "bed" is time-bound."""
    monkeypatch.setattr(todo_assessment, 'is_ai_configured', lambda: True)

    def answer(prompt, **kw):
        item = prompt[prompt.index('Item: '):]
        return {'minutes': 5, 'important': True, 'reason': 'r', 'time_bound': 'bed' in item}

    monkeypatch.setattr(todo_assessment, 'chat_json', answer)


def _habit(client, title):
    hid = client.post('/api/tasks', json={'title': title}).get_json()['id']
    todo_assessment.assess(f'daily_tasks:{hid}')
    return hid


def _todo(client, title):
    tid = client.post('/api/tasks/todos', json={'title': title}).get_json()['id']
    todo_assessment.assess(f'todos:{tid}')
    return tid


def _offered(client):
    return {c['title'] for c in session.choices(get_db(), day_key_for())}


def test_time_bound_habits_and_todos_are_not_offered(client):
    _habit(client, 'In bed by ten')
    _habit(client, 'Stretch')
    _todo(client, 'Make the bed time call')
    _todo(client, 'Water plants')
    assert _offered(client) == {'Stretch', 'Water plants'}


def test_ticking_one_never_pays(client):
    hid = _habit(client, 'In bed by ten')
    tid = _todo(client, 'Before bed: floss')
    since = int(time.time()) - 10
    client.post(f'/api/tasks/{hid}/complete')
    client.patch(f'/api/tasks/todos/{tid}', json={'done': True})
    db = get_db()
    assert not session.completed_since(db, {'kind': 'habit', 'id': hid}, since)
    assert not session.completed_since(db, {'kind': 'todo', 'id': tid}, since)
    assert session.finished(db, since, set()) == []


def test_the_users_say_wins_both_ways_and_null_hands_it_back(client):
    bed = _habit(client, 'In bed by ten')
    walk = _habit(client, 'Walk')
    assert client.patch(f'/api/tasks/{bed}', json={'noGaming': False}).status_code == 200
    assert client.patch(f'/api/tasks/{walk}', json={'noGaming': True}).status_code == 200
    assert _offered(client) == {'In bed by ten'}
    assert {t['title']: t['noGaming'] for t in client.get('/api/tasks').get_json()} == {
        'In bed by ten': False, 'Walk': True}
    client.patch(f'/api/tasks/{bed}', json={'noGaming': None})
    assert _offered(client) == set()
    assert client.patch(f'/api/tasks/{bed}', json={'noGaming': 'yes'}).status_code == 400


def test_todo_toggle(client):
    tid = _todo(client, 'Water plants')
    assert client.patch(f'/api/tasks/todos/{tid}', json={'noGaming': True}).status_code == 200
    assert client.get('/api/tasks/todos').get_json()[0]['noGaming'] is True
    assert _offered(client) == set()
    assert client.patch(f'/api/tasks/todos/{tid}', json={'noGaming': 1}).status_code == 400


def test_a_bar_row_goes_by_the_todo_it_restates(client):
    tid = _todo(client, 'Water plants')
    db = get_db()
    db.execute("INSERT INTO chat_todos (id, day_key, title, source_type, source_id, created_at, updated_at)"
               " VALUES ('bar', ?, 'Water plants', 'todo', ?, 1, 1)", (day_key_for(), tid))
    db.commit()
    assert _offered(client) == {'Water plants'}
    client.patch(f'/api/tasks/todos/{tid}', json={'noGaming': True})
    assert _offered(client) == set()


def test_a_cue_counts_and_a_changed_one_is_judged_again(client):
    hid = _habit(client, 'Brush teeth')
    assert _offered(client) == {'Brush teeth'}
    client.patch(f'/api/tasks/{hid}', json={'cue': 'before bed'})
    db = get_db()
    row = todo_assessment._read(db, 'daily_tasks', hid)
    assert todo_assessment.needs_assessment('daily_tasks', row)


def test_a_hand_set_estimate_is_kept_while_time_bound_is_judged(client):
    tid = client.post('/api/tasks/todos', json={'title': 'In bed early'}).get_json()['id']
    client.patch(f'/api/tasks/todos/{tid}', json={'estMinutes': 45, 'important': False})
    todo_assessment.assess(f'todos:{tid}')
    row = get_db().execute('SELECT * FROM todos WHERE id=?', (tid,)).fetchone()
    assert (row['est_minutes'], row['important'], row['assessment_source'], row['time_bound']) == (45, 0, 'user', 1)


def test_startup_queues_rows_never_judged(client):
    hid = client.post('/api/tasks', json={'title': 'Stretch'}).get_json()['id']
    db = get_db()
    db.execute('DELETE FROM llm_jobs')
    db.execute("UPDATE daily_tasks SET assessed_text='Stretch', est_minutes=5 WHERE id=?", (hid,))
    db.commit()
    todo_assessment.enqueue_unjudged()
    assert [r['kind'] for r in db.execute('SELECT kind FROM llm_jobs')] == ['todo.assess']

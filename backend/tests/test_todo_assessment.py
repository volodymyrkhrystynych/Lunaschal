"""Estimating to-dos, chat to-dos and habits (backend/ai/todo_assessment.py):
when the job is queued, what it writes, and that an edit made meanwhile or an
estimate set by hand always wins. The model is mocked."""
import pytest

from backend.ai import todo_assessment
from backend.db.connection import get_db


@pytest.fixture
def model(monkeypatch):
    calls = []
    answer = {'minutes': 15, 'important': True, 'reason': 'has a deadline'}
    monkeypatch.setattr(todo_assessment, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(todo_assessment, 'chat_json', lambda prompt, **kw: calls.append((prompt, kw)) or dict(answer))
    return calls, answer


def queued():
    return {r['target_id'] for r in get_db().execute(
        "SELECT target_id FROM llm_jobs WHERE kind='todo.assess' AND status='pending'")}


def row(todo_id):
    return dict(get_db().execute('SELECT * FROM todos WHERE id=?', (todo_id,)).fetchone())


def test_creating_and_renaming_queue_an_estimate(client):
    tid = client.post('/api/tasks/todos', json={'title': 'File taxes'}).json['id']
    assert f'todos:{tid}' in queued()
    get_db().execute("DELETE FROM llm_jobs")
    get_db().commit()
    client.patch(f'/api/tasks/todos/{tid}', json={'priority': 2})
    assert queued() == set()
    client.patch(f'/api/tasks/todos/{tid}', json={'title': 'File taxes by Friday'})
    assert f'todos:{tid}' in queued()
    hid = client.post('/api/tasks', json={'title': 'Stretch'}).json['id']
    assert f'daily_tasks:{hid}' in queued()


def test_the_estimate_is_written_against_the_words_it_was_made_from(client, model):
    calls, _ = model
    tid = client.post('/api/tasks/todos', json={'title': 'File taxes', 'notes': 'before Friday'}).json['id']
    todo_assessment.assess(f'todos:{tid}')
    r = row(tid)
    assert (r['est_minutes'], r['important'], r['assessment_source']) == (15, 1, 'ai')
    assert r['assessed_text'] == 'File taxes\nbefore Friday'
    schema = calls[0][1]['schema']
    assert schema['properties']['minutes']['enum'] == list(todo_assessment.MINUTES)
    # Already assessed for these words: no second model call.
    todo_assessment.assess(f'todos:{tid}')
    assert len(calls) == 1


def test_an_edit_made_while_the_model_ran_wins(client, monkeypatch):
    tid = client.post('/api/tasks/todos', json={'title': 'File taxes'}).json['id']
    monkeypatch.setattr(todo_assessment, 'is_ai_configured', lambda: True)

    def slow(prompt, **kw):
        get_db().execute("UPDATE todos SET title='Buy milk' WHERE id=?", (tid,))
        get_db().commit()
        return {'minutes': 120, 'important': True, 'reason': 'x'}
    monkeypatch.setattr(todo_assessment, 'chat_json', slow)
    todo_assessment.assess(f'todos:{tid}')
    assert row(tid)['est_minutes'] is None


def test_an_estimate_set_by_hand_is_never_replaced(client, model):
    calls, _ = model
    tid = client.post('/api/tasks/todos', json={'title': 'Clean garage'}).json['id']
    r = client.patch(f'/api/tasks/todos/{tid}', json={'estMinutes': 60, 'important': False})
    assert r.status_code == 200
    # One call, only to judge `time_bound`; the hand-set numbers stay.
    todo_assessment.assess(f'todos:{tid}')
    assert len(calls) == 1
    got = client.get('/api/tasks/todos').json
    item = next(t for t in got if t['id'] == tid)
    assert (item['estMinutes'], item['important'], item['assessmentSource']) == (60, 0, 'user')
    # Renaming a hand-sized to-do keeps the hand-set estimate.
    get_db().execute("DELETE FROM llm_jobs")
    get_db().commit()
    client.patch(f'/api/tasks/todos/{tid}', json={'title': 'Clean the garage'})
    assert f'todos:{tid}' in queued()
    todo_assessment.assess(f'todos:{tid}')
    assert row(tid)['est_minutes'] == 60 and len(calls) == 2
    # Handing it back lets the assistant size it again.
    client.patch(f'/api/tasks/todos/{tid}', json={'reassess': True})
    todo_assessment.assess(f'todos:{tid}')
    assert row(tid)['assessment_source'] == 'ai' and row(tid)['est_minutes'] == 15


def test_bad_hand_set_values_are_refused(client):
    tid = client.post('/api/tasks/todos', json={'title': 'Clean garage'}).json['id']
    assert client.patch(f'/api/tasks/todos/{tid}', json={'estMinutes': 'soon'}).status_code == 400
    assert client.patch(f'/api/tasks/todos/{tid}', json={'estMinutes': 0}).status_code == 400
    assert client.patch(f'/api/tasks/todos/{tid}', json={'important': 'yes'}).status_code == 400


def test_habits_and_chat_todos_get_minutes_only(client, model):
    calls, _ = model
    hid = client.post('/api/tasks', json={'title': 'Stretch'}).json['id']
    todo_assessment.assess(f'daily_tasks:{hid}')
    assert get_db().execute('SELECT est_minutes FROM daily_tasks WHERE id=?', (hid,)).fetchone()[0] == 15
    assert 'important' not in calls[-1][1]['schema']['properties']


def test_a_model_answer_outside_the_steps_is_dropped(client, model):
    _, answer = model
    answer['minutes'] = 7
    tid = client.post('/api/tasks/todos', json={'title': 'File taxes'}).json['id']
    todo_assessment.assess(f'todos:{tid}')
    assert row(tid)['est_minutes'] is None

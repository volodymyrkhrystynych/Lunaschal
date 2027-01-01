import io

import pytest

from backend.db.connection import get_db
from backend.writing import chapters, goal, photos

ULID_A = '01J00000000000000000000001'
ULID_B = '01J00000000000000000000002'


@pytest.fixture(autouse=True)
def writing_root(tmp_path, monkeypatch):
    monkeypatch.setenv('WRITING_ROOT', str(tmp_path / 'writing'))


def _project(client):
    return client.post('/api/writing/projects', json={'title': 'Book'}).get_json()['id']


def test_photo_marker_is_not_a_word():
    assert chapters.word_count(f'one ![](photo:{ULID_A}) two') == 2
    assert chapters.word_count(f'one![](photo:{ULID_A})two') == 2


def test_streak_today_unmet_does_not_break_it():
    met = {'2026-03-01', '2026-03-02'}
    assert goal.streak(met, '2026-03-03') == 2
    assert goal.streak(met, '2026-03-02') == 2
    assert goal.streak(met, '2026-03-04') == 0


def test_goal_is_set_cleared_and_validated(client):
    assert client.get('/api/writing/goal').get_json()['unit'] is None
    state = client.put('/api/writing/goal', json={'unit': 'minutes', 'amount': 20}).get_json()
    assert (state['unit'], state['amount'], state['streak']) == ('minutes', 20, 0)
    for bad in ({'unit': 'pages', 'amount': 1}, {'unit': 'words', 'amount': 0}, {'unit': 'words'}):
        assert client.put('/api/writing/goal', json=bad).status_code == 400
    assert client.put('/api/writing/goal', json={'unit': None, 'amount': None}).get_json()['unit'] is None


def test_session_reports_are_replay_safe_and_count_towards_minutes(client):
    client.put('/api/writing/goal', json={'unit': 'minutes', 'amount': 2})
    for seconds in (60, 150, 90):
        assert client.put(f'/api/writing/sessions/{ULID_A}', json={'seconds': seconds}).status_code == 200
    state = client.get('/api/writing/goal').get_json()
    assert state['todaySeconds'] == 150
    assert state['streak'] == 1
    assert state['days'][-1]['met'] is True
    assert client.put(f'/api/writing/sessions/{ULID_B}', json={'seconds': -1}).status_code == 400


def test_words_are_summed_across_books(client):
    client.put('/api/writing/goal', json={'unit': 'words', 'amount': 4})
    for _ in range(2):
        project = _project(client)
        chapter = client.post(f'/api/writing/projects/{project}/chapters', json={'title': 'One'}).get_json()['id']
        client.patch(f'/api/writing/chapters/{chapter}', json={'content': 'two words'})
    state = client.get('/api/writing/goal').get_json()
    assert state['todayWords'] == 4
    assert state['streak'] == 1


def test_existing_book_goal_seeds_the_one_goal(client):
    from backend.db.connection import _ensure_writing_goal_columns
    db = get_db()
    project = _project(client)
    client.patch(f'/api/writing/projects/{project}', json={'dailyWordGoal': 500})
    client.put('/api/writing/goal', json={'unit': None, 'amount': None})
    db.execute('ALTER TABLE settings DROP COLUMN writing_goal_unit')
    db.execute('ALTER TABLE settings DROP COLUMN writing_goal_amount')
    _ensure_writing_goal_columns(db)
    assert goal.read_goal(db) == ('words', 500)


def test_photo_upload_replay_read_and_delete_with_book(client):
    project = _project(client)

    def upload(name='a.png', mime='image/png'):
        return client.post(f'/api/writing/projects/{project}/photos', content_type='multipart/form-data',
                           data={'id': ULID_A, 'file': (io.BytesIO(b'png-bytes'), name, mime)})

    assert upload().get_json() == {'id': ULID_A}
    assert upload().get_json() == {'id': ULID_A}
    got = client.get(f'/api/writing/photos/{ULID_A}')
    assert (got.data, got.mimetype) == (b'png-bytes', 'image/png')
    directory = photos.project_dir(project)
    client.delete(f'/api/writing/projects/{project}')
    assert not directory.exists()
    assert client.get(f'/api/writing/photos/{ULID_A}').status_code == 404


def test_photo_upload_rejects_other_files(client):
    project = _project(client)
    res = client.post(f'/api/writing/projects/{project}/photos', content_type='multipart/form-data',
                      data={'file': (io.BytesIO(b'<svg/>'), 'a.svg', 'image/svg+xml')})
    assert res.status_code == 400

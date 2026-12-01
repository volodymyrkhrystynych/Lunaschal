"""`job_profile.edited_at`: when the resume half of the profile last changed.

The phone's monthly "update your profile" reminder counts from this, so the
two failures that matter are opposite ones: a resume edit that does not move it
(the reminder nags about a profile that was just updated) and a feed-preference
edit that does (tightening the commute radius silences the reminder).
"""
import pytest

from backend.db.connection import _ensure_job_settings, get_db

OLD = 1_000_000_000  # 2001: obviously not "just now"


def _edited_at():
    return get_db().execute('SELECT edited_at FROM job_profile WHERE id=1').fetchone()[0]


def _age_it():
    db = get_db()
    db.execute('UPDATE job_profile SET edited_at=? WHERE id=1', (OLD,))
    db.commit()


@pytest.fixture
def role_id(client):
    return client.post('/api/jobs/profile/roles', json={
        'company': 'Acme', 'title': 'Engineer', 'ord': 0,
    }).get_json()['id']


def test_a_fresh_profile_has_never_been_edited(client):
    assert client.get('/api/jobs/profile').get_json()['profile']['editedAt'] is None


def test_the_profile_route_reports_it_as_an_iso_timestamp(client):
    client.patch('/api/jobs/profile', json={'fullName': 'Ada Lovelace'})
    edited = client.get('/api/jobs/profile').get_json()['profile']['editedAt']
    assert isinstance(edited, str) and edited.startswith('20')


@pytest.mark.parametrize('body', [
    {'fullName': 'Ada'},
    {'summary': 'Backend engineer.'},
    {'workAuthorization': 'Canadian citizen'},
    {'eeoAnswers': 'Prefer not to say'},
    {'links': [{'label': 'GitHub', 'url': 'https://github.com/ada'}]},
])
def test_a_resume_field_edit_moves_it(client, body):
    _age_it()
    client.patch('/api/jobs/profile', json=body)
    assert _edited_at() > OLD


@pytest.mark.parametrize('body', [
    {'maxDistanceKm': 25},
    {'softSalaryFloor': 120000},
    {'softPreferences': 'small teams'},
    {'companyBlacklist': ['Initech']},
    {'avoidClearanceRoles': True},
    {'maxPostingAgeDays': 30},
])
def test_a_feed_preference_edit_does_not(client, body):
    _age_it()
    client.patch('/api/jobs/profile', json=body)
    assert _edited_at() == OLD


def test_creating_updating_and_deleting_a_child_each_move_it(client, role_id):
    _age_it()
    bullet = client.post('/api/jobs/profile/bullets', json={
        'roleId': role_id, 'text': 'Built billing.', 'ord': 0,
    }).get_json()['id']
    assert _edited_at() > OLD

    _age_it()
    client.patch(f'/api/jobs/profile/bullets/{bullet}', json={'text': 'Rebuilt billing.'})
    assert _edited_at() > OLD

    # A delete leaves no row behind to carry a timestamp — this is the case
    # a MAX(updated_at) over the child tables could never see.
    _age_it()
    client.delete(f'/api/jobs/profile/bullets/{bullet}')
    assert _edited_at() > OLD


@pytest.mark.parametrize('kind,body', [
    ('skills', {'name': 'Swift'}),
    ('education', {'institution': 'U of T', 'credential': 'BSc'}),
    ('answers', {'question': 'Notice period?', 'answer': 'Two weeks'}),
])
def test_every_child_section_counts(client, kind, body):
    _age_it()
    client.post(f'/api/jobs/profile/{kind}', json=body)
    assert _edited_at() > OLD


def test_a_missing_child_moves_nothing(client):
    _age_it()
    assert client.patch('/api/jobs/profile/skills/nope', json={'name': 'x'}).status_code == 404
    assert client.delete('/api/jobs/profile/skills/nope').status_code == 404
    assert _edited_at() == OLD


def test_a_missing_child_leaves_no_transaction_open(client):
    # The connection is shared by every thread: a 404 that left its no-op
    # UPDATE's transaction open would hand it to whoever commits next.
    client.patch('/api/jobs/profile/skills/nope', json={'name': 'x'})
    assert not get_db().in_transaction
    client.delete('/api/jobs/profile/skills/nope')
    assert not get_db().in_transaction


def test_a_reorder_alone_does_not_move_it(client, role_id):
    skill = client.post('/api/jobs/profile/skills', json={'name': 'Swift'}).get_json()['id']
    _age_it()
    client.patch(f'/api/jobs/profile/skills/{skill}', json={'ord': 3})
    client.patch(f'/api/jobs/profile/roles/{role_id}', json={'ord': 1})
    assert _edited_at() == OLD

    # Content that comes with a new position still counts.
    client.patch(f'/api/jobs/profile/skills/{skill}', json={'ord': 0, 'name': 'SwiftUI'})
    assert _edited_at() > OLD


def test_an_import_that_adds_something_moves_it(client):
    _age_it()
    client.post('/api/jobs/profile/import/commit', json={'skills': ['Python']})
    assert _edited_at() > OLD


def test_an_import_that_adds_nothing_does_not(client):
    client.patch('/api/jobs/profile', json={'fullName': 'Ada'})
    _age_it()
    # The name is already set, so the import fills nothing; no roles either.
    client.post('/api/jobs/profile/import/commit', json={'contact': {'fullName': 'Someone Else'}})
    assert _edited_at() == OLD


def test_the_migration_backfills_from_the_newest_child_row(client, role_id):
    db = get_db()
    db.execute('UPDATE profile_roles SET updated_at=? WHERE id=?', (1_700_000_000, role_id))
    db.execute('UPDATE job_profile SET created_at=100, updated_at=100 WHERE id=1')
    db.execute('ALTER TABLE job_profile DROP COLUMN edited_at')
    db.commit()

    _ensure_job_settings(db)

    assert _edited_at() == 1_700_000_000


def test_the_migration_ignores_a_feed_preference_edit(client, role_id):
    # The contact row's updated_at moves for a commute-radius change, so it
    # must not make an old profile look freshly edited.
    db = get_db()
    db.execute('UPDATE profile_roles SET updated_at=? WHERE id=?', (1_600_000_000, role_id))
    db.execute('UPDATE job_profile SET created_at=100, updated_at=? WHERE id=1', (1_700_000_000,))
    db.execute('ALTER TABLE job_profile DROP COLUMN edited_at')
    db.commit()

    _ensure_job_settings(db)

    assert _edited_at() == 1_600_000_000


def test_the_migration_leaves_a_never_touched_profile_unedited(client):
    db = get_db()
    db.execute('ALTER TABLE job_profile DROP COLUMN edited_at')
    db.commit()

    _ensure_job_settings(db)

    assert _edited_at() is None

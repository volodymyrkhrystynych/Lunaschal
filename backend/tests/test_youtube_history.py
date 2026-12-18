"""YouTube watch history: ingest from the extension, the list, and the link
back to the journal entry written about a video."""
import pytest

from backend import youtube_history
from backend.day_boundary import day_key_for
from backend.db.connection import get_db
from backend.journal import youtube_import
from backend.routes import journal as journal_routes

A, B, C = 'aircAruvnKk', 'dQw4w9WgXcQ', 'jNQXAC9IVRw'


def item(video_id, **kw):
    return {'videoId': video_id, 'title': f'title {video_id}', 'day': '2026-12-10', **kw}


@pytest.fixture(autouse=True)
def _no_journal_side_effects(monkeypatch):
    for name in ('_polish_bg', '_generate_metadata_bg'):
        monkeypatch.setattr(journal_routes, name, lambda *a, **k: None)
    monkeypatch.setattr(youtube_import, 'start_import_bg', lambda *a, **k: None)
    monkeypatch.setattr(youtube_import, 'assert_public_url', lambda url: url)


def post(client, items):
    return client.post('/api/youtube-history/ingest', json={'items': items})


def listed(client, query=''):
    return client.get('/api/youtube-history' + query).get_json()


def test_ingest_stores_and_lists_newest_first_within_a_day(client):
    # The page lists newest first; the first item is the latest watched.
    r = post(client, [item(A), item(B), item(C)])
    assert r.get_json() == {'added': 3, 'seen': 0, 'skipped': 0}
    ids = [i['videoId'] for i in listed(client)['items']]
    assert ids == [A, B, C]


def test_newer_days_come_first(client):
    post(client, [item(A, day='2026-12-01'), item(B, day='2026-12-09')])
    assert [i['videoId'] for i in listed(client)['items']] == [B, A]


def test_a_second_scrape_adds_only_what_is_new_and_keeps_order(client):
    post(client, [item(B), item(C)])
    r = post(client, [item(A), item(B), item(C)]).get_json()
    assert (r['added'], r['seen']) == (1, 2)
    assert [i['videoId'] for i in listed(client)['items']] == [A, B, C]


def test_same_video_on_another_day_is_another_line(client):
    post(client, [item(A, day='2026-12-01')])
    post(client, [item(A, day='2026-12-08')])
    assert len(listed(client)['items']) == 2


def test_rescrape_fills_blanks_and_only_raises_progress(client):
    post(client, [{'videoId': A, 'title': '', 'day': '2026-12-10', 'progress': 40}])
    post(client, [{'videoId': A, 'title': 'Neural nets', 'channel': '3B1B',
                   'durationSeconds': 1100, 'day': '2026-12-10', 'progress': 10}])
    [row] = listed(client)['items']
    assert (row['title'], row['channel'], row['durationSeconds'], row['progress']) == (
        'Neural nets', '3B1B', 1100, 40)


def test_bad_items_are_skipped_not_fatal(client):
    r = post(client, [{'videoId': 'short'}, 'nope', {'title': 'x'}, item(A)]).get_json()
    assert (r['added'], r['skipped']) == (1, 3)


def test_batch_must_be_a_list_and_bounded(client):
    assert client.post('/api/youtube-history/ingest', json={'items': 'x'}).status_code == 400
    too_many = [item(A)] * (youtube_history.MAX_BATCH + 1)
    assert post(client, too_many).status_code == 400


def test_missing_or_future_day_is_filed_under_today(client):
    today = day_key_for()
    post(client, [{'videoId': A, 'title': 'a'}, item(B, day='2999-01-01'), item(C, day='garbage')])
    assert {i['watchedDay'] for i in listed(client)['items']} == {today}


def test_dismiss_hides_and_restore_returns(client):
    post(client, [item(A)])
    hid = listed(client)['items'][0]['id']
    assert client.post(f'/api/youtube-history/{hid}/dismiss').status_code == 200
    assert listed(client)['items'] == []
    assert client.post(f'/api/youtube-history/{hid}/dismiss').status_code == 404
    client.post(f'/api/youtube-history/{hid}/restore')
    assert len(listed(client)['items']) == 1


def test_a_dismissed_video_is_not_resurrected_by_the_next_scrape(client):
    post(client, [item(A)])
    client.post(f"/api/youtube-history/{listed(client)['items'][0]['id']}/dismiss")
    post(client, [item(A)])
    assert listed(client)['items'] == []


def test_filters_and_status(client):
    post(client, [item(A, day='2026-12-02'), item(B, day='2026-12-09')])
    assert [i['videoId'] for i in listed(client, '?day=2026-12-02')['items']] == [A]
    assert client.get('/api/youtube-history?day=nope').status_code == 400
    s = client.get('/api/youtube-history/status').get_json()
    assert s['total'] == 2 and s['lastSyncAt']


def test_pagination(client):
    post(client, [item(A), item(B), item(C)])
    page = listed(client, '?limit=2')
    assert len(page['items']) == 2 and page['hasMore']
    assert not listed(client, '?limit=2&offset=2')['hasMore']


def make_entry(client):
    return client.post('/api/journal', json={'content': 'watched it'}).get_json()['id']


def test_attaching_the_video_to_an_entry_marks_it_journaled(client):
    post(client, [item(A), item(B)])
    entry_id = make_entry(client)
    r = client.post(f'/api/journal/{entry_id}/attachments/link',
                    json={'url': f'https://youtu.be/{A}'})
    assert r.status_code == 201
    by_video = {i['videoId']: i for i in listed(client)['items']}
    assert by_video[A]['journaled'] and by_video[A]['journalEntryId'] == entry_id
    assert not by_video[B]['journaled']
    assert [i['videoId'] for i in listed(client, '?journaled=0')['items']] == [B]


def test_each_attach_marks_one_watch_of_a_rewatched_video(client):
    post(client, [item(A, day='2026-12-01'), item(A, day='2026-12-08')])
    e1, e2 = make_entry(client), make_entry(client)
    client.post(f'/api/journal/{e1}/attachments/link', json={'url': f'https://youtu.be/{A}'})
    rows = listed(client)['items']
    assert [(r['watchedDay'], r['journaled']) for r in rows] == [
        ('2026-12-08', True), ('2026-12-01', False)]
    client.post(f'/api/journal/{e2}/attachments/link', json={'url': f'https://youtu.be/{A}'})
    assert all(r['journaled'] for r in listed(client)['items'])


def test_attaching_a_video_never_watched_is_fine(client):
    entry_id = make_entry(client)
    assert client.post(f'/api/journal/{entry_id}/attachments/link',
                       json={'url': f'https://youtu.be/{C}'}).status_code == 201
    assert get_db().execute('SELECT COUNT(*) n FROM youtube_watch_history').fetchone()['n'] == 0

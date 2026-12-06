import io
import sqlite3
from datetime import datetime

import pytest
from ulid import ULID

from backend.db.connection import get_db, _ensure_journal_context_prompts
from backend.journal import context_prompts


NOW = int(datetime(2026, 10, 14, 12).timestamp())
YESTERDAY = int(datetime(2026, 10, 13, 12).timestamp())


def entry(at=YESTERDAY, *, kinds=('image',), content='', raw=None, transcript=None, status='idle'):
    db = get_db()
    id = str(ULID())
    db.execute('INSERT INTO journal_entries (id, content, raw_content, created_at, updated_at) VALUES (?,?,?,?,?)',
               (id, content, raw, at, at))
    for kind in kinds:
        db.execute('INSERT INTO journal_attachments (id, entry_id, kind, name, path, transcript, transcript_status, description, created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                   (str(ULID()), id, kind, 'Game screenshot' if kind == 'image' else 'Recording',
                    '/fake/file', transcript, status, 'AI description', at))
    db.commit()
    return id


def selected(now=NOW, *, today=False):
    return [r['id'] for r in context_prompts.prepare(get_db(), now=now, include_today=today)]


# Long enough ago that one of today's entries has settled.
SETTLED = NOW - context_prompts.TODAY_SETTLE_SECONDS - 60


def test_all_yesterday_entries_even_above_three_and_no_today_or_older():
    yesterday = [entry(YESTERDAY + i) for i in range(5)]
    entry(SETTLED)
    entry(YESTERDAY - 86400)
    assert selected() == yesterday[::-1]


def test_today_comes_first_uncapped_and_takes_no_backlog_slot():
    today = [entry(SETTLED - i * 60) for i in range(5)]
    old = [entry(YESTERDAY - i * 86400) for i in range(1, 5)]
    assert selected(today=True) == [*today, *old[:3]]
    # Asking again later in the day picks up a new capture and keeps the slots.
    later = entry(NOW + 60)
    assert selected(NOW + 600, today=True) == [later, *today, *old[:3]]


def test_without_the_flag_today_is_left_to_the_backlog():
    # The web's Chat cards: the same list as before today's existed.
    entry(SETTLED)
    old = [entry(YESTERDAY - i * 86400) for i in range(1, 5)]
    assert selected() == old[:3]


def test_today_answered_or_dismissed_drops_out(client, queued_jobs):
    answered, dismissed, waiting = entry(SETTLED - 3), entry(SETTLED - 2), entry(SETTLED - 1)
    assert client.post(f'/api/journal/{answered}/context-prompt', json={'action': 'save', 'content': 'Lunch'}).status_code == 200
    assert client.post(f'/api/journal/{dismissed}/context-prompt', json={'action': 'dismiss'}).status_code == 200
    assert selected(today=True) == [waiting]


def test_unanswered_today_rolls_into_tomorrows_backlog():
    old = [entry(YESTERDAY - i * 86400) for i in range(1, 4)]
    today = [entry(SETTLED - i) for i in range(4)]
    assert selected(today=True) == [*today, *old]
    # Tomorrow they are yesterday's, which joins uncapped and fills the slots.
    assert selected(NOW + 86400) == today


def test_today_waits_for_a_running_transcription():
    entry(SETTLED, kinds=('audio',), status='running')
    spoken = entry(SETTLED, kinds=('audio',), transcript='Talking about lunch', status='done')
    silent = entry(SETTLED + 1, kinds=('audio',), transcript='', status='done')
    assert selected(today=True) == [silent]
    assert spoken not in selected(today=True)


def test_today_waits_for_an_entry_to_settle():
    # A recording is committed at 'idle' before its transcription is marked
    # running: for that moment it looks wordless.
    fresh = entry(NOW - 30, kinds=('audio',), status='idle')
    assert selected(today=True) == []
    assert selected(NOW - 30 + context_prompts.TODAY_SETTLE_SECONDS, today=True) == [fresh]
    # A photo added a moment ago to an older entry restarts the wait.
    older = entry(SETTLED)
    db = get_db()
    db.execute('INSERT INTO journal_attachments (id, entry_id, kind, name, path, created_at) VALUES (?,?,?,?,?,?)',
               (str(ULID()), older, 'image', 'Second', '/fake/file', NOW - 10))
    db.commit()
    assert older not in selected(today=True)
    assert older in selected(NOW + context_prompts.TODAY_SETTLE_SECONDS, today=True)


def test_today_waits_for_an_open_screenshot_session():
    id = entry(SETTLED)
    db = get_db()
    db.execute('INSERT INTO journal_screenshot_sessions (entry_id, is_open, first_captured_at, last_captured_at,'
               ' first_local_date, first_local_time, last_local_date, last_local_time, created_at, updated_at)'
               " VALUES (?,1,?,?,'2026-10-14','11:57','2026-10-14','11:57',?,?)",
               (id, SETTLED, SETTLED, SETTLED, SETTLED))
    db.commit()
    assert selected(today=True) == []
    db.execute('UPDATE journal_screenshot_sessions SET is_open=0 WHERE entry_id=?', (id,))
    db.commit()
    assert selected(today=True) == [id]


@pytest.mark.parametrize('job, listed', [
    (None, False),
    (('journal.autofile', 'pending'), False),
    (('journal.autofile', 'running'), False),
    (('journal.autofile', 'done'), True),
    (('journal.autofile', 'error'), True),
    # The waiter ran out of time: it stays in the journal, untouched.
    (('journal.metadata', 'pending'), True),
])
def test_today_waits_for_a_capture_tab_save_to_be_sorted(job, listed):
    id = entry(SETTLED)
    db = get_db()
    db.execute('UPDATE journal_entries SET auto_file=1 WHERE id=?', (id,))
    if job:
        db.execute('INSERT INTO llm_jobs (id, kind, target_id, status, created_at) VALUES (?,?,?,?,?)',
                   (str(ULID()), job[0], id, job[1], SETTLED))
    db.commit()
    assert (id in selected(today=True)) is listed


def test_top_up_newest_first_and_do_not_refill_completed_slots(client, queued_jobs):
    old = [entry(YESTERDAY - i * 86400) for i in range(1, 5)]
    recent = entry()
    assert selected() == [recent, *old[:2]]
    assert client.post(f'/api/journal/{recent}/context-prompt', json={'action': 'save', 'content': 'Boss fight'}).status_code == 200
    assert client.post(f'/api/journal/{old[0]}/context-prompt', json={'action': 'dismiss'}).status_code == 200
    assert selected() == [old[1]]
    assert selected(NOW + 86400) == old[1:]
    # Reopening the connection (as after a restart) preserves dismissal.
    from backend.db import connection
    connection._conn.close()
    connection._conn = None
    assert selected(NOW + 86400) == old[1:]


def test_empty_yesterday_uses_three_old_entries_and_small_backlog_is_ok():
    old = entry(YESTERDAY - 86400)
    assert selected() == [old]
    assert selected() == [old]


def test_eligibility_ignores_image_captions_and_descriptions_but_not_speech():
    photo = entry(transcript='AI image caption', status='done')
    audio = entry(kinds=('audio',), content=' \n\t', raw='\r\n', transcript=' \n')
    mixed = entry(kinds=('image', 'audio'))
    entry(content='Typed context')
    entry(raw='Original words')
    entry(kinds=('audio',), transcript='Spoken context')
    entry(kinds=('audio',), status='running')
    entry(kinds=('video',))
    entry(kinds=('image', 'file'))
    entry(kinds=())
    assert set(selected()) == {photo, audio, mixed}


def test_four_am_boundary_and_late_arrival():
    before = entry(int(datetime(2026, 10, 14, 3, 59).timestamp()))
    after = entry(int(datetime(2026, 10, 14, 4).timestamp()))
    older = [entry(YESTERDAY - i * 86400) for i in range(1, 4)]
    assert selected() == [before, *older[:2]]
    # 04:00 on the 14th is today's: listed first when asked for, outside the slots.
    assert selected(today=True) == [after, before, *older[:2]]
    late = entry(YESTERDAY)
    assert selected() == [before, late, older[0]]
    assert after not in selected()
    # At 03:59 on the 14th, yesterday is still the 12th.
    assert before not in selected(int(datetime(2026, 10, 14, 3, 59).timestamp()))


def test_prepare_route_returns_media_urls_and_keeps_date(client, monkeypatch):
    monkeypatch.setattr(context_prompts, 'day_key_for', lambda _: '2026-10-14')
    id = entry()
    result = client.post('/api/journal/context-prompts/prepare').get_json()
    assert [r['id'] for r in result] == [id]
    # Today's are the phone's to ask for; an empty body is the web's request.
    assert [r['id'] for r in client.post('/api/journal/context-prompts/prepare', json={}).get_json()] == [id]
    attachment = result[0]['attachments'][0]
    assert attachment['url'].startswith('/api/journal/attachments/')
    assert 'path' not in attachment


def test_prepare_route_lists_today_only_when_the_phone_asks(client, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(context_prompts, 'time', SimpleNamespace(time=lambda: NOW))
    today, backlog = entry(SETTLED), entry()
    route = '/api/journal/context-prompts/prepare'
    assert [r['id'] for r in client.post(route, json={}).get_json()] == [backlog]
    assert [r['id'] for r in client.post(route, json={'includeToday': 'yes'}).get_json()] == [backlog]
    assert [r['id'] for r in client.post(route, json={'includeToday': True}).get_json()] == [today, backlog]


def test_save_is_idempotent_and_preserves_original_entry(client, queued_jobs):
    id = entry()
    selected()
    payload = {'action': 'save', 'content': '  Playing with friends.  '}
    for _ in range(2):
        assert client.post(f'/api/journal/{id}/context-prompt', json=payload).status_code == 200
    row = get_db().execute('SELECT * FROM journal_entries WHERE id=?', (id,)).fetchone()
    assert row['content'] == row['raw_content'] == 'Playing with friends.'
    assert row['created_at'] == YESTERDAY
    assert row['context_prompt_status'] == 'answered'
    assert selected() == []
    assert len(client.get(f'/api/journal/{id}').get_json()['attachments']) == 1


def test_save_does_not_overwrite_context_added_elsewhere(client, queued_jobs):
    id = entry(content='Added on another device')
    response = client.post(f'/api/journal/{id}/context-prompt', json={'action': 'save', 'content': 'Stale edit'})
    assert response.status_code == 409
    assert client.get(f'/api/journal/{id}').get_json()['content'] == 'Added on another device'


def test_second_device_keeps_its_draft_when_prompt_was_already_answered(client, queued_jobs):
    id = entry()
    route = f'/api/journal/{id}/context-prompt'
    assert client.post(route, json={'action': 'save', 'content': 'From the desktop'}).status_code == 200
    assert client.post(route, json={'action': 'save', 'content': 'From the phone'}).status_code == 409
    assert client.get(f'/api/journal/{id}').get_json()['content'] == 'From the desktop'


@pytest.mark.parametrize('payload', [{'action': 'bad'}, {'action': 'save'}, {'action': 'save', 'content': 123}])
def test_invalid_resolution(client, payload):
    assert client.post(f'/api/journal/{entry()}/context-prompt', json=payload).status_code == 400


def test_recorded_context_attaches_and_transcribes_into_original_entry(client, monkeypatch, tmp_path, queued_jobs):
    from backend.routes import journal
    monkeypatch.setenv('JOURNAL_ROOT', str(tmp_path / 'media'))
    monkeypatch.setattr(journal, '_do_attachment_audio', lambda _: 'That was our final match.')
    monkeypatch.setattr(journal, '_polish_bg', lambda *a, **k: None)
    monkeypatch.setattr(journal, '_generate_metadata_bg', lambda *a, **k: None)
    id = entry()
    selected()
    response = client.post('/api/journal/recordings', data={
        'id': id, 'attachmentId': str(ULID()), 'transcribe': 'true',
        'file': (io.BytesIO(b'\x00' * 2048), 'context.webm', 'audio/webm'),
    })
    assert response.status_code == 201
    assert selected() == []  # pending transcription is not another prompt
    attachment = response.get_json()['attachment']
    path = get_db().execute('SELECT path FROM journal_attachments WHERE id=?', (attachment['id'],)).fetchone()[0]
    journal._transcribe_attachment_bg(attachment['id'], id, 'audio', path, 'Context', into_entry=True, now=True)
    row = get_db().execute('SELECT * FROM journal_entries WHERE id=?', (id,)).fetchone()
    assert row['content'] == 'That was our final match.'
    assert row['created_at'] == YESTERDAY
    assert len(client.get(f'/api/journal/{id}').get_json()['attachments']) == 2
    assert selected() == []


def test_migration_is_idempotent_and_existing_rows_start_pending():
    db = sqlite3.connect(':memory:')
    db.execute('CREATE TABLE journal_entries (id TEXT PRIMARY KEY)')
    db.execute("INSERT INTO journal_entries VALUES ('existing')")
    _ensure_journal_context_prompts(db)
    _ensure_journal_context_prompts(db)
    assert db.execute('SELECT context_prompt_day, context_prompt_status FROM journal_entries').fetchone() == (None, 'pending')
    db.close()


# --- the phone's endless Context feed ----------------------------------------


def backlog_ids(now=NOW, **kwargs):
    rows, cursor = context_prompts.backlog(get_db(), now=now, **kwargs)
    return [r['id'] for r in rows], cursor


def test_backlog_lists_everything_waiting_newest_first_in_pages():
    old = [entry(YESTERDAY - i * 86400) for i in range(7)]
    settled = entry(SETTLED)
    entry(NOW - 10)  # today's and not settled yet
    entry(YESTERDAY + 5, content='Has words')
    first, cursor = backlog_ids(limit=3)
    assert first == [settled, old[0], old[1]]
    second, cursor = backlog_ids(limit=3, before=cursor)
    assert second == old[2:5]
    third, cursor = backlog_ids(limit=3, before=cursor)
    assert third == old[5:]
    assert cursor is None


def test_backlog_breaks_created_at_ties_by_id_and_leaves_the_daily_slots_alone():
    same = sorted(entry(YESTERDAY - 86400) for _ in range(3))
    first, cursor = backlog_ids(limit=2)
    second, _ = backlog_ids(limit=2, before=cursor)
    assert first + second == same[::-1]
    assert get_db().execute(
        'SELECT COUNT(*) FROM journal_entries WHERE context_prompt_day IS NOT NULL').fetchone()[0] == 0


def test_backlog_route_pages_with_a_cursor(client, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(context_prompts, 'time', SimpleNamespace(time=lambda: NOW))
    ids = [entry(YESTERDAY - i * 86400) for i in range(3)]
    page = client.get('/api/journal/context-prompts/backlog?limit=2').get_json()
    assert [r['id'] for r in page['items']] == ids[:2]
    assert page['items'][0]['attachments'][0]['kind'] == 'image'
    assert page['items'][0]['calendarEvent'] is None
    rest = client.get(f"/api/journal/context-prompts/backlog?limit=2&before={page['next']}").get_json()
    assert [r['id'] for r in rest['items']] == ids[2:]
    assert rest['next'] is None
    assert client.get('/api/journal/context-prompts/backlog?before=nope').status_code == 400


# --- confirming a screenshot run's categories ---------------------------------


def linked_event(entry_id, *, description=None, tags=None, classified_at=None, run=True):
    """An event linked to the entry; `run` makes it the entry's screenshot
    run's, the only kind a context answer describes."""
    db = get_db()
    event_id = str(ULID())
    db.execute(
        'INSERT INTO calendar_events (id, title, description, date, time, end_time, journal_id,'
        ' category_tags, classified_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
        (event_id, 'Screenshots' if run else 'Dinner', description, '2026-10-13', '12:00',
         '12:20', entry_id, tags, classified_at, YESTERDAY),
    )
    if run:
        db.execute(
            'INSERT INTO journal_screenshot_sessions (entry_id, calendar_event_id, is_open,'
            ' first_captured_at, last_captured_at, first_local_date, first_local_time,'
            ' last_local_date, last_local_time, created_at, updated_at)'
            ' VALUES (?,?,0,?,?,?,?,?,?,?,?)',
            (entry_id, event_id, YESTERDAY, YESTERDAY, '2026-10-13', '12:00:00',
             '2026-10-13', '12:20:00', YESTERDAY, YESTERDAY),
        )
    db.commit()
    return event_id


def event_row(event_id):
    return get_db().execute('SELECT * FROM calendar_events WHERE id=?', (event_id,)).fetchone()


def test_prompts_carry_their_linked_event_and_its_tags(client):
    id = entry()
    linked_event(id, tags='["work"]', classified_at=YESTERDAY)
    prompt = client.post('/api/journal/context-prompts/prepare', json={}).get_json()[0]
    assert prompt['calendarEvent']['categoryTags'] == ['work']


def test_save_with_confirmed_categories_tags_the_event(client, queued_jobs):
    id = entry()
    event_id = linked_event(id)
    response = client.post(f'/api/journal/{id}/context-prompt', json={
        'action': 'save', 'content': 'Sprint planning', 'categories': ['work', 'indoors', 'work']})
    assert response.status_code == 200
    row = event_row(event_id)
    assert row['category_tags'] == '["work", "indoors"]'
    assert row['classified_at'] is not None
    assert row['description'] == 'Sprint planning'
    assert not [j for j in queued_jobs if j['kind'] == 'calendar.classify']


def test_save_without_categories_queues_the_classifier(client, queued_jobs):
    id = entry()
    event_id = linked_event(id, description='Kept')
    assert client.post(f'/api/journal/{id}/context-prompt',
                       json={'action': 'save', 'content': 'Gaming with friends'}).status_code == 200
    assert [j for j in queued_jobs if j['kind'] == 'calendar.classify'] == [
        {'kind': 'calendar.classify', 'target_id': event_id, 'payload': {}}]
    assert event_row(event_id)['description'] == 'Kept'


def test_an_ordinary_event_linked_to_the_entry_is_not_the_runs(client, queued_jobs):
    id = entry()
    event_id = linked_event(id, tags='["family"]', classified_at=YESTERDAY, run=False)
    prompt = client.post('/api/journal/context-prompts/prepare', json={}).get_json()[0]
    assert prompt['calendarEvent'] is None
    assert client.post(f'/api/journal/{id}/context-prompt',
                       json={'action': 'save', 'content': 'Dinner out'}).status_code == 200
    row = event_row(event_id)
    assert (row['category_tags'], row['classified_at'], row['description']) == (
        '["family"]', YESTERDAY, None)
    assert not [j for j in queued_jobs if j['kind'] == 'calendar.classify']


def test_save_rejects_categories_outside_the_vocabulary(client, queued_jobs):
    id = entry()
    linked_event(id)
    response = client.post(f'/api/journal/{id}/context-prompt',
                           json={'action': 'save', 'content': 'x', 'categories': ['nap']})
    assert response.status_code == 400
    assert get_db().execute('SELECT context_prompt_status FROM journal_entries WHERE id=?',
                            (id,)).fetchone()[0] == 'pending'


def test_a_spoken_answer_reopens_an_unjudged_event(client, monkeypatch, tmp_path, queued_jobs):
    from backend.routes import journal
    monkeypatch.setenv('JOURNAL_ROOT', str(tmp_path / 'media'))
    monkeypatch.setattr(journal, '_do_attachment_audio', lambda _: 'Raiding with the guild.')
    monkeypatch.setattr(journal, '_polish_bg', lambda *a, **k: None)
    monkeypatch.setattr(journal, '_generate_metadata_bg', lambda *a, **k: None)
    id = entry()
    event_id = linked_event(id)
    response = client.post('/api/journal/recordings', data={
        'id': id, 'attachmentId': str(ULID()), 'transcribe': 'true',
        'file': (io.BytesIO(b'\x00' * 2048), 'context.webm', 'audio/webm'),
    })
    attachment = response.get_json()['attachment']
    path = get_db().execute('SELECT path FROM journal_attachments WHERE id=?', (attachment['id'],)).fetchone()[0]
    journal._transcribe_attachment_bg(attachment['id'], id, 'audio', path, 'Context', into_entry=True, now=True)
    assert any(j['kind'] == 'calendar.classify' and j['target_id'] == event_id for j in queued_jobs)


def test_suggest_reads_the_draft_and_the_captions(client, monkeypatch):
    from backend.ai import calendar as calendar_ai
    from backend.ai import provider
    id = entry(transcript='A boss fight in a video game', status='done')
    seen = []
    monkeypatch.setattr(provider, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(calendar_ai, 'chat_json',
                        lambda text, system=None, schema=None: seen.append(text) or {'categories': ['leisure', 'bogus']})
    response = client.post(f'/api/journal/{id}/context-prompt/suggest-categories',
                           json={'content': 'Evening with friends'})
    assert response.get_json() == {'categories': ['leisure']}
    assert 'Evening with friends' in seen[0] and 'A boss fight in a video game' in seen[0]
    assert client.post('/api/journal/nope/context-prompt/suggest-categories', json={}).status_code == 404


def test_suggest_answers_503_while_inference_is_paused(client, monkeypatch):
    from backend.ai import calendar as calendar_ai
    from backend.ai import provider
    from backend.ai.service import InferencePaused
    monkeypatch.setattr(provider, 'is_ai_configured', lambda: True)

    def paused(*a, **k):
        raise InferencePaused()
    monkeypatch.setattr(calendar_ai, 'chat_json', paused)
    response = client.post(f'/api/journal/{entry()}/context-prompt/suggest-categories',
                           json={'content': 'Anything'})
    assert response.status_code == 503


def test_suggest_answers_502_when_the_model_fails(client, monkeypatch):
    from backend.ai import calendar as calendar_ai
    from backend.ai import provider
    monkeypatch.setattr(provider, 'is_ai_configured', lambda: True)

    def down(*a, **k):
        raise ConnectionError('llama-server is down')
    monkeypatch.setattr(calendar_ai, 'chat_json', down)
    response = client.post(f'/api/journal/{entry()}/context-prompt/suggest-categories',
                           json={'content': 'Anything'})
    assert response.status_code == 502


def test_linked_context_skips_words_the_description_holds_and_keeps_the_captions():
    from backend.ai import calendar as calendar_ai
    id = entry(transcript='A boss fight', status='done')
    db = get_db()
    assert calendar_ai.linked_entry_context(db, id, words='Raid night', description='Raid night') \
        == 'Screenshot: A boss fight'
    long = 'x' * (calendar_ai.MAX_LINKED_CHARS * 2)
    text = calendar_ai.linked_entry_context(db, id, words=long)
    assert text.endswith('Screenshot: A boss fight')
    assert len(text) <= calendar_ai.MAX_LINKED_CHARS

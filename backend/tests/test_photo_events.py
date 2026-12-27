"""Events made from the photos on a journal entry (backend/journal/photo_events.py)."""
import json
from datetime import datetime

import pytest
from ulid import ULID

from backend.db.connection import get_db
from backend.journal import photo_events
from backend.routes.journal import delete_journal_entry

DAY = '2026-03-14'


def at(clock: str, date: str = DAY) -> int:
    return int(datetime.fromisoformat(f'{date}T{clock}').timestamp())


def entry(text: str = '', *times, auto_file: int = 0) -> str:
    db = get_db()
    entry_id = str(ULID())
    db.execute(
        'INSERT INTO journal_entries(id, content, raw_content, auto_file, created_at, updated_at)'
        ' VALUES (?,?,?,?,?,?)', (entry_id, text, text or None, auto_file, at('10:00'), at('10:00')))
    for t in times:
        photo(entry_id, t)
    db.commit()
    return entry_id


def photo(entry_id: str, taken: int) -> str:
    db = get_db()
    attachment_id = str(ULID())
    db.execute(
        'INSERT INTO journal_attachments(id, entry_id, kind, name, path, captured_at, created_at)'
        " VALUES (?,?,'image','p','/nowhere',?,?)", (attachment_id, entry_id, taken, taken or at('12:00')))
    db.commit()
    return attachment_id


def events(entry_id: str) -> list[dict]:
    return [dict(r) for r in get_db().execute(
        'SELECT * FROM calendar_events WHERE journal_id=? ORDER BY date, time', (entry_id,))]


@pytest.fixture
def model(monkeypatch):
    """The naming call, recorded. Set `model.answer` to change what it says."""
    class Model:
        answer = {'title': 'Walk in High Park', 'description': 'We walked.', 'tags': ['walk'],
                  'categories': ['outside', 'family'], 'startTime': '', 'endTime': ''}
        calls: list = []

        def __call__(self, prompt, **kwargs):
            self.calls.append(prompt)
            return dict(self.answer)

    fake = Model()
    fake.calls = []
    monkeypatch.setattr(photo_events, 'chat_json', fake)
    monkeypatch.setattr(photo_events, 'is_ai_configured', lambda: True)
    return fake


def test_wordless_photos_make_an_untitled_span_without_the_model(model):
    e = entry('', at('13:00'), at('14:30'), at('13:20'))
    photo_events.sync_entry(e)
    photo_events.sync_entry(e)

    [event] = events(e)
    assert (event['title'], event['date'], event['time'], event['end_time']) == (
        'Photos', DAY, '13:00', '14:30')
    assert model.calls == []


def test_one_photo_or_an_undated_one_is_not_an_event(model):
    e = entry('', at('13:00'))
    photo(e, None)
    photo_events.sync_entry(e)
    assert events(e) == []


def test_words_name_the_event_and_are_read_once(model):
    e = entry('took the kids to High Park', at('13:00'), at('14:00'))
    photo_events.sync_entry(e)
    photo_events.sync_entry(e)

    [event] = events(e)
    assert event['title'] == 'Walk in High Park'
    assert event['description'] == 'We walked.'
    assert json.loads(event['tags']) == ['walk']
    assert json.loads(event['category_tags']) == ['outside', 'family']
    assert event['classified_at']
    assert len(model.calls) == 1
    assert 'took the kids to High Park' in model.calls[0]


def test_an_unmerged_transcript_counts_as_words(model):
    e = entry('', at('13:00'), at('14:00'))
    get_db().execute(
        'INSERT INTO journal_attachments(id, entry_id, kind, name, path, transcript,'
        " transcript_status, created_at) VALUES (?,?,'audio','a','/nowhere',?,'done',?)",
        (str(ULID()), e, 'we went to the zoo', at('14:05')))
    photo_events.sync_entry(e)
    assert 'we went to the zoo' in model.calls[0]


def test_spoken_times_widen_the_span_and_stay_when_photos_arrive(model):
    model.answer.update(startTime='11:00', endTime='17:00')
    e = entry('at the park from eleven to five', at('13:00'), at('14:00'))
    photo_events.sync_entry(e)
    photo(e, at('15:00'))
    photo_events.sync_entry(e)

    [event] = events(e)
    assert (event['time'], event['end_time']) == ('11:00', '17:00')


def test_spoken_times_never_narrow():
    assert photo_events.span(100, 300, 150, 200) == (100, 300)
    assert photo_events.span(100, 300, 400, None) == (100, 300)
    assert photo_events.span(100, 300, None, 50) == (100, 300)
    assert photo_events.span(100, 300, 200, 150) == (100, 300)


def test_one_photo_with_a_stated_span_is_an_event(model):
    model.answer.update(startTime='09:00', endTime='12:00')
    e = entry('hiked from nine to noon', at('10:00'))
    photo_events.sync_entry(e)
    photo_events.sync_entry(e)

    [event] = events(e)
    assert (event['time'], event['end_time'], event['title']) == (
        '09:00', '12:00', 'Walk in High Park')


def test_one_photo_with_no_stated_span_is_not(model):
    model.answer.update(startTime='', endTime='')
    e = entry('a nice tree, and we stayed till noon?', at('10:00'))
    photo_events.sync_entry(e)
    photo_events.sync_entry(e)
    assert events(e) == []
    assert len(model.calls) == 1


def test_one_photo_whose_words_cannot_state_a_time_skips_the_model(model):
    model.answer.update(startTime='09:00', endTime='12:00')
    e = entry('a nice tree', at('10:00'))
    photo_events.sync_entry(e)
    assert events(e) == [] and model.calls == []
    # Two photos are named whatever the words say.
    photo(e, at('10:30'))
    photo_events.sync_entry(e)
    assert len(model.calls) == 1 and events(e)[0]['title'] == 'Walk in High Park'


@pytest.mark.parametrize('words', [
    'hiked 9 to 12', 'we were there for an hour', 'left at noon', 'all afternoon',
    'from eleven to five', "until five o'clock", 'stayed till late evening',
    'гуляли дві години', 'з дев’ятої до обіду', 'были там три часа', 'весь вечер',
    'пів на п\'яту',
])
def test_the_time_gate_lets_stated_times_through(words):
    assert photo_events.may_state_time(words)


@pytest.mark.parametrize('words', ['a nice tree', 'look at this cat', 'гарне дерево', 'красивый вид', ''])
def test_the_time_gate_stops_words_with_no_time_in_them(words):
    assert not photo_events.may_state_time(words)


def test_a_lone_photo_event_is_read_again_when_its_time_is_gone(model):
    model.answer.update(startTime='09:00', endTime='12:00')
    e = entry('hiked from nine to noon', at('10:00'))
    photo_events.sync_entry(e)
    assert len(events(e)) == 1
    model.answer.update(startTime='', endTime='')
    db = get_db()
    db.execute("UPDATE journal_entries SET raw_content='a nice tree' WHERE id=?", (e,))
    db.commit()
    photo_events.sync_entry(e)
    photo_events.sync_entry(e)
    assert len(model.calls) == 2, 'the gate does not stand in front of an event that exists'
    assert events(e) == []


def test_a_caption_landing_on_a_named_day_names_it_again(model):
    e = entry('picnic', at('13:00'), at('14:00'))
    photo_events.sync_entry(e)
    assert len(model.calls) == 1
    third = photo(e, at('15:00'))
    db = get_db()
    db.execute("UPDATE journal_attachments SET transcript='A red kite over the lake.',"
               " transcript_status='done' WHERE id=?", (third,))
    db.commit()
    photo_events.sync_entry(e)
    photo_events.sync_entry(e)
    assert len(model.calls) == 2
    assert 'A red kite over the lake.' in model.calls[1]


def test_each_day_gets_its_own_event_and_4am_divides_them(model):
    e = entry('', at('23:00'), at('01:30', '2026-03-15'),
              at('09:00', '2026-03-15'), at('10:00', '2026-03-15'))
    photo_events.sync_entry(e)

    first, second = events(e)
    assert (first['date'], first['time'], first['end_time']) == (DAY, '23:00', '01:30')
    assert (second['date'], second['time'], second['end_time']) == ('2026-03-15', '09:00', '10:00')


def test_same_minute_photos_do_not_make_a_day_long_block(model):
    e = entry('', at('13:00'), at('13:00'))
    photo_events.sync_entry(e)
    assert events(e)[0]['end_time'] == '13:05'


def test_hand_edits_are_never_written_over(model):
    e = entry('', at('13:00'), at('14:00'))
    photo_events.sync_entry(e)
    db = get_db()
    db.execute("UPDATE calendar_events SET title='Mine', time='12:00' WHERE journal_id=?", (e,))
    db.execute("UPDATE journal_entries SET content='words', raw_content='words' WHERE id=?", (e,))
    photo(e, at('16:00'))
    photo_events.sync_entry(e)

    [event] = events(e)
    assert (event['title'], event['time'], event['end_time']) == ('Mine', '12:00', '14:00')
    assert event['description'] == 'We walked.'


def test_a_deleted_event_stays_deleted(model):
    e = entry('words', at('13:00'), at('14:00'))
    photo_events.sync_entry(e)
    get_db().execute('DELETE FROM calendar_events WHERE journal_id=?', (e,))
    get_db().execute("UPDATE journal_entries SET raw_content='new words' WHERE id=?", (e,))
    photo(e, at('16:00'))
    photo_events.sync_entry(e)
    assert events(e) == []


def test_removing_photos_removes_an_untouched_event(model):
    e = entry('', at('13:00'))
    second = photo(e, at('14:00'))
    photo_events.sync_entry(e)
    get_db().execute('DELETE FROM journal_attachments WHERE id=?', (second,))
    photo_events.sync_entry(e)
    assert events(e) == []


def test_deleting_the_entry_takes_its_untouched_events(model):
    e = entry('', at('13:00'), at('14:00'))
    photo_events.sync_entry(e)
    delete_journal_entry(get_db(), e)
    assert get_db().execute('SELECT COUNT(*) FROM calendar_events').fetchone()[0] == 0


def test_deleting_the_entry_keeps_an_edited_event(model):
    e = entry('', at('13:00'), at('14:00'))
    photo_events.sync_entry(e)
    get_db().execute("UPDATE calendar_events SET title='Mine'")
    delete_journal_entry(get_db(), e)
    [row] = get_db().execute('SELECT title, journal_id FROM calendar_events').fetchall()
    assert (row['title'], row['journal_id']) == ('Mine', None)


def test_an_entry_still_deletes_after_its_edited_event_lost_its_photos(model):
    """Removing a photo forgets the event (the ledger row goes) but keeps it,
    because the user renamed it, still linked to the entry. Deleting the entry
    must clear that link too, or the foreign key refuses the delete."""
    e = entry('', at('13:00'))
    second = photo(e, at('14:00'))
    photo_events.sync_entry(e)
    db = get_db()
    db.execute("UPDATE calendar_events SET title='Mine'")
    db.execute('DELETE FROM journal_attachments WHERE id=?', (second,))
    db.commit()
    photo_events.sync_entry(e)
    assert [ev['title'] for ev in events(e)] == ['Mine']

    delete_journal_entry(db, e)
    db.commit()
    [row] = db.execute('SELECT title, journal_id FROM calendar_events').fetchall()
    assert (row['title'], row['journal_id']) == ('Mine', None)
    assert db.execute('SELECT COUNT(*) FROM journal_entries WHERE id=?', (e,)).fetchone()[0] == 0


def test_a_capture_that_may_leave_the_journal_waits_for_autofile(model):
    e = entry('', at('13:00'), at('14:00'), auto_file=1)
    photo_events.sync_entry(e)
    assert events(e) == []
    get_db().execute(
        'INSERT INTO llm_jobs(id, kind, target_id, payload, status, created_at)'
        " VALUES (?,'journal.autofile',?,'{}','done',?)", (str(ULID()), e, at('14:00')))
    photo_events.sync_entry(e)
    assert len(events(e)) == 1


def test_times_land_even_while_the_model_is_paused(monkeypatch):
    from backend.ai.service import InferencePaused

    def paused(*a, **k):
        raise InferencePaused()

    monkeypatch.setattr(photo_events, 'chat_json', paused)
    monkeypatch.setattr(photo_events, 'is_ai_configured', lambda: True)
    e = entry('words', at('13:00'), at('14:00'))
    with pytest.raises(InferencePaused):
        photo_events.sync_entry(e)
    assert events(e)[0]['time'] == '13:00'


def test_an_uploaded_pair_of_photos_reaches_the_day_view(client, model, run_jobs_sync):
    import io

    e = client.post('/api/journal', json={'content': 'picnic by the lake'}).get_json()['id']
    for clock in ('12:00', '13:15'):
        response = client.post(f'/api/journal/{e}/attachments', data={
            'file': (io.BytesIO(b'\xff\xd8\xff\xd9'), 'p.jpg', 'image/jpeg'),
            'capturedAt': datetime.fromtimestamp(at(clock)).astimezone().isoformat(),
        })
        assert response.status_code == 201

    [event] = events(e)
    assert (event['time'], event['end_time'], event['title']) == (
        '12:00', '13:15', 'Walk in High Park')


def test_an_edit_made_on_the_phone_names_the_event(client, model, run_jobs_sync):
    e = entry('', at('13:00'), at('14:00'))
    photo_events.enqueue(e)
    assert events(e)[0]['title'] == 'Photos'
    page = client.get('/api/mobile/sync',
                      query_string={'collections': 'journal_entries'}).get_json()
    [change] = [c for c in page['changes'] if c['id'] == e]
    response = client.post('/api/mobile/operations', json={
        'id': str(ULID()), 'epoch': page['epoch'], 'collection': 'journal_entries',
        'recordId': e, 'baseRevision': change['revision'], 'action': 'update',
        'data': {'content': 'a walk'},
    })
    assert response.status_code == 200, response.get_json()
    assert events(e)[0]['title'] == 'Walk in High Park'

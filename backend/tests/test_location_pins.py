"""The day map's pins: journal entries, meals, purchases and calendar events,
each placed where the phone's trail was at that moment (backend/location/pins.py)."""
from datetime import datetime

import pytest

from backend.db.connection import get_db
from backend.location import days, ingest, pins

DAY = '2026-07-08'
NOW = datetime.fromisoformat('2026-07-20T12:00:00').timestamp()
VISIT = (43.66, -79.3832)


def at(date: str, hhmm: str) -> int:
    return int(datetime.fromisoformat(f'{date}T{hhmm}:00').timestamp())


@pytest.fixture(autouse=True)
def _no_tiles(monkeypatch, tmp_path):
    monkeypatch.setenv('LOCATION_TILE_URL', '')
    monkeypatch.setenv('LOCATION_ROOT', str(tmp_path / 'location'))


def _trail():
    ingest.ingest({'points': [
        {'id': 'fix-00000001', 'ts': at(DAY, '09:00'), 'latitude': 43.6532, 'longitude': -79.3832,
         'kind': 'fine', 'accuracy': 10},
        {'id': 'fix-00000002', 'ts': at(DAY, '09:02'), 'latitude': 43.655, 'longitude': -79.3832,
         'kind': 'fine', 'accuracy': 10},
        {'id': 'visit-00000001', 'ts': at(DAY, '10:00'), 'latitude': VISIT[0], 'longitude': VISIT[1],
         'kind': 'visit', 'accuracy': 10, 'departed': at(DAY, '12:00')},
    ]})


def _insert(sql: str, *args):
    get_db().execute(sql, args)
    get_db().commit()


def _journal(entry_id, ts, lat=None, lon=None, title='An entry'):
    _insert('INSERT INTO journal_entries (id, content, title, latitude, longitude, created_at, updated_at)'
            ' VALUES (?,?,?,?,?,?,?)', entry_id, 'text', title, lat, lon, ts, ts)


def _meal(meal_id, ts, lat=None, lon=None):
    _insert('INSERT INTO food_entries (id, dish, latitude, longitude, created_at, updated_at)'
            ' VALUES (?,?,?,?,?,?)', meal_id, 'Ramen', lat, lon, ts, ts)


def _purchase(log_id, ts):
    _insert('INSERT INTO spending_logs (id, date, merchant, amount_cents, created_at)'
            ' VALUES (?,?,?,?,?)', log_id, DAY, 'Corner shop', 1250, ts)


def _event(event_id, date, time, repeat=None, all_day=0, title='Dentist'):
    _insert('INSERT INTO calendar_events (id, title, date, time, all_day, repeat_freq, created_at)'
            ' VALUES (?,?,?,?,?,?,?)', event_id, title, date, time, all_day, repeat, 0)


def day_pins():
    return pins.day_pins(DAY, NOW)


def test_an_entry_is_placed_by_the_trail_not_its_own_fix():
    _trail()
    _journal('E1', at(DAY, '11:00'), lat=10.0, lon=10.0)  # a stale device fix, far away
    [pin] = day_pins()
    assert (pin.kind, pin.id, pin.coord, pin.label) == ('journal', 'E1', VISIT, 'An entry')


def test_the_rows_own_fix_is_the_fallback_when_the_trail_has_nothing_near():
    _trail()
    _journal('E1', at(DAY, '20:00'), lat=43.7, lon=-79.4)
    _meal('M1', at(DAY, '20:30'))  # nothing near, nothing of its own: no pin
    assert [(p.id, p.coord) for p in day_pins()] == [('E1', (43.7, -79.4))]


def test_meals_purchases_and_events_are_pinned_alongside_entries():
    _trail()
    _journal('E1', at(DAY, '09:01'))
    _meal('M1', at(DAY, '10:30'))
    _purchase('S1', at(DAY, '11:00'))
    _event('C1', DAY, '11:30')
    got = day_pins()
    assert [(p.kind, p.id) for p in got] == [('journal', 'E1'), ('food', 'M1'),
                                            ('spending', 'S1'), ('calendar', f'C1@{DAY}')]
    assert got[2].label == 'Corner shop · $12.50'
    assert all(p.coord == VISIT for p in got[1:])
    assert pins.counts(got) == {'journal': 1, 'food': 1, 'spending': 1, 'calendar': 1}


def test_calendar_occurrences_follow_the_4am_day_and_skip_what_has_no_moment():
    _trail()
    _event('DAILY', '2026-07-01', '10:15', repeat='daily')  # its occurrence that day
    _event('ALLDAY', DAY, None, all_day=1)
    _event('UNTIMED', DAY, None)
    _event('EARLY', DAY, '03:00')            # the previous 4am day
    _event('LATE', '2026-07-09', '01:00')    # still this 4am day (no trail near: no pin)
    got = day_pins()
    assert [p.id for p in got] == [f'DAILY@{DAY}']
    later = pins.pins_between(at(DAY, '04:00'), at('2026-07-09', '04:00'), NOW)
    assert [p.id for p in later] == [f'DAILY@{DAY}']


def test_an_event_still_to_come_is_not_pinned():
    _trail()
    _event('C1', DAY, '11:30')
    assert pins.day_pins(DAY, at(DAY, '11:00')) == []
    assert len(pins.day_pins(DAY, at(DAY, '11:31'))) == 1


def test_rows_that_are_not_the_users_moment_are_skipped():
    _trail()
    _journal('PR', at(DAY, '11:00'))
    _insert("INSERT INTO merged_prs (repo, number, title, url, merged_at, entry_id, created_at)"
            " VALUES ('o/r', 1, 't', 'u', 0, 'PR', 0)")
    _event('WORK', DAY, '10:00', title='At Office')
    _insert("INSERT INTO work_attendance (day_key, event_id, created_event, place_name, updated_at)"
            " VALUES (?, 'WORK', 1, 'Office', 0)", DAY)
    assert day_pins() == []


def test_the_card_counts_each_kind_and_the_picture_moves_with_a_new_pin(monkeypatch):
    _trail()
    _journal('E1', at(DAY, '09:01'))
    first = days.journal_days()[0]
    assert first['pinCounts'] == {'journal': 1, 'food': 0, 'spending': 0, 'calendar': 0}
    _meal('M1', at(DAY, '10:30'))
    second = days.journal_days()[0]
    assert second['pinCounts']['food'] == 1
    assert second['imageUrl'] != first['imageUrl']
    assert days.version(DAY) in second['imageUrl']


def test_the_map_draws_every_kind(client):
    _trail()
    _journal('E1', at(DAY, '09:01'))
    _meal('M1', at(DAY, '10:30'))
    _purchase('S1', at(DAY, '11:00'))
    _event('C1', DAY, '11:30')
    res = client.get(days.journal_days()[0]['imageUrl'])
    assert res.status_code == 200 and res.mimetype == 'image/png'

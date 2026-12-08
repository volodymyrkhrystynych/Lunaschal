"""The Surface wall dashboard: its mode, its one read, and what display mode
keeps off the wall."""
import json
import time
from datetime import date, datetime, timedelta

import pytest
from ulid import ULID

from backend import auth
from backend import app as app_module
from backend.day_boundary import day_bounds, day_key_for
from backend.db.connection import get_db
from backend.place_roles import assign
from backend.wall import payload, trends, weather

SECRET = 'Dentist about the private thing'


@pytest.fixture(autouse=True)
def fresh_caches():
    weather.clear_cache()
    trends.clear_cache()
    yield
    weather.clear_cache()
    trends.clear_cache()


def _forecast(now: float | None = None, *, precip=(0,) * 24, codes=None) -> dict:
    """A fake Open-Meteo forecast whose hours start at the current hour."""
    now = time.time() if now is None else now
    hour0 = int(datetime.fromtimestamp(now).replace(minute=0, second=0, microsecond=0).timestamp())
    codes = codes or [3] * len(precip)
    today = datetime.fromtimestamp(now).date()
    return {
        'current': {'temperature_c': 4.2, 'apparent_c': 1.0, 'humidity_pct': 82,
                    'weather_code': codes[0], 'is_day': 1},
        'hours': [{'hour_ts': hour0 + i * 3600, 'temperature_c': 4.0, 'precip_pct': p,
                   'weather_code': codes[i], 'is_day': 1} for i, p in enumerate(precip)],
        'days': [{'day': (today + timedelta(days=i)).isoformat(), 'weather_code': 61 if i == 1 else 3,
                  'max_c': 6.0 + i, 'min_c': -1.0, 'precip_pct': 70 if i == 1 else 10}
                 for i in range(6)],
    }


@pytest.fixture
def forecast(monkeypatch):
    calls = []

    def fake(lat, lon):
        calls.append((lat, lon))
        return _forecast()

    monkeypatch.setattr('backend.wall.weather.fetch.fetch_forecast', fake)
    return calls


def _home(lat=43.65, lon=-79.38):
    db = get_db()
    db.execute('INSERT INTO saved_places (id, name, latitude, longitude, radius_m, created_at, updated_at)'
               " VALUES ('HOME', 'Home', ?, ?, 150, 0, 0)", (lat, lon))
    db.commit()
    assign(db, 'home', 'HOME', '2026-01-01')


def _private_rows():
    """One row in every private source the standard wall reads."""
    db = get_db()
    now = int(time.time())
    today = day_key_for()
    db.execute('INSERT INTO journal_entries(id, content, created_at, updated_at) VALUES (?,?,?,?)',
               (str(ULID()), SECRET, now, now))
    db.execute("INSERT INTO todos(id, title, list, created_at, updated_at) VALUES (?,?, 'todo', ?, ?)",
               (str(ULID()), SECRET, now, now))
    db.execute('INSERT INTO calendar_events(id, title, date, time, created_at) VALUES (?,?,?,?,?)',
               (str(ULID()), SECRET, today, '10:00', now))
    db.execute('INSERT INTO daily_tasks(id, title, position, created_at, updated_at) VALUES (?,?,?,?,?)',
               ('H1', SECRET, 0, now, now))
    db.execute('INSERT INTO daily_task_completions(id, task_id, date, created_at) VALUES (?,?,?,?)',
               (str(ULID()), 'H1', today, now))
    conv = str(ULID())
    db.execute('INSERT INTO conversations(id, title, day_key, created_at, updated_at) VALUES (?,?,?,?,?)',
               (conv, None, today, now, now))
    db.execute("INSERT INTO messages(id, conversation_id, role, content, metadata, created_at)"
               " VALUES (?,?,'assistant',?,?,?)",
               (str(ULID()), conv, f'**Good morning.** {SECRET}.\n\nMore detail.',
                json.dumps({'briefing': True}), now))
    db.commit()


# --- mode -----------------------------------------------------------------------

def test_mode_defaults_to_standard_and_round_trips(client):
    assert client.get('/api/wall/settings').get_json() == {'mode': 'standard'}
    assert client.patch('/api/wall/settings', json={'mode': 'display'}).get_json() == {'mode': 'display'}
    assert client.get('/api/wall/settings').get_json() == {'mode': 'display'}
    assert client.get('/api/wall').get_json()['mode'] == 'display'


@pytest.mark.parametrize('body', [{'mode': 'party'}, {}, {'mode': None}])
def test_an_unknown_mode_is_refused_and_changes_nothing(client, body):
    assert client.patch('/api/wall/settings', json=body).status_code == 400
    assert client.get('/api/wall/settings').get_json() == {'mode': 'standard'}


# --- what each mode carries ---------------------------------------------------

def test_display_mode_payload_never_contains_private_data(client, forecast):
    _home()
    _private_rows()
    client.patch('/api/wall/settings', json={'mode': 'display'})
    res = client.get('/api/wall')
    body = res.get_json()
    assert set(body) == payload.DISPLAY_KEYS
    assert body['weather']['available'] is True
    assert SECRET not in res.get_data(as_text=True)


def test_standard_mode_carries_every_section(client, forecast):
    _home()
    _private_rows()
    body = client.get('/api/wall').get_json()
    assert set(body) == payload.DISPLAY_KEYS | {'trends', 'briefing', 'events', 'todos', 'habits', 'status'}
    assert body['briefing'] == f'Good morning. {SECRET}.'
    assert body['events']['today'] == [{'title': SECRET, 'time': '10:00', 'endTime': None, 'allDay': False}]
    assert body['todos'] == {'items': [SECRET], 'total': 1}
    habit = body['habits'][0]
    assert habit['name'] == SECRET and habit['doneToday'] is True
    assert len(habit['days']) == payload.HABIT_DAYS and habit['days'][-1] == 1
    journal = next(r for r in body['trends'] if r['key'] == 'journal')
    assert len(journal['values']) == trends.WEEKS and journal['values'][-1] == 1


def test_switching_back_to_standard_restores_the_sections(client, forecast):
    client.patch('/api/wall/settings', json={'mode': 'display'})
    client.patch('/api/wall/settings', json={'mode': 'standard'})
    assert 'todos' in client.get('/api/wall').get_json()


def test_display_code_is_shown_in_both_modes_only_in_network_mode(client, forecast, monkeypatch):
    db = get_db()
    db.execute("UPDATE settings SET network_code='123456'")
    db.commit()
    assert client.get('/api/wall').get_json()['displayCode'] is None
    monkeypatch.setattr(auth, 'NETWORK_MODE', True)
    for mode in payload.MODES:
        client.patch('/api/wall/settings', json={'mode': mode})
        assert client.get('/api/wall').get_json()['displayCode'] == '123456'


def test_network_mode_auth_covers_the_wall_api_but_not_the_page(client, monkeypatch):
    monkeypatch.setattr(auth, 'NETWORK_MODE', True)
    monkeypatch.setattr(auth, 'is_localhost', lambda request: False)
    remote = app_module.create_app().test_client()
    assert remote.get('/api/wall').status_code == 401
    assert remote.patch('/api/wall/settings', json={'mode': 'display'}).status_code == 401
    assert remote.get('/wall').status_code == 200


# --- weather ---------------------------------------------------------------------

def test_weather_is_for_home_not_the_trail(client, forecast):
    _home(43.65, -79.38)
    from backend.weather import sync
    sync.record_location(get_db(), day_key_for(), 10.0, 20.0, 'geolocation')
    w = client.get('/api/wall').get_json()['weather']
    assert forecast == [(43.65, -79.38)]
    assert w['location']['source'] == 'home'


def test_weather_falls_back_to_the_default_location(client, forecast):
    client.patch('/api/settings/ai', json={'weatherDefaultLat': 1.0, 'weatherDefaultLon': 2.0})
    assert client.get('/api/wall').get_json()['weather']['location']['source'] == 'default'


def test_no_location_means_no_weather(client, forecast):
    assert client.get('/api/wall').get_json()['weather'] is None
    assert forecast == []


def test_forecast_is_cached_and_a_failed_refresh_serves_the_last_one_stale(client, monkeypatch):
    _home()
    db = get_db()
    calls = []

    def ok(lat, lon):
        calls.append(1)
        return _forecast()

    monkeypatch.setattr('backend.wall.weather.fetch.fetch_forecast', ok)
    now = time.time()
    assert weather.for_wall(db, now)['stale'] is False
    weather.for_wall(db, now + 60)
    assert len(calls) == 1

    def broken(lat, lon):
        raise RuntimeError('offline')

    monkeypatch.setattr('backend.wall.weather.fetch.fetch_forecast', broken)
    later = weather.for_wall(db, now + weather.TTL + 1)
    assert later['available'] is True and later['stale'] is True


def test_a_first_fetch_that_fails_is_unavailable_not_an_error(client, monkeypatch):
    _home()
    monkeypatch.setattr('backend.wall.weather.fetch.fetch_forecast',
                        lambda lat, lon: (_ for _ in ()).throw(RuntimeError('offline')))
    res = client.get('/api/wall')
    assert res.status_code == 200
    assert res.get_json()['weather']['available'] is False


def test_shape_reads_high_low_and_the_next_days():
    now = time.time()
    w = weather.shape(_forecast(now), now)
    assert w['today'] == {'high': 6.0, 'low': -1.0}
    assert w['now']['humidityWord'] == 'high'
    assert len(w['hours']) == weather.HOURS_AHEAD
    assert [d['day'] for d in w['days']][0] > datetime.fromtimestamp(now).date().isoformat()
    assert w['tomorrow'] == 'Tomorrow: light rain, high 7°'


def _hours(precip, codes=None, temps=None):
    base = 1_800_000_000 - 1_800_000_000 % 3600
    codes = codes or [3] * len(precip)
    temps = temps or [5.0] * len(precip)
    return [{'hour_ts': base + i * 3600, 'precip_pct': p, 'weather_code': c, 'temperature_c': t}
            for i, (p, c, t) in enumerate(zip(precip, codes, temps))]


def _clock(hours, i):
    return f'{datetime.fromtimestamp(hours[i]["hour_ts"]).hour}:00'


def test_summary_says_when_rain_stops():
    hours = _hours([80, 60, 10, 0], codes=[61, 61, 3, 3])
    assert weather.summarize(hours) == f'Light rain until about {_clock(hours, 2)}'


def test_summary_says_when_rain_starts_and_calls_it_snow_below_freezing():
    hours = _hours([0, 10, 70], temps=[-3.0, -3.0, -3.0])
    assert weather.summarize(hours) == f'Snow likely from about {_clock(hours, 2)}'


def test_summary_of_a_dry_stretch():
    assert weather.summarize(_hours([0, 5, 10])) == 'Dry for the next 3 hours'


def test_summary_of_a_wet_stretch_with_no_end():
    assert weather.summarize(_hours([90, 90], codes=[63, 63])) == 'Rain for the next 2 hours'


# --- trends -----------------------------------------------------------------------

def test_trend_rows_with_no_data_are_left_out(client):
    assert trends.compute(get_db()) == []


def test_workouts_are_counted_per_week(client):
    db = get_db()
    today = date.fromisoformat(day_key_for())
    for d in (today, today, today - timedelta(weeks=1)):
        db.execute("INSERT INTO workout_sessions(id, date, location_type, created_at, updated_at)"
                   " VALUES (?,?, 'gym', 0, 0)", (str(ULID()), d.isoformat()))
    db.commit()
    row = next(r for r in trends.compute(db) if r['key'] == 'workouts')
    assert row['values'][-2:] == [1, 2]


def test_sleep_is_a_weekly_mean_and_none_for_a_week_without_nights(client, monkeypatch):
    import backend.apple_health.nights as nights
    today = day_key_for()
    monkeypatch.setattr(nights, 'samples_for_day', lambda day: day)
    monkeypatch.setattr(nights, 'sleep_summary',
                        lambda day, s: {'asleepMinutes': 420 if day == today else None})
    first = date.fromisoformat(today) - timedelta(weeks=trends.WEEKS)
    row = trends.sleep_row(get_db(), first, date.fromisoformat(today))
    assert row['values'][-1] == 7.0
    assert row['values'][0] is None


def test_lifestyle_trends_route_still_counts_through_the_lifted_query(client):
    db = get_db()
    now = int(time.time())
    db.execute('INSERT INTO journal_entries(id, content, created_at, updated_at) VALUES (?,?,?,?)',
               (str(ULID()), 'x', now, now))
    db.commit()
    weeks = client.get('/api/lifestyle/trends?weeks=1').get_json()['weeks']
    assert weeks[-1]['journalEntries'] == 1
    assert weeks[-1]['applications'] == 0


# --- the page ----------------------------------------------------------------------

def test_the_page_is_served_at_wall(client):
    res = client.get('/wall')
    assert res.status_code == 200
    assert b'/api/wall' in res.data
    assert res.headers['Cache-Control'] == 'no-cache'


def test_radar_base_is_served_from_wall_root_or_404(client, tmp_path, monkeypatch):
    monkeypatch.setenv('WALL_ROOT', str(tmp_path))
    assert client.get('/wall/radar-base.jpg').status_code == 404
    (tmp_path / 'radar-base.jpg').write_bytes(b'\xff\xd8jpeg')
    res = client.get('/wall/radar-base.jpg')
    assert res.status_code == 200 and res.data == b'\xff\xd8jpeg'
    res.close()


def test_fetch_forecast_parses_open_meteo(monkeypatch):
    from backend.weather import fetch

    class FakeResponse:
        def raise_for_status(self):
            pass

        def json(self):
            return {
                'current': {'temperature_2m': 3.5, 'apparent_temperature': 0.5,
                            'relative_humidity_2m': 70, 'weather_code': 61, 'is_day': 0},
                'hourly': {'time': ['2026-12-07T21:00', '2026-12-07T22:00'],
                           'temperature_2m': [3.5, 3.0], 'precipitation_probability': [80, 20],
                           'weather_code': [61, 3], 'is_day': [0, 0]},
                'daily': {'time': ['2026-12-07'], 'weather_code': [61],
                          'temperature_2m_max': [6.0], 'temperature_2m_min': [-1.0],
                          'precipitation_probability_max': [85]},
            }

    seen = {}

    def get(url, params, timeout):
        seen.update(params)
        return FakeResponse()

    monkeypatch.setattr('backend.weather.fetch.requests.get', get)
    out = fetch.fetch_forecast(43.6, -79.4)
    assert 'precipitation_probability' in seen['hourly']
    assert out['current'] == {'temperature_c': 3.5, 'apparent_c': 0.5, 'humidity_pct': 70,
                              'weather_code': 61, 'is_day': 0}
    assert [h['precip_pct'] for h in out['hours']] == [80, 20]
    assert out['hours'][1]['hour_ts'] - out['hours'][0]['hour_ts'] == 3600
    assert out['days'] == [{'day': '2026-12-07', 'weather_code': 61, 'max_c': 6.0,
                            'min_c': -1.0, 'precip_pct': 85}]

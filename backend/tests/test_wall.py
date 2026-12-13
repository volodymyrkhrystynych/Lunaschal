"""The wall dashboard's page and payload (backend/wall.py, backend/routes/wall.py).

Open-Meteo is never contacted: `backend.weather.fetch.fetch_hourly` is replaced
per test, and conftest's `no_open_meteo` refuses the HTTP call underneath it.
"""
import time
from datetime import date, datetime, timedelta

import pytest

import backend.app as app_module
from backend import auth, wall
from backend.day_boundary import day_bounds, day_key_for
from backend.db.connection import get_db

SECRET = 'wall-display-secret'
BEARER = {'Authorization': f'Bearer {SECRET}'}
HOME = (43.70, -79.40)


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setenv('WALL_TOKEN', SECRET)
    wall.reset()
    yield
    wall.reset()


def _hours(start_ts, n=48, temp=5.0, code=3, chance=None):
    return [{'hour_ts': start_ts + 3600 * i, 'weather_code': code, 'temperature_c': temp + (i % 24) / 4,
             'apparent_c': temp - 2, 'humidity_pct': 70, 'precip_prob_pct': chance}
            for i in range(n)]


def _set_home(db, lat=HOME[0], lon=HOME[1]):
    from backend.place_roles import assign
    now = int(time.time())
    db.execute("INSERT INTO saved_places(id, name, latitude, longitude, created_at, updated_at)"
               " VALUES ('home1', 'Flat', ?, ?, ?, ?)", (lat, lon, now, now))
    db.commit()
    assign(db, 'home', 'home1')


def _today():
    return day_key_for()


# ------------------------------------------------------------- the routes

def test_the_payload_needs_the_wall_token(client, monkeypatch):
    assert client.get('/api/wall').status_code == 401
    assert client.get('/api/wall', headers={'Authorization': 'Bearer nope'}).status_code == 401
    assert client.get('/api/wall', headers=BEARER).status_code == 200
    monkeypatch.delenv('WALL_TOKEN')
    # No token configured: off, not open.
    assert client.get('/api/wall', headers=BEARER).status_code == 401
    assert client.get('/api/wall', headers={'Authorization': 'Bearer '}).status_code == 401


def test_in_network_mode_the_token_not_a_session_opens_it(client, monkeypatch):
    monkeypatch.setattr(auth, 'NETWORK_MODE', True)
    monkeypatch.setattr(auth, 'is_localhost', lambda request: False)
    remote = app_module.create_app().test_client()
    assert remote.get('/api/tasks').status_code == 401        # the rest stays closed
    assert remote.get('/api/wall').status_code == 401
    assert remote.get('/api/wall', headers=BEARER).status_code == 200
    page = remote.get('/wall')                                 # the page holds no data
    assert page.status_code == 200
    assert b'Wall Dashboard' in page.data
    assert page.headers['Cache-Control'] == 'no-cache'


def test_the_token_reads_nothing_else(client, monkeypatch):
    monkeypatch.setattr(auth, 'NETWORK_MODE', True)
    monkeypatch.setattr(auth, 'is_localhost', lambda request: False)
    remote = app_module.create_app().test_client()
    for path in ('/api/tasks', '/api/tasks/todos', '/api/journal', '/api/lifestyle/trends'):
        assert remote.get(path, headers=BEARER).status_code == 401, path


def test_radar_base_is_machine_local(client, monkeypatch, tmp_path):
    monkeypatch.delenv('WALL_RADAR_BASE', raising=False)
    monkeypatch.setattr('backend.routes.wall.RADAR_BASE', str(tmp_path / 'absent.jpg'))
    assert client.get('/wall/radar-base.jpg').status_code == 404
    img = tmp_path / 'base.jpg'
    img.write_bytes(b'\xff\xd8\xff\xe0jpeg')
    monkeypatch.setenv('WALL_RADAR_BASE', str(img))
    got = client.get('/wall/radar-base.jpg')
    assert got.status_code == 200 and got.data.startswith(b'\xff\xd8')


def test_radar_base_default_is_relative_to_the_working_directory(client, monkeypatch, tmp_path):
    # Production uses the relative default; send_file alone resolved it
    # against backend/ and 500'd while the file sat in ./data/wall/.
    monkeypatch.delenv('WALL_RADAR_BASE', raising=False)
    (tmp_path / 'data' / 'wall').mkdir(parents=True)
    (tmp_path / 'data' / 'wall' / 'radar-base.jpg').write_bytes(b'\xff\xd8\xff\xe0jpeg')
    monkeypatch.chdir(tmp_path)
    got = client.get('/wall/radar-base.jpg')
    assert got.status_code == 200 and got.data.startswith(b'\xff\xd8')


def test_the_payload_has_only_what_belongs_on_a_wall(client):
    body = client.get('/api/wall', headers=BEARER).get_json()
    assert set(body) == {'generatedAt', 'day', 'weather', 'events', 'tomorrow', 'todos',
                         'habits', 'trends', 'briefing'}
    assert body['day'] == _today()
    assert client.get('/api/wall', headers=BEARER).headers['Cache-Control'] == 'no-store'


# ------------------------------------------------------------- weather

def test_weather_is_for_home_and_never_stored(client, monkeypatch):
    db = get_db()
    _set_home(db)
    asked = []

    def fake(lat, lon, past_days=1):
        asked.append((lat, lon))
        return _hours(day_bounds(_today())[0] - 3600)

    monkeypatch.setattr('backend.weather.fetch.fetch_hourly', fake)
    body = client.get('/api/wall', headers=BEARER).get_json()
    assert asked == [HOME]
    assert body['weather']['tempC'] is not None
    assert db.execute('SELECT COUNT(*) FROM lifestyle_weather_hours').fetchone()[0] == 0
    # Cached: a second poll within the TTL does not fetch again.
    client.get('/api/wall', headers=BEARER)
    assert asked == [HOME]


def test_no_home_and_no_default_means_no_weather_not_an_error(client, monkeypatch):
    monkeypatch.setattr('backend.weather.fetch.fetch_hourly',
                        lambda *a, **k: pytest.fail('nowhere to fetch for'))
    body = client.get('/api/wall', headers=BEARER).get_json()
    assert body['weather'] is None


def test_a_failed_fetch_keeps_the_last_forecast(client, monkeypatch):
    _set_home(get_db())
    monkeypatch.setattr('backend.weather.fetch.fetch_hourly',
                        lambda *a, **k: _hours(day_bounds(_today())[0]))
    first = wall.weather(get_db(), time.time())

    def down(*a, **k):
        raise RuntimeError('offline')

    monkeypatch.setattr('backend.weather.fetch.fetch_hourly', down)
    later = wall.weather(get_db(), time.time() + wall.WEATHER_TTL + 1)
    assert later is not None and later['highC'] == first['highC']


def test_summary_uses_the_chance_of_rain_when_the_forecast_has_one():
    now = day_bounds(_today())[0] + 6 * 3600          # 10:00
    hours = _hours(now - 2 * 3600, code=61, chance=80)
    w = wall.summarize_weather(hours, now)
    assert w['chanceFromForecast'] is True
    assert w['hours'][0][2] == 80
    assert len(w['hours']) == 14
    assert w['condition'] == 'light rain'
    assert w['say'].startswith('Light rain for the rest of the day')
    assert w['sayTomorrow'].startswith('Tomorrow: light rain')


def test_without_a_chance_the_bars_come_from_the_condition():
    now = day_bounds(_today())[0] + 6 * 3600
    dry = wall.summarize_weather(_hours(now, code=2), now)
    assert dry['chanceFromForecast'] is False
    assert all(h[2] == 0 for h in dry['hours'])
    assert dry['say'].startswith('Dry for the rest of the day')
    wet = wall.summarize_weather(_hours(now, code=63), now)
    assert all(h[2] == 70 for h in wet['hours'])


def test_rain_that_stops_says_when():
    now = day_bounds(_today())[0] + 6 * 3600
    hours = _hours(now, code=2, chance=0)
    for h in hours[:3]:
        h.update(weather_code=63, precip_prob_pct=90)
    w = wall.summarize_weather(hours, now)
    stop = datetime.fromtimestamp(hours[3]['hour_ts']).hour
    assert w['say'] == f'Rain until about {stop}'


def test_high_and_low_cover_today_only():
    start = day_bounds(_today())[0]
    hours = [{'hour_ts': start + 3600 * i, 'weather_code': 0,
              'temperature_c': 30.0 if i >= 24 else float(i), 'humidity_pct': 50}
             for i in range(48)]
    w = wall.summarize_weather(hours, start + 3600)
    assert (w['lowC'], w['highC']) == (0, 23)
    assert w['feelsC'] is None


# ------------------------------------------------------------- lists

def test_todos_are_open_ones_from_the_todo_list_clipped_and_capped(client):
    db = get_db()
    for i in range(15):
        db.execute("INSERT INTO todos(id, title, list, done, created_at, updated_at)"
                   " VALUES (?, ?, 'todo', 0, ?, ?)", (f't{i:02}', f'Task {i}', i, i))
    db.execute("INSERT INTO todos(id, title, list, done, created_at, updated_at)"
               " VALUES ('done', 'Finished', 'todo', 1, 0, 0)")
    db.execute("INSERT INTO todos(id, title, list, done, created_at, updated_at)"
               " VALUES ('long', ?, 'todo', 0, -1, -1)", ('x' * 100,))
    db.commit()
    got = wall.todos(db)
    assert len(got) == wall.MAX_TODOS
    assert got[0] == 'x' * 59 + '…'
    assert 'Finished' not in got


def test_habits_show_two_weeks_with_excused_days(client):
    db = get_db()
    today = _today()
    day = lambda n: (date.fromisoformat(today) - timedelta(days=n)).isoformat()
    db.execute("INSERT INTO daily_tasks(id, title, position, created_at, updated_at)"
               " VALUES ('h1', 'Ten minutes of chores around the flat', 0, 0, 0)")
    for n in (0, 1, 3):
        db.execute("INSERT INTO daily_task_completions(id, task_id, date, created_at)"
                   " VALUES (?, 'h1', ?, 0)", (f'c{n}', day(n)))
    db.execute("INSERT INTO day_excuses(id, day, kind, target_kind, target_id, reason, created_at)"
               " VALUES ('e1', ?, 'external', 'habit', 'h1', 'away', 0)", (day(2),))
    db.commit()
    [[name, streak, done_today, strip]] = wall.habits(db, today)
    assert name == 'Ten minutes of ch…'
    assert done_today == 1
    assert strip[-4:] == [1, 2, 1, 1]       # 3 days ago done, 2 excused, yesterday, today
    assert len(strip) == wall.HABIT_DAYS
    assert streak == 3


def test_events_put_all_day_first_then_by_time(client):
    db = get_db()
    today = _today()
    rows = [('a', 'Dentist', '10:00', 0), ('b', 'Standup', '09:00', 0), ('c', 'Holiday', None, 1)]
    for i, title, t, all_day in rows:
        db.execute("INSERT INTO calendar_events(id, title, date, time, all_day, created_at)"
                   " VALUES (?, ?, ?, ?, ?, 0)", (i, title, today, t, all_day))
    db.commit()
    assert wall.events(db, today) == [['All day', 'Holiday'], ['09:00', 'Standup'], ['10:00', 'Dentist']]


# ------------------------------------------------------------- trends

def test_trends_are_six_rows_of_thirteen_weeks(client):
    db = get_db()
    today = _today()
    db.execute("INSERT INTO workout_sessions(id, date, location_type, duration_minutes, created_at, updated_at)"
               " VALUES ('w1', ?, 'outside', 90, 0, 0)", (today,))
    db.execute("INSERT INTO workout_sessions(id, date, location_type, duration_minutes, created_at, updated_at)"
               " VALUES ('w2', ?, 'goodlife_alone', 60, 0, 0)", (today,))
    db.execute("INSERT INTO journal_entries(id, content, created_at, updated_at) VALUES ('j1', 'x', ?, ?)",
               (int(time.time()), int(time.time())))
    db.commit()
    rows = {name: (unit, values) for name, unit, values in wall.trends(db, today, time.time())}
    assert list(rows) == ['Sleep', 'Focus', 'Outside', 'Workouts', 'Journal', 'Applications']
    assert all(len(v) == wall.TREND_WEEKS for _, v in rows.values())
    assert rows['Outside'][1][-1] == 1.5
    assert rows['Workouts'][1][-1] == 1
    assert rows['Journal'][1][-1] == 1
    assert rows['Sleep'][1][-1] == 0          # no Health data is zeros, not an error


def test_one_broken_trend_source_zeroes_only_its_row(client, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError('no health samples table')

    monkeypatch.setattr('backend.apple_health.nights.samples_for_day', broken)
    rows = {r[0]: r[2] for r in wall.trends(get_db(), _today(), time.time())}
    assert rows['Sleep'] == [0] * wall.TREND_WEEKS
    assert len(rows['Journal']) == wall.TREND_WEEKS


def test_one_broken_section_leaves_the_rest(client, monkeypatch):
    def broken(*a, **k):
        raise RuntimeError('boom')

    monkeypatch.setattr(wall, 'todos', broken)
    body = client.get('/api/wall', headers=BEARER).get_json()
    assert body['todos'] == []
    assert len(body['trends']) == 6


def test_the_lifestyle_chart_reads_the_same_counts(client):
    db = get_db()
    db.execute("INSERT INTO journal_entries(id, content, created_at, updated_at) VALUES ('j1', 'x', ?, ?)",
               (int(time.time()), int(time.time())))
    db.commit()
    weeks = client.get('/api/lifestyle/trends?weeks=13').get_json()['weeks']
    wall_row = next(r for r in wall.trends(db, _today(), time.time()) if r[0] == 'Journal')
    assert [w['journalEntries'] for w in weeks] == wall_row[2]


# ------------------------------------------------------------- briefing

def test_briefing_names_the_first_timed_event():
    payload = {'events': [['All day', 'Holiday'], ['09:00', 'Standup']], 'habits': []}
    assert wall.briefing(get_db(), _today(), payload).endswith('Standup at 09:00.')
    assert wall.briefing(get_db(), _today(), {'events': [], 'habits': []}).endswith(
        'Nothing on the calendar.')


def test_the_fetcher_reads_the_chance_of_rain_and_tolerates_its_absence(monkeypatch):
    from backend.weather import fetch

    def payload(with_chance):
        hourly = {'time': ['2026-12-12T10:00', '2026-12-12T11:00'], 'temperature_2m': [1, 2],
                  'relative_humidity_2m': [80, 81], 'weather_code': [61, 3]}
        if with_chance:
            hourly['precipitation_probability'] = [85, 10]

        class R:
            def raise_for_status(self):
                pass

            def json(self):
                return {'hourly': hourly}
        return R()

    asked = {}

    def get(url, params, timeout):
        asked.update(params)
        return payload(True)

    monkeypatch.setattr('backend.weather.fetch.requests.get', get)
    assert [h['precip_prob_pct'] for h in fetch.fetch_hourly(1, 2)] == [85, 10]
    assert 'precipitation_probability' in asked['hourly']
    monkeypatch.setattr('backend.weather.fetch.requests.get', lambda *a, **k: payload(False))
    assert [h['precip_prob_pct'] for h in fetch.fetch_hourly(1, 2)] == [None, None]


# ------------------------------------------------------------- review fixes

def test_a_failed_fetch_backs_off_and_an_old_forecast_is_dropped(client, monkeypatch):
    _set_home(get_db())
    start = day_bounds(_today())[0]
    calls = []

    def ok(*a, **k):
        calls.append('ok')
        return _hours(start)

    def down(*a, **k):
        calls.append('down')
        raise RuntimeError('offline')

    monkeypatch.setattr('backend.weather.fetch.fetch_hourly', ok)
    t0 = time.time()
    assert wall.weather(get_db(), t0) is not None
    monkeypatch.setattr('backend.weather.fetch.fetch_hourly', down)
    t1 = t0 + wall.WEATHER_TTL + 1
    assert wall.weather(get_db(), t1) is not None           # last forecast, still young
    assert wall.weather(get_db(), t1 + 60) is not None      # backing off: no second try
    assert calls == ['ok', 'down']
    assert wall.weather(get_db(), t1 + wall.WEATHER_RETRY + 1) is not None
    assert calls == ['ok', 'down', 'down']
    # Past WEATHER_MAX_AGE the old forecast is not passed off as now.
    assert wall.weather(get_db(), t0 + wall.WEATHER_MAX_AGE + 1) is None


def test_the_current_hour_is_judged_by_its_condition():
    now = day_bounds(_today())[0] + 6 * 3600
    hours = _hours(now, code=61, chance=40)     # raining now, a low chance
    w = wall.summarize_weather(hours, now)
    assert w['condition'] == 'light rain'
    assert not w['say'].startswith('Dry')


def test_hand_entered_sleep_counts_when_health_has_no_night(client):
    db = get_db()
    today = _today()
    bed = day_bounds(today)[0] - 5 * 3600        # 23:00 the evening before
    db.execute("INSERT INTO sleep_logs(id, date, sleep_at, created_at, updated_at) VALUES ('s1', ?, ?, 0, 0)",
               (wall._shift(today, -1), bed))
    db.execute("INSERT INTO sleep_logs(id, date, wake_at, created_at, updated_at) VALUES ('s2', ?, ?, 0, 0)",
               (today, bed + 7 * 3600 + 1800))
    db.commit()
    assert wall.night_minutes(db, today) == 450
    assert wall.briefing(db, today, {'events': [], 'habits': []}).startswith('Slept 7.5 h.')
    assert wall.night_minutes(db, wall._shift(today, -3)) is None


def test_past_days_are_computed_once_a_day(client, monkeypatch):
    seen = []
    real = wall.night_minutes

    def counting(db, day):
        seen.append(day)
        return real(db, day)

    monkeypatch.setattr(wall, 'night_minutes', counting)
    db, today, now = get_db(), _today(), time.time()
    wall.trends(db, today, now)
    first = len(seen)
    assert first > 80                                   # ~13 weeks of nights
    wall.trends(db, today, now + wall.TRENDS_TTL + 1)   # rebuilt, same day
    assert seen[first:] == [today]                      # only today again


def test_todos_put_what_is_due_and_important_first(client):
    db = get_db()
    rows = [('old', 'Old one', None, 3, 1), ('due', 'Due soon', 2_000_000_000, 3, 9),
            ('top', 'High priority', None, 5, 8)]
    for i, title, due, prio, created in rows:
        db.execute("INSERT INTO todos(id, title, list, done, due, priority, created_at, updated_at)"
                   " VALUES (?, ?, 'todo', 0, ?, ?, ?, ?)", (i, title, due, prio, created, created))
    db.commit()
    assert wall.todos(db) == ['Due soon', 'High priority', 'Old one']

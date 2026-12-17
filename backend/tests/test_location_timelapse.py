"""The monthly timelapse (backend/location/timelapse.py): how time is spent,
what each frame shows, the files, the routes and the scheduler. Tiles are off;
the one real encode is skipped where ffmpeg isn't installed."""
import datetime as dt
import os
import shutil
import subprocess
from datetime import datetime

import pytest
from PIL import Image

from backend.day_boundary import day_key_for
from backend.db.connection import get_db
from backend.location import ingest, timelapse, timelapse_scheduler, trail
from backend.location.trail import Fix

MONTH = '2026-07'


def at(day: str, hhmm: str) -> int:
    return int(datetime.fromisoformat(f'{day}T{hhmm}:00').timestamp())


@pytest.fixture(autouse=True)
def _no_tiles(monkeypatch, tmp_path):
    monkeypatch.setenv('LOCATION_TILE_URL', '')
    monkeypatch.setenv('LOCATION_ROOT', str(tmp_path / 'location'))


def _walk(day: str, start='09:00', n=10):
    ingest.ingest({'points': [
        {'id': f'fix-{day}-{i:03d}', 'ts': at(day, start) + i * 60, 'latitude': 43.65 + i * 0.001,
         'longitude': -79.38, 'kind': 'fine', 'accuracy': 10} for i in range(n)]})


# --- time ---

def test_frames_spread_evenly_over_a_still_day():
    times = timelapse.frame_times(0, 4 * 3600, [], 4)
    assert times == [1800, 5400, 9000, 12600]


def test_frames_are_spent_where_the_phone_moved():
    day = 24 * 3600
    times = timelapse.frame_times(0, day, [(12 * 3600, 13 * 3600)], 100)
    moving = [t for t in times if 12 * 3600 <= t < 13 * 3600]
    # One hour in twenty-four, weighed 12×: about a third of the frames.
    assert 30 <= len(moving) <= 40
    assert times == sorted(times) and all(0 <= t < day for t in times)


def test_position_is_interpolated_and_holds_at_a_stay():
    fixes = [Fix(0, 43.0, -79.0), Fix(100, 44.0, -79.0),
             Fix(200, 44.0, -78.0, 'visit', departed=1000), Fix(1100, 45.0, -78.0)]
    assert timelapse.position_at(fixes, -1) is None
    assert timelapse.position_at(fixes, 50) == (43.5, -79.0)
    assert timelapse.position_at(fixes, 600) == (44.0, -78.0)
    assert timelapse.position_at(fixes, 5000) == (45.0, -78.0)


def test_a_stay_is_not_movement_until_the_phone_leaves():
    office = Fix(9 * 3600, 43.65, -79.38, 'visit', departed=17 * 3600)
    home = Fix(17 * 3600 + 1800, 43.70, -79.38)
    assert timelapse.moving_spans(trail.segments([office, home])) == [(17 * 3600, 17 * 3600 + 1800)]
    # A minute into a half-hour trip, the dot is a thirtieth of the way.
    lat, _ = timelapse.position_at([office, home], 17 * 3600 + 60)
    assert lat == pytest.approx(43.65 + 0.05 / 30)


def test_a_trip_out_of_town_does_not_set_the_framing():
    fixes = [Fix(i, 43.65 + (i % 10) * 0.001, -79.38) for i in range(100)] + [Fix(200, 45.0, -75.0)]
    day = timelapse.Day('2026-07-01', 0, 1, fixes, [], [])
    (lo_lat, _), (hi_lat, _) = timelapse.framing_coords([day])
    assert hi_lat < 44


def test_finished_months_are_the_ones_before_today():
    assert timelapse.finished_months('2026-12-08') == ['2026-09', '2026-10', '2026-11']
    assert timelapse.finished_months('2026-01-01', 1) == ['2025-12']
    assert len(timelapse.month_days('2026-02')) == 28
    with pytest.raises(ValueError):
        timelapse.month_days('2026-13')


# --- frames ---

def test_frames_draw_the_month_and_hold_the_end():
    _walk('2026-07-02')
    days = timelapse._load(MONTH, at('2026-08-15', '12:00'))
    assert len(days) == 31 and len(days[1].fixes) == 10
    frames = list(timelapse.frames(days, size=(320, 180), fetch_tile=lambda z, x, y: None, frames_per_day=4))
    expected = 4 + 30 * timelapse.EMPTY_DAY_FRAMES + timelapse.HOLD_FRAMES
    assert len(frames) == expected
    assert all(f.size == (320, 180) and f.mode == 'RGB' for f in frames)

    def blue(image):
        return sum(n for n, p in image.getcolors(1 << 24) if p[2] > 180 and p[0] < 120)
    # Before the walk nothing is drawn; by the end the route is there.
    assert blue(frames[-1]) > blue(frames[0])


def test_version_moves_with_a_late_point():
    assert timelapse.version(MONTH) is None
    _walk('2026-07-02')
    first = timelapse.version(MONTH)
    _walk('2026-07-20', n=3)
    assert timelapse.version(MONTH) != first


# --- encoding, files and routes ---

def test_render_without_ffmpeg_writes_nothing(monkeypatch):
    _walk('2026-07-02')
    monkeypatch.setattr(timelapse.shutil, 'which', lambda name: None)
    with pytest.raises(timelapse.TimelapseUnavailable):
        timelapse.render_month(MONTH, size=(320, 180), frames_per_day=2)
    assert timelapse.current_file(MONTH) is None


@pytest.mark.skipif(shutil.which('ffmpeg') is None or shutil.which('ffprobe') is None,
                    reason='ffmpeg is not installed')
def test_a_real_render_is_a_playable_mp4(client):
    _walk('2026-07-02')
    path = timelapse.render_month(MONTH, size=(320, 180), frames_per_day=2)
    assert path.is_file() and timelapse.poster_path(path).is_file()
    probe = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                            'stream=codec_name,width,height', '-of', 'csv=p=0', str(path)],
                           capture_output=True, text=True, check=True)
    assert probe.stdout.strip() == 'h264,320,180'
    assert timelapse.render_month(MONTH) == path  # current: not drawn again
    res = client.get(f'/api/location/timelapses/{MONTH}.mp4', headers={'Range': 'bytes=0-99'})
    assert res.status_code == 206 and res.mimetype == 'video/mp4'


def _fake_encode(images, out, size, fps=timelapse.FPS):
    for _ in images:
        pass
    out.write_bytes(b'video')


def test_a_render_without_its_map_is_drawn_again(monkeypatch):
    _walk('2026-07-02')
    monkeypatch.setenv('LOCATION_TILE_URL', 'https://tiles.invalid/{z}/{x}/{y}.png')
    monkeypatch.setattr(timelapse, '_encode', _fake_encode)
    small = {'size': (64, 36), 'frames_per_day': 1}
    blank = timelapse.render_month(MONTH, fetch_tile=lambda z, x, y: None, **small)
    assert timelapse.current_file(MONTH) == blank  # watchable meanwhile
    assert not timelapse.is_current(MONTH)
    whole = timelapse.render_month(MONTH, fetch_tile=lambda z, x, y: Image.new('RGB', (256, 256)), **small)
    assert whole.name != blank.name and timelapse.is_current(MONTH)
    assert not blank.exists()


def test_with_tiles_off_a_plain_map_is_finished(monkeypatch):
    _walk('2026-07-02')
    monkeypatch.setattr(timelapse, '_encode', _fake_encode)
    timelapse.render_month(MONTH, size=(64, 36), frames_per_day=1)
    assert timelapse.is_current(MONTH)


def test_a_frame_that_fails_to_draw_stops_the_encoder(monkeypatch, tmp_path):
    started = []
    real = subprocess.Popen

    def popen(cmd, **kw):
        started.append(real(['cat'], **kw))
        return started[0]
    monkeypatch.setattr(timelapse.shutil, 'which', lambda name: name if name == 'ffmpeg' else None)
    monkeypatch.setattr(timelapse.subprocess, 'Popen', popen)

    def images():
        yield Image.new('RGB', (4, 4))
        raise RuntimeError('bad frame')
    with pytest.raises(RuntimeError, match='bad frame'):
        timelapse._encode(images(), tmp_path / 'x.mp4', (4, 4))
    assert started[0].poll() is not None


def test_an_abandoned_partial_is_swept(tmp_path):
    old, new = tmp_path / '.2026-07-ab.1.part.mp4', tmp_path / '.2026-07-ab.2.part.mp4'
    old.write_bytes(b'x')
    new.write_bytes(b'x')
    os.utime(old, (0, 0))
    timelapse._sweep_partials(tmp_path)
    assert not old.exists() and new.exists()


def _fake_render(month: str) -> str:
    """A rendered month's files, without ffmpeg."""
    ver = timelapse.version(month)
    path = timelapse.video_path(month, ver)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'\x00' * 2048)
    Image.new('RGB', (8, 8)).save(timelapse.poster_path(path), 'JPEG')
    return ver


def test_the_journal_lists_rendered_months_and_serves_them(client):
    _walk('2026-07-02')
    assert client.get('/api/location/timelapses').get_json() == []
    ver = _fake_render(MONTH)
    [card] = client.get('/api/location/timelapses').get_json()
    assert card['month'] == MONTH
    assert card['videoUrl'] == f'/api/location/timelapses/{MONTH}.mp4?v={ver}'
    assert datetime.fromisoformat(card['archivedAt']).timestamp() == at('2026-08-01', '04:00') - 1
    video = client.get(card['videoUrl'], headers={'Range': 'bytes=0-99'})
    assert video.status_code == 206 and len(video.data) == 100
    assert 'immutable' in video.headers['Cache-Control']
    poster = client.get(card['posterUrl'])
    assert poster.status_code == 200 and poster.mimetype == 'image/jpeg'
    assert client.get('/api/location/timelapses/2026-06.mp4').status_code == 404


def test_render_on_request(client, monkeypatch):
    rendered = []
    monkeypatch.setattr(timelapse, 'render_month', lambda m: rendered.append(m))
    assert client.post('/api/location/timelapses/2026-99').status_code == 400
    assert client.post(f'/api/location/timelapses/{MONTH}').status_code == 404
    current = timelapse.month_key(day_key_for())
    assert client.post(f'/api/location/timelapses/{current}').status_code == 400
    _walk('2026-07-02')
    assert client.post(f'/api/location/timelapses/{MONTH}').status_code == 202
    _fake_render(MONTH)
    assert client.post(f'/api/location/timelapses/{MONTH}').get_json() == {'status': 'current'}


# --- the scheduler ---

def test_the_scheduler_renders_finished_months_once_a_day_in_its_window(monkeypatch):
    _walk('2026-07-02')
    rendered = []
    monkeypatch.setattr(timelapse, 'render_month', lambda m: rendered.append(m))
    morning = dt.datetime(2026, 8, 3, 9, 30)
    assert timelapse_scheduler.tick(now=dt.datetime(2026, 8, 3, 8, 59)) == ({}, None)
    results, last = timelapse_scheduler.tick(now=morning)
    assert results == {MONTH: 'rendered'} and rendered == [MONTH] and last == morning.date()
    # Once a day.
    assert timelapse_scheduler.tick(now=morning, last_run_date=last) == ({}, last)


def test_the_scheduler_leaves_a_current_month_and_stops_without_ffmpeg(monkeypatch):
    _walk('2026-06-02')
    _walk('2026-07-02')
    _fake_render('2026-06')

    def unavailable(month):
        raise timelapse.TimelapseUnavailable('ffmpeg is not installed')
    monkeypatch.setattr(timelapse, 'render_month', unavailable)
    assert timelapse_scheduler.run_once('2026-08-03') == {'2026-06': 'current', MONTH: 'unavailable'}

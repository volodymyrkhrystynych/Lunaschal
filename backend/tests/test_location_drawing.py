"""Drawing on a day's map (backend/location/drawing.py): strokes in lat/lon,
saved by compare-and-set, painted into the picture, and served with the
day's trail and pins for the phone's native map."""
import io
from datetime import datetime

import pytest
from PIL import Image

from backend.db.connection import get_db
from backend.location import days, drawing, ingest, render, trail
from backend.location.trail import Fix

DAY = '2026-07-08'


def at(hhmm: str) -> int:
    return int(datetime.fromisoformat(f'{DAY}T{hhmm}:00').timestamp())


@pytest.fixture(autouse=True)
def _no_tiles(monkeypatch, tmp_path):
    monkeypatch.setenv('LOCATION_TILE_URL', '')
    monkeypatch.setenv('LOCATION_ROOT', str(tmp_path / 'location'))


def _trail():
    pts = [{'id': f'fix-0000000{i}', 'ts': at('09:00') + i * 60, 'latitude': 43.65 + i * 0.001,
            'longitude': -79.38, 'kind': 'fine', 'accuracy': 10} for i in range(4)]
    pts.append({'id': 'visit-00000001', 'ts': at('10:00'), 'latitude': 43.66, 'longitude': -79.38,
                'kind': 'visit', 'accuracy': 10, 'departed': at('12:00')})
    ingest.ingest({'points': pts})


def stroke(sid='stroke-0001', **extra):
    return {'id': sid, 'tool': 'pen', 'color': '#DC2626', 'width': 4,
            'points': [[43.651, -79.381, 0.5], [43.652, -79.379]], **extra}


# --- validation ---

def test_a_stroke_is_rebuilt_from_what_is_allowed():
    [s] = drawing.validate([{**stroke(), 'tool': 'highlighter', 'extra': 'dropped'}])
    assert s == {'id': 'stroke-0001', 'tool': 'highlight', 'color': '#dc2626', 'width': 4.0,
                 'points': [[43.651, -79.381, 0.5], [43.652, -79.379]]}


@pytest.mark.parametrize('bad', [
    stroke(id='x'),
    stroke(tool='eraser'),
    stroke(color='red'),
    stroke(width=0),
    stroke(width=100),
    stroke(points=[]),
    stroke(points=[[91, 0]]),
    stroke(points=[[43, -79, 2]]),
    stroke(points=[[43]]),
    stroke(points=[[43, float('nan')]]),
    'not a stroke',
])
def test_a_bad_stroke_is_refused(bad):
    with pytest.raises(ValueError):
        drawing.validate([bad])


def test_a_stroke_id_may_appear_once():
    with pytest.raises(ValueError, match='twice'):
        drawing.validate([stroke(), stroke()])


# --- saving ---

def test_save_is_a_compare_and_set(client):
    res = client.put(f'/api/location/days/{DAY}/drawing', json={'revision': 0, 'strokes': [stroke()]})
    assert res.status_code == 200 and res.get_json()['revision'] == 1
    # A second device still on revision 0 is refused, and told what is there now.
    stale = client.put(f'/api/location/days/{DAY}/drawing',
                       json={'revision': 0, 'strokes': [stroke('stroke-0002')]})
    assert stale.status_code == 409
    current = stale.get_json()['current']
    assert current['revision'] == 1 and [s['id'] for s in current['strokes']] == ['stroke-0001']
    ok = client.put(f'/api/location/days/{DAY}/drawing',
                    json={'revision': 1, 'strokes': [stroke(), stroke('stroke-0002')]})
    assert ok.get_json()['revision'] == 2
    assert len(drawing.read(get_db(), DAY)['strokes']) == 2


def test_save_refuses_a_malformed_body(client):
    url = f'/api/location/days/{DAY}/drawing'
    assert client.put(url, json={'strokes': []}).status_code == 400
    assert client.put(url, json={'revision': '0', 'strokes': []}).status_code == 400
    assert client.put(url, json={'revision': 0, 'strokes': [stroke(color='nope')]}).status_code == 400
    assert client.put('/api/location/days/bad/drawing', json={'revision': 0, 'strokes': []}).status_code == 400


def test_a_saved_drawing_redraws_the_card(client):
    _trail()
    before = days.journal_days()[0]
    assert before['drawn'] is False
    res = client.put(f'/api/location/days/{DAY}/drawing', json={'revision': 0, 'strokes': [stroke()]})
    after = days.journal_days()[0]
    assert after['drawn'] is True
    assert after['imageUrl'] != before['imageUrl']
    assert res.get_json()['imageUrl'] == after['imageUrl']
    assert client.get(after['imageUrl']).status_code == 200


# --- the picture ---

def test_the_drawing_is_painted_into_the_picture():
    fixes = [Fix(0, 43.65, -79.38), Fix(60, 43.652, -79.381)]
    plain = Image.open(io.BytesIO(render.render(fixes, trail.segments(fixes), [], [], lambda z, x, y: None)))
    drawn = Image.open(io.BytesIO(render.render(
        fixes, trail.segments(fixes), [], [], lambda z, x, y: None,
        strokes=[{'id': 'stroke-0001', 'tool': 'pen', 'color': '#00ff00', 'width': 6,
                  'points': [[43.65, -79.385], [43.652, -79.385]]}])))
    def green(image):
        return sum(n for n, p in image.convert('RGB').getcolors(1 << 24) if p[1] > 200 and p[0] < 80 and p[2] < 80)
    assert green(drawn) and not green(plain)


# --- the native map's data ---

def test_geo_serves_lines_stays_pins_and_drawing(client):
    _trail()
    get_db().execute("INSERT INTO journal_entries (id, content, title, created_at, updated_at)"
                     " VALUES ('E1', 'x', 'Coffee', ?, ?)", (at('11:00'), at('11:00')))
    get_db().commit()
    client.put(f'/api/location/days/{DAY}/drawing', json={'revision': 0, 'strokes': [stroke()]})
    data = client.get(f'/api/location/days/{DAY}/geo').get_json()
    assert data['date'] == DAY
    # Four fine fixes join into one track; the visit is reached by a jump.
    assert [(line['style'], line['mode'], len(line['coords'])) for line in data['lines']] == [
        ('track', 'fine', 4), ('jump', None, 2)]
    assert data['lines'][0]['coords'][0] == [43.65, -79.38, at('09:00')]
    assert data['stays'] == [{'lat': 43.66, 'lon': -79.38, 'arrived': at('10:00'),
                              'departed': at('12:00'), 'role': None}]
    assert data['pins'] == [{'kind': 'journal', 'id': 'E1', 'ts': at('11:00'), 'lat': 43.66,
                             'lon': -79.38, 'label': 'Coffee'}]
    assert data['drawing']['revision'] == 1 and data['drawing']['strokes'][0]['id'] == 'stroke-0001'
    assert data['points'] == []


def test_geo_for_a_day_without_a_trail_is_404(client):
    assert client.get(f'/api/location/days/{DAY}/geo').status_code == 404
    assert client.get('/api/location/days/nope/geo').status_code == 400

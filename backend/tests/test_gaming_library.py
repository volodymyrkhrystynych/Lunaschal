"""The exercise library (backend/gaming/library.py): its names must reach the
workout log's canonical form, its figures must stand on the floor, and a set
must count however the log happened to fold its name."""
from math import dist

import pytest

from backend.gaming import library as L
from backend.lifestyle.exercises import canonicalize, normalize_exercise


def test_ids_and_names_are_unique_and_there_is_room_to_rotate():
    assert len({e.id for e in L.ENTRIES}) == len(L.ENTRIES)
    assert len({e.name for e in L.ENTRIES}) == len(L.ENTRIES)
    assert len(L.ENTRIES) >= 6 * 2
    assert {e.group for e in L.ENTRIES} == set(L.GROUPS)
    assert {e.equipment for e in L.ENTRIES} <= {'dumbbells', 'none'}


@pytest.mark.parametrize('entry', L.ENTRIES, ids=lambda e: e.id)
def test_a_name_is_already_the_canonical_form_the_log_stores(entry):
    # If it were not, the log would store a different string and nothing would tick.
    assert all(normalize_exercise(name) for name in entry.names)
    assert normalize_exercise(entry.name) == entry.name
    assert canonicalize(entry.name, []) == entry.name
    assert 2 <= len(entry.cues) <= 4 and all(c.endswith(('.', ')')) for c in entry.cues)


@pytest.mark.parametrize('logged,expected', [
    ('situps', 'sit up'), ('Sit-ups', 'sit up'), ('crunches', 'sit up'),
    ('pushups', 'push up'), ('Push-ups', 'push up'), ('diamond push ups', 'push up'),
    ('squats', 'goblet squat'), ('jump squat', None), ('goblet squats', 'goblet squat'),
    ('lunges', 'reverse lunge'), ('dumbbell bent over row', 'bent over row'),
    ('one arm row', 'bent over row'), ('hammer curls', 'hammer curl'), ('curls', 'bicep curl'),
    ('leg curl', None), ('bench press', None), ('plank', None),
])
def test_a_set_counts_toward_the_exercise_however_the_log_spelled_it(logged, expected):
    got = next((e.name for e in L.ENTRIES if L.matches(e, logged)), None)
    assert got == expected


def test_one_logged_name_never_counts_toward_two_exercises():
    for logged in ('squat', 'bicep curl', 'hammer curl', 'push up', 'sit up', 'bent over row',
                   'reverse lunge', 'dumbbell floor press', 'overhead tricep extension'):
        assert sum(L.matches(e, logged) for e in L.ENTRIES) == 1, logged


def test_find_reads_a_stored_name_or_an_alias():
    assert L.find('situps').id == 'sit-up'
    assert L.find('Push-up').id == 'push-up'
    assert L.find('not a thing') is None


@pytest.mark.parametrize('entry', L.ENTRIES, ids=lambda e: e.id)
def test_the_figure_stands_on_the_floor_in_every_frame(entry):
    for frame, points in zip(entry.frames, L.grounded(entry)):
        assert max(abs(points[j][1]) for j in frame.touch) <= 1.5, frame.label
        # Nothing sinks through the floor.
        assert min(p[1] for k, p in points.items() if k != 'head') >= -1.5, frame.label


@pytest.mark.parametrize('entry', L.ENTRIES, ids=lambda e: e.id)
def test_a_limb_is_one_length_in_both_frames(entry):
    a, b = L.grounded(entry)
    for one, other in (('hip', 'knee'), ('knee', 'ankle'), ('neck', 'elbow'), ('elbow', 'wrist'),
                       ('hip', 'neck')):
        assert dist(a[one], a[other]) == pytest.approx(dist(b[one], b[other]), abs=1e-6)


@pytest.mark.parametrize('entry', L.ENTRIES, ids=lambda e: e.id)
def test_the_guide_is_two_frames_inside_the_box_with_its_cues(entry):
    guide = L.guide(entry.id)
    assert guide['label'] == entry.label and guide['cues'] == list(entry.cues)
    assert [f['label'] for f in guide['frames']] == [f.label for f in entry.frames]
    for frame in guide['frames']:
        points = [frame[k] for k in ('head', *L.JOINTS)]
        points += list((frame['leg2'] or {}).values()) + ([frame['bell']] if frame['bell'] else [])
        for x, y in points:
            assert 0 <= x <= 100 and 0 <= y <= 100
        assert (frame['bell'] is not None) == entry.frames[guide['frames'].index(frame)].bell
    assert 0 < guide['ground'] <= 100


def test_dumbbell_exercises_show_the_dumbbell_and_bodyweight_ones_do_not():
    for entry in L.ENTRIES:
        shown = any(f.bell for f in entry.frames)
        assert shown == (entry.equipment == 'dumbbells'), entry.id


def test_an_unknown_id_has_no_guide():
    assert L.guide('nope') is None

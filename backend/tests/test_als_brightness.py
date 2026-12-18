"""The wall Surface's backlight script (docs/home-server/als-brightness.py):
when a falling battery caps the screen, and that a failed write is retried.
It is a standalone script, so it is loaded from its path; nothing here touches
a real sensor, battery or backlight."""
import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / 'docs' / 'home-server' / 'als-brightness.py'
spec = importlib.util.spec_from_file_location('als_brightness', SCRIPT)
als = importlib.util.module_from_spec(spec)
spec.loader.exec_module(als)


def answers(readings, every=60):
    d = als.Drain()
    return [d.update(r, i * every) for i, r in enumerate(readings)]


def test_a_slow_drain_is_one_dimming_not_a_flicker():
    # ~3 W net on a 42 Wh battery: 1% every ~8 minutes, read once a minute.
    readings = [(90 - i // 8, 'Charging') for i in range(180)]
    got = answers(readings)
    first = got.index(True)
    assert first <= 17  # caught once 2 points are gone, ~16 minutes in
    assert all(got[first:])  # and it stays caught


def test_one_reading_that_ticks_up_does_not_end_it():
    got = answers([(80, 'Charging'), (79, 'Charging'), (78, 'Charging'), (79, 'Charging'), (78, 'Charging')])
    assert got == [False, False, True, True, True]


def test_climbing_two_points_back_does_end_it():
    got = answers([(80, 'Charging'), (78, 'Charging'), (79, 'Charging'), (80, 'Charging'), (80, 'Charging')])
    assert got == [False, True, True, False, False]


def test_a_topped_off_battery_drifting_near_full_is_not_a_drain():
    # The Surface reads "Not charging" at 95% on the charger and lets it drift.
    assert not any(answers([(95 - i // 20, 'Not charging') for i in range(90)]))


def test_falling_below_near_full_on_the_charger_is_a_drain():
    assert answers([(91, 'Not charging'), (90, 'Not charging'), (89, 'Not charging')])[-1] is True


def test_a_failed_read_keeps_the_last_answer():
    assert answers([(50, 'Discharging'), None, (49, 'Discharging')]) == [True, True, True]
    assert answers([(50, 'Full'), None]) == [False, False]


def test_a_charger_taking_over_ends_it_at_once():
    assert answers([(60, 'Discharging'), (59, 'Discharging'), (59, 'Charging')]) == [True, True, False]
    assert answers([(96, 'Discharging'), (96, 'Not charging')]) == [True, False]


def test_the_cap_follows_the_drain_and_the_charge():
    assert als.cap_for((80, 'Full'), False) == als.CAP
    assert als.cap_for((80, 'Discharging'), True) == als.DRAIN_CAP
    assert als.cap_for((20, 'Discharging'), True) == als.LOW_CAP
    assert als.cap_for(None, True) == als.DRAIN_CAP


def test_above_the_cap_it_drops_in_one_step_and_otherwise_glides():
    assert als.next_level(0.40, 0.40, als.DRAIN_CAP) == als.DRAIN_CAP
    assert als.next_level(0.10, 0.40, als.CAP) == 0.10 + als.STEP
    assert als.next_level(0.30, 0.305, als.CAP) == 0.30


def test_a_failed_write_is_tried_again(monkeypatch):
    calls = []
    monkeypatch.setattr(als, 'seat_session', lambda: calls.append(1) and None)
    assert als.set_brightness(100) is False  # no session yet: reported, not swallowed
    assert calls

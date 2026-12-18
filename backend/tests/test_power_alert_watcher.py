"""The watcher that runs on the wall Surface (docs/home-server/power-alert.py):
which readings become which reports. It is a standalone script, so it is
loaded from its path; nothing here touches a real battery or the network."""
import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / 'docs' / 'home-server' / 'power-alert.py'
spec = importlib.util.spec_from_file_location('power_alert', SCRIPT)
pa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pa)


def run(steps):
    w = pa.Watcher()
    return [(t, e) for t, mains, reading in steps for e in w.step(mains, reading, t)]


def test_a_charger_that_stops_is_reported_after_the_grace_and_its_return_too():
    assert run([
        (0, True, (97, 'Full')),
        (100, False, (97, 'Discharging')),
        (120, False, (96, 'Discharging')),
        (140, False, (96, 'Discharging')),
        (400, True, (90, 'Charging')),
        (430, True, (90, 'Charging')),
    ]) == [(140, 'power_lost'), (430, 'power_restored')]


def test_a_blip_shorter_than_the_grace_is_not_reported():
    assert run([(0, True, (97, 'Full')), (10, False, (97, 'Discharging')),
                (20, True, (97, 'Charging')), (60, True, (97, 'Charging'))]) == []


def test_a_charger_that_is_connected_but_not_delivering_is_its_own_report():
    steps = [(0, True, (97, 'Discharging'))]
    steps += [(t, True, (97 - t // 60, 'Discharging')) for t in range(30, 5000, 300)]
    assert run(steps) == [(30, 'not_charging'), (4830, 'battery_low')]


def test_a_battery_that_says_charging_while_it_falls_is_caught_by_the_trend():
    assert run([(0, True, (80, 'Charging')), (60, True, (79, 'Charging')),
                (120, True, (78, 'Charging')), (180, True, (78, 'Charging'))]) == [(180, 'not_charging')]


def test_battery_low_is_sent_once_per_outage():
    steps = [(t, False, (25 - t // 100, 'Discharging')) for t in range(0, 1500, 100)]
    steps += [(1600, True, (12, 'Charging')), (1640, True, (12, 'Charging'))]
    steps += [(1700 + t, False, (12, 'Discharging')) for t in range(0, 100, 10)]
    events = [e for _, e in run(steps)]
    assert events == ['power_lost', 'battery_low', 'power_restored', 'power_lost', 'battery_low']


def test_a_charger_that_touches_for_a_moment_is_not_charging_again():
    assert run([(0, False, (90, 'Discharging')), (40, False, (89, 'Discharging')),
                (50, True, (89, 'Charging')), (60, False, (89, 'Discharging')),
                (100, False, (88, 'Discharging'))]) == [(40, 'power_lost')]


def test_one_gauge_tick_up_does_not_end_not_charging():
    steps = [(0, True, (80, 'Charging')), (60, True, (78, 'Charging')), (120, True, (78, 'Charging')),
             (180, True, (79, 'Charging')), (240, True, (78, 'Charging')), (300, True, (77, 'Charging'))]
    assert run(steps) == [(120, 'not_charging')]


def test_the_surface_topped_off_on_its_charger_never_alerts():
    # What it actually reads on the wall: 95%, "Not charging", mains online.
    assert run([(t, True, (95 - t // 3600, 'Not charging')) for t in range(0, 6 * 3600, 10)]) == []


@pytest.mark.parametrize('mains, draining, expected', [
    (False, False, 'power_lost'), (False, True, 'power_lost'),
    (True, True, 'not_charging'), (None, True, 'not_charging'), (True, False, 'ok'), (None, False, 'ok'),
])
def test_condition(mains, draining, expected):
    assert pa.condition(mains, draining) == expected


def test_config_file_with_quotes_and_comments(tmp_path, monkeypatch):
    for k in ('LUNASCHAL_URL', 'HOST_ALERT_TOKEN', 'HOST_NAME'):
        monkeypatch.delenv(k, raising=False)
    path = tmp_path / 'power-alert.env'
    path.write_text('# comment\nLUNASCHAL_URL="https://desk:5000"\nHOST_ALERT_TOKEN=abc\n\n')
    assert pa.load_config(str(path)) == {'LUNASCHAL_URL': 'https://desk:5000', 'HOST_ALERT_TOKEN': 'abc'}

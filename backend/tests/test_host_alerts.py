"""A machine reporting a power problem to the phone (backend/push/host_alerts.py,
POST /api/push/host-alert). Apple is never contacted: sends go to the same
MockTransport stand-in test_push.py uses."""
import json

import pytest

import backend.app as app_module
from backend import auth
from backend.push import host_alerts, notify
from backend.tests.test_push import TOKEN, Apple, key  # noqa: F401  (fixture)

SECRET = 'wall-tablet-secret'
BEARER = {'Authorization': f'Bearer {SECRET}'}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    monkeypatch.setenv('HOST_ALERT_TOKEN', SECRET)
    host_alerts.reset()
    yield
    host_alerts.reset()


@pytest.fixture
def apple(key, monkeypatch):  # noqa: F811
    notify.register_device(TOKEN)
    fake = Apple()
    monkeypatch.setattr(notify.apns, 'client', lambda: fake.client())
    return fake


def sent(apple):
    return [json.loads(r.content) for r in apple.requests]


def test_a_lost_charger_reaches_the_phone_in_fixed_words(client, apple):
    res = client.post('/api/push/host-alert', headers=BEARER,
                      json={'host': 'Surface', 'event': 'power_lost', 'percent': 97})
    assert res.status_code == 200 and res.get_json()['pushed'] == 1
    [payload] = sent(apple)
    assert payload['aps']['alert'] == {
        'title': 'Surface lost power',
        'body': 'It is running on battery at 97%. Check the charger and the socket.'}
    assert payload['kind'] == 'host_power' and payload['event'] == 'power_lost'
    assert apple.requests[0].headers['apns-collapse-id'] == 'host-power-Surface'


@pytest.mark.parametrize('event, percent, title, body', [
    ('not_charging', 60, 'Surface is not charging', 'draining at 60%'),
    ('battery_low', 15, 'Surface battery low', 'Down to 15%'),
    ('battery_low', None, 'Surface battery low', 'Down to its last few percent'),
    ('power_restored', 41, 'Surface is charging again', 'Battery at 41%.'),
    ('power_lost', None, 'Surface lost power', 'running on battery.'),
])
def test_each_event_has_its_own_words(event, percent, title, body):
    got_title, got_body = host_alerts.message('Surface', event, percent)
    assert got_title == title and body in got_body


def test_without_the_token_nothing_is_sent(client, apple, monkeypatch):
    body = {'host': 'Surface', 'event': 'power_lost'}
    assert client.post('/api/push/host-alert', json=body).status_code == 401
    assert client.post('/api/push/host-alert', json=body,
                       headers={'Authorization': 'Bearer wrong'}).status_code == 401
    monkeypatch.delenv('HOST_ALERT_TOKEN')
    # No token configured is off, not open, whatever the caller sends.
    assert client.post('/api/push/host-alert', json=body,
                       headers={'Authorization': 'Bearer '}).status_code == 401
    assert apple.requests == []


@pytest.mark.parametrize('body', [
    {'event': 'power_lost'},
    {'host': '', 'event': 'power_lost'},
    {'host': 'x' * 33, 'event': 'power_lost'},
    {'host': 'Surface\nBuy now', 'event': 'power_lost'},
    {'host': 'Surface ', 'event': 'power_lost'},
    ['Surface', 'power_lost'],
    {'host': 'Surface', 'event': 'anything you like'},
    {'host': 'Surface', 'event': 'power_lost', 'percent': 101},
    {'host': 'Surface', 'event': 'power_lost', 'percent': '50'},
    {'host': 'Surface', 'event': 'power_lost', 'percent': True},
])
def test_a_report_cannot_put_its_own_words_on_the_lock_screen(client, apple, body):
    assert client.post('/api/push/host-alert', json=body, headers=BEARER).status_code == 400
    assert apple.requests == []


def test_a_flapping_connector_is_one_notification_not_a_stream(apple):
    first = host_alerts.report('Surface', 'power_lost', 90, now=1000)
    again = host_alerts.report('Surface', 'power_lost', 89, now=1000 + 60)
    other = host_alerts.report('Surface', 'power_restored', 89, now=1000 + 61)
    later = host_alerts.report('Surface', 'power_lost', 80, now=1000 + host_alerts.REPEAT_AFTER + 1)
    assert [r['pushed'] for r in (first, again, other, later)] == [1, 0, 1, 1]
    assert again['repeat'] is True
    assert len(apple.requests) == 3


def test_the_lock_screen_always_ends_on_the_latest_state(apple):
    # One collapse id for every event: lost, back, lost again inside the window
    # must send all three, or "charging again" sits there while it is unplugged.
    sent_ = [host_alerts.report('Surface', e, 90, now=1000 + i)['pushed']
             for i, e in enumerate(['power_lost', 'power_restored', 'power_lost'])]
    assert sent_ == [1, 1, 1]


def test_an_alert_that_reached_no_phone_can_be_retried(monkeypatch):
    monkeypatch.delenv('APNS_KEY_PATH', raising=False)
    first = host_alerts.report('Surface', 'power_lost', 90, now=1000)
    retry = host_alerts.report('Surface', 'power_lost', 90, now=1030)
    assert first['configured'] is False
    assert retry['repeat'] is False


def test_it_is_the_one_route_open_without_a_session(client, monkeypatch):
    monkeypatch.setattr(auth, 'NETWORK_MODE', True)
    monkeypatch.setattr(auth, 'is_localhost', lambda request: False)
    remote = app_module.create_app().test_client()
    assert remote.get('/api/push/status').status_code == 401
    assert remote.post('/api/push/host-alert', json={}).status_code == 401
    assert remote.post('/api/push/host-alert', headers=BEARER,
                       json={'host': 'Surface', 'event': 'power_lost'}).status_code == 200


def test_every_alert_is_logged_for_the_oddities_scan(caplog, monkeypatch):
    monkeypatch.delenv('APNS_KEY_PATH', raising=False)
    with caplog.at_level('WARNING', logger='backend.push.host_alerts'):
        host_alerts.report('Surface', 'not_charging', 70)
    assert 'Host alert from Surface: not_charging (70%)' in caplog.text

"""The listener waits for the server's shortcut settings instead of racing it."""
import logging
from unittest.mock import Mock

import pytest
from requests import ConnectionError, HTTPError

from stt import shortcut_settings
from stt.shortcut_settings import resolve_keys, wait_for_settings

URL = 'https://kozak.example:5000'
SETTINGS = {
    'sttPasteKey': 'KEY_LEFTALT+KEY_Z',
    'sttVoiceKey': None,
    'sttJournalKey': 'KEY_LEFTALT+KEY_X',
    'sttScreenshotKey': 'KEY_LEFTALT+KEY_F1',
}


def answer(payload, status=200):
    response = Mock()
    response.json.return_value = payload
    response.raise_for_status.side_effect = (
        HTTPError(f'{status}') if status >= 400 else None)
    return response


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = []

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def __call__(self):
        return self.now


def test_waits_out_a_server_that_is_not_listening_yet():
    """The startup race: Flask spawns the listener before it accepts connections."""
    session = Mock()
    session.get.side_effect = [ConnectionError('refused')] * 3 + [answer(SETTINGS)]
    clock = Clock()

    data = wait_for_settings(session, URL, sleep=clock.sleep, clock=clock)

    assert data == SETTINGS
    assert session.get.call_count == 4
    session.get.assert_called_with(f'{URL}/api/settings', timeout=3)
    assert resolve_keys(data, {})['screenshot'] == 'KEY_LEFTALT+KEY_F1'


def test_backs_off_to_a_ceiling():
    session = Mock()
    session.get.side_effect = [ConnectionError('refused')] * 8 + [answer(SETTINGS)]
    clock = Clock()

    wait_for_settings(session, URL, sleep=clock.sleep, clock=clock)

    assert clock.sleeps == [0.5, 1.0, 2.0, 4.0, 5.0, 5.0, 5.0, 5.0]


@pytest.mark.parametrize('failure', [
    answer({'error': 'unauthorized'}, status=401),  # network mode, wrong password
    answer(['not', 'settings']),                     # something else on the port
])
def test_an_answer_that_is_not_settings_is_retried(failure):
    session = Mock()
    session.get.side_effect = [failure, answer(SETTINGS)]
    clock = Clock()

    assert wait_for_settings(session, URL, sleep=clock.sleep, clock=clock) == SETTINGS


def test_logs_the_wait_without_flooding(caplog):
    session = Mock()
    # 20 failures at the 5 s ceiling is well over a minute of waiting.
    session.get.side_effect = [ConnectionError('refused')] * 20 + [answer(SETTINGS)]
    clock = Clock()

    with caplog.at_level(logging.INFO, logger=shortcut_settings.__name__):
        wait_for_settings(session, URL, sleep=clock.sleep, clock=clock)

    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert 2 <= len(warnings) <= 4
    assert URL in warnings[0].getMessage()
    assert 'after 20 failed attempt' in caplog.records[-1].getMessage()


def test_server_values_win_and_env_fills_the_gaps():
    env = {'STT_VOICE_KEY': 'KEY_RIGHTALT', 'STT_PASTE_KEY': 'KEY_F2'}
    assert resolve_keys(SETTINGS, env) == {
        'paste': 'KEY_LEFTALT+KEY_Z',
        'voice': 'KEY_RIGHTALT',
        'journal': 'KEY_LEFTALT+KEY_X',
        'screenshot': 'KEY_LEFTALT+KEY_F1',
    }


def test_a_disabled_screenshot_shortcut_stays_off_despite_env():
    data = dict(SETTINGS, sttScreenshotKey='')
    env = {'STT_SCREENSHOT_KEY': 'KEY_F8'}
    assert resolve_keys(data, env)['screenshot'] == ''
    # Never set at all (an older server): the environment applies.
    del data['sttScreenshotKey']
    assert resolve_keys(data, env)['screenshot'] == 'KEY_F8'

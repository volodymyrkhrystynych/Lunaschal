"""A machine around the house telling the phone its power is in trouble.

The wall Surface ran flat on 2026-12-08 with its charger still in the socket:
the charger stopped delivering at 16:41 and nobody knew until it went dark
four and a half hours later. A watcher on the machine itself
(`docs/home-server/power-alert.py`) reports what it sees; this module turns
the report into a push to every enabled phone.

The reporter sends an event name and a number, never text: the wording is
fixed here, so a report cannot put arbitrary words on the lock screen. It
authenticates with its own `HOST_ALERT_TOKEN`, which can do nothing else, so a
stolen wall tablet exposes this one route and not the app.

Every alert is also logged at WARNING, which puts it in journald and so in the
morning briefing's server-oddities scan; there is no table of its own.
"""
from __future__ import annotations

import hmac
import logging
import os
import re
import threading
import time

from backend.push import notify
from backend.push.payload import alert

logger = logging.getLogger(__name__)

HOST = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9 _-]{0,30}[A-Za-z0-9])?')

# event -> (title, body). The body names the battery when the report has it.
EVENTS = {
    'power_lost': ('{host} lost power', 'It is running on battery{at}. Check the charger and the socket.'),
    'not_charging': ('{host} is not charging',
                     'The charger is connected but the battery is draining{at}. '
                     'Reseat the magnetic connector or try another charger.'),
    'battery_low': ('{host} battery low', 'Down to{at_bare} and still draining. It will shut down soon.'),
    'power_restored': ('{host} is charging again', 'Battery{at}.'),
}

# The same event from the same machine, twice in a row, at most this often.
# Only a repeat of the last event is held back: every event shares one
# collapse id, so holding back "lost power" after "charging again" would leave
# the lock screen saying the opposite of the truth. The watcher's own grace
# period on both edges is what keeps a flapping connector from streaming.
REPEAT_AFTER = 600

_last_sent: dict[str, tuple[str, float]] = {}  # host -> (event, when)
_lock = threading.Lock()


def token() -> str:
    return os.environ.get('HOST_ALERT_TOKEN', '')


def authorized(header: str | None) -> bool:
    """`Authorization: Bearer <HOST_ALERT_TOKEN>`. No token configured means no
    one is authorized: the route is off rather than open."""
    expected = token()
    if not expected or not header or not header.startswith('Bearer '):
        return False
    return hmac.compare_digest(header[len('Bearer '):].strip().encode(), expected.encode())


def validate(body: dict) -> tuple[str, str, int | None]:
    """(host, event, percent) or ValueError with what was wrong."""
    if not isinstance(body, dict):
        raise ValueError('body must be a JSON object')
    host = body.get('host')
    if not isinstance(host, str) or not HOST.fullmatch(host):
        raise ValueError('host must be 1-32 letters, digits, spaces, dashes or underscores')
    event = body.get('event')
    if event not in EVENTS:
        raise ValueError(f"event must be one of {', '.join(sorted(EVENTS))}")
    percent = body.get('percent')
    if percent is not None and (isinstance(percent, bool) or not isinstance(percent, int)
                                or not 0 <= percent <= 100):
        raise ValueError('percent must be a whole number from 0 to 100')
    return host, event, percent


def message(host: str, event: str, percent: int | None) -> tuple[str, str]:
    title, body = EVENTS[event]
    at = f' at {percent}%' if percent is not None else ''
    return title.format(host=host), body.format(
        at=at, at_bare=f' {percent}%' if percent is not None else ' its last few percent')


def report(host: str, event: str, percent: int | None, *, now: float | None = None,
           client=None) -> dict:
    """Push one report. Returns notify.send's counts, plus `repeat: True` when
    the same report was sent too recently to send again."""
    now = time.time() if now is None else now
    title, body = message(host, event, percent)
    logger.warning('Host alert from %s: %s (%s)', host, event,
                   'battery unknown' if percent is None else f'{percent}%')
    with _lock:
        previous = _last_sent.get(host)
        if previous is not None and previous[0] == event and now - previous[1] < REPEAT_AFTER:
            return {'pushed': 0, 'errors': [], 'configured': True, 'repeat': True}
        _last_sent[host] = (event, now)
    payload = alert(title, body, root={'kind': 'host_power', 'host': host, 'event': event},
                    thread_id='host-power', relevance=0.9)
    # One collapse id per machine, so "charging again" replaces "lost power"
    # on the lock screen instead of stacking under it.
    result = notify.send(payload, collapse_id=f'host-power-{host}'[:64], client=client)
    if not result.get('configured', True) or result.get('errors') and not result.get('pushed'):
        # Nothing reached a phone: let the reporter's retry try again.
        with _lock:
            if _last_sent.get(host) == (event, now):
                if previous is None:
                    del _last_sent[host]
                else:
                    _last_sent[host] = previous
    return {**result, 'repeat': False}


def reset() -> None:
    """For tests."""
    with _lock:
        _last_sent.clear()

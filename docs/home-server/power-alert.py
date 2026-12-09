#!/usr/bin/env python3
"""Tell the phone when this machine's power is in trouble.

On 2026-12-08 the wall Surface's charger stopped delivering at 16:41 with the
plug still in the socket. The Surface ran on battery for four and a half hours
and went dark, and nobody knew until then. This watcher reports to Lunaschal's
`POST /api/push/host-alert` (backend/push/host_alerts.py), which pushes to the
phone. It sends an event and a battery percentage; the wording lives on the
server.

Events:
  power_lost      mains reports offline (the charger, the socket, the connector)
  not_charging    mains reports online but the battery is going down anyway
  battery_low     either of those, and the charge is under LOW_PERCENT
  power_restored  back to normal after any of the above was reported

The two different trouble events are there to tell causes apart: power_lost
means the Surface sees no charger at all, not_charging means it sees one that
is not delivering.

Every state change is printed, so `journalctl --user -u power-alert` keeps a
record on the machine even when the server cannot be reached. Reports that
fail to send are kept and retried; nothing is dropped except a report the
server rejects as malformed.

Config, from ~/.config/lunaschal/power-alert.env (see power-alert.env.example):
  LUNASCHAL_URL     e.g. https://kozak.<tailnet>.ts.net:5000
  HOST_ALERT_TOKEN  the same value as in the server's environment
  HOST_NAME         how the phone names this machine (default: Surface)
"""

import collections
import glob
import json
import os
import time
import urllib.error
import urllib.request

POLL = 10  # seconds between reads
GRACE = 30  # seconds a trouble state must last before it is reported
LOW_PERCENT = 20
TREND_WINDOW = 600  # seconds of charge history behind the trend check
TREND_DROP = 2  # percentage points lost within the window that count as draining
RETRY = 60  # seconds between attempts at an unsent report

POWER_SUPPLY = '/sys/class/power_supply'
CONFIG = os.path.expanduser('~/.config/lunaschal/power-alert.env')


def load_config(path=CONFIG):
    values = {}
    try:
        for line in open(path):
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                k, v = line.split('=', 1)
                values[k.strip()] = v.strip().strip('"\'')
    except OSError:
        pass
    values.update({k: os.environ[k] for k in ('LUNASCHAL_URL', 'HOST_ALERT_TOKEN', 'HOST_NAME')
                   if os.environ.get(k)})
    return values


def supplies():
    found = {}
    for d in sorted(glob.glob(f'{POWER_SUPPLY}/*')):
        try:
            found.setdefault(open(f'{d}/type').read().strip(), []).append(d)
        except OSError:
            pass
    return found


def read_mains(paths):
    """True/False, or None when the machine reports no mains supply at all."""
    states = []
    for d in paths:
        try:
            states.append(open(f'{d}/online').read().strip() == '1')
        except OSError:
            pass
    return any(states) if states else None


def read_battery(bat):
    if bat is None:
        return None
    try:
        return int(open(f'{bat}/capacity').read()), open(f'{bat}/status').read().strip()
    except (OSError, ValueError):
        return None


class Drain:
    """Is the battery going down? Status first, the charge trend as backup:
    a charger that cannot keep up can still report Charging or Full.
    (Same rule as als-brightness.py.)"""

    def __init__(self):
        self.history = collections.deque()

    def update(self, reading, now):
        if reading is None:
            return False
        percent, status = reading
        self.history.append((now, percent))
        while self.history and now - self.history[0][0] > TREND_WINDOW:
            self.history.popleft()
        if status == 'Discharging':
            return True
        charges = [p for _, p in self.history]
        if percent > min(charges):
            return False
        return max(charges) - percent >= TREND_DROP


def condition(mains, draining):
    if mains is False:
        return 'power_lost'
    if draining:
        return 'not_charging'
    return 'ok'


class Watcher:
    """Turns readings into the events to report. Pure apart from the clock it
    is handed, so it can be tested without a battery."""

    def __init__(self):
        self.drain = Drain()
        self.seen = 'ok'  # the condition as last read
        self.seen_since = None
        self.reported = 'ok'  # the condition the phone was last told about
        self.low_sent = False
        self.mains = None

    def step(self, mains, reading, now):
        if mains and self.mains is False:
            # The charge fell while unplugged; that drop says nothing about
            # the charger that just came back, so the trend starts over.
            self.drain.history.clear()
        self.mains = mains
        draining = self.drain.update(reading, now)
        cond = condition(mains, draining)
        if cond != self.seen:
            self.seen, self.seen_since = cond, now
        events = []
        if cond == 'ok':
            if self.reported != 'ok':
                events.append('power_restored')
                self.reported, self.low_sent = 'ok', False
            return events
        if now - self.seen_since < GRACE:
            return events
        if cond != self.reported:
            events.append(cond)
            self.reported = cond
        percent = reading[0] if reading else None
        if percent is not None and percent < LOW_PERCENT and not self.low_sent:
            events.append('battery_low')
            self.low_sent = True
        return events


def send(config, event, percent):
    """True when done with this report (sent, or refused as malformed)."""
    body = json.dumps({'host': config.get('HOST_NAME') or 'Surface', 'event': event,
                       'percent': percent}).encode()
    request = urllib.request.Request(
        config['LUNASCHAL_URL'].rstrip('/') + '/api/push/host-alert', data=body, method='POST',
        headers={'Content-Type': 'application/json',
                 'Authorization': f"Bearer {config['HOST_ALERT_TOKEN']}"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            print(f'power-alert: sent {event}: {response.read().decode()[:200]}', flush=True)
            return True
    except urllib.error.HTTPError as e:
        print(f'power-alert: {event} refused: {e.code} {e.read().decode()[:200]}', flush=True)
        return e.code == 400  # anything else (401 before the token is set, 404 before deploy) retries
    except (urllib.error.URLError, OSError) as e:
        print(f'power-alert: {event} not sent, will retry: {e}', flush=True)
        return False


def main():
    config = load_config()
    if not config.get('LUNASCHAL_URL') or not config.get('HOST_ALERT_TOKEN'):
        raise SystemExit(f'power-alert: set LUNASCHAL_URL and HOST_ALERT_TOKEN in {CONFIG}')
    found = supplies()
    mains_paths = found.get('Mains', [])
    bat = (found.get('Battery') or [None])[0]
    watcher = Watcher()
    pending = []  # [event, percent] not yet sent, oldest first
    next_try = 0.0
    last_line = None
    while True:
        now = time.monotonic()
        mains, reading = read_mains(mains_paths), read_battery(bat)
        line = f'mains={mains} battery={reading} condition={watcher.seen}'
        for event in watcher.step(mains, reading, now):
            print(f'power-alert: {event} ({line})', flush=True)
            pending.append([event, reading[0] if reading else None])
        if line != last_line and watcher.seen != 'ok':
            print(f'power-alert: {line}', flush=True)
        last_line = line
        del pending[:-8]  # a long outage of the server keeps the latest few
        if pending and now >= next_try:
            while pending and send(config, *pending[0]):
                pending.pop(0)
            next_try = now + RETRY
        time.sleep(POLL)


if __name__ == '__main__':
    main()

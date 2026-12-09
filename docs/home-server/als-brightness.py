#!/usr/bin/env python3
"""Follow the room's light with the wall Surface's backlight.

Reads the ambient light sensor, smooths it, and eases the backlight toward a
target on a log curve. Never above CAP: the Surface runs warm behind the
panel when it is taped to the wall.

When the battery is going down, the cap drops at once instead of gliding:
the screen is the biggest draw, and on 2026-12-08 the Surface ran flat while
plugged in. "Going down" is the battery saying Discharging, or its charge
falling over the last few minutes whatever it says, since a charger that
cannot keep up can still report the battery as charging or full.

Writes go through logind's SetBrightness on the seat0 session, which lets the
logged-in user set the backlight without root or a udev rule.
"""

import collections
import glob
import math
import subprocess
import time

CAP = 0.50  # hard ceiling, fraction of max_brightness
FLOOR = 0.04  # darkest it goes, in a dark room
FULL_LUX = 170  # lux at which the cap is reached (12 lux ≈ 27%)
POLL = 2.0  # seconds between sensor reads
SMOOTH = 0.15  # EMA weight per read; ~15 s to settle
STEP = 0.01  # most the backlight moves per read, so changes are a glide
DEADBAND = 0.015  # ignore targets this close to where we are

DRAIN_CAP = 0.12  # ceiling while the battery is going down
LOW_CAP = FLOOR  # ceiling once it is also below LOW_PERCENT
LOW_PERCENT = 30
TREND_WINDOW = 600  # seconds of charge history behind the trend check
TREND_DROP = 2  # percentage points lost within the window that count as draining

BACKLIGHT = '/sys/class/backlight/intel_backlight'
POWER_SUPPLY = '/sys/class/power_supply'


def find_als():
    for d in glob.glob('/sys/bus/iio/devices/iio:device*'):
        try:
            if open(f'{d}/name').read().strip() == 'als':
                return d
        except OSError:
            pass
    raise SystemExit('no ambient light sensor')


def read_lux(als):
    raw = float(open(f'{als}/in_illuminance_raw').read())
    scale = float(open(f'{als}/in_illuminance_scale').read())
    offset = float(open(f'{als}/in_illuminance_offset').read())
    return max(0.0, (raw + offset) * scale)


def find_battery():
    for d in sorted(glob.glob(f'{POWER_SUPPLY}/*')):
        try:
            if open(f'{d}/type').read().strip() == 'Battery':
                return d
        except OSError:
            pass
    return None


def read_battery(bat):
    """(percent, status) or None when there is no battery to read."""
    if bat is None:
        return None
    try:
        percent = int(open(f'{bat}/capacity').read())
        status = open(f'{bat}/status').read().strip()
    except (OSError, ValueError):
        return None
    return percent, status


class Drain:
    """Is the battery going down? Status first, the charge trend as backup."""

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
            return False  # climbing back since its lowest point: recovering
        return max(charges) - percent >= TREND_DROP


def cap_for(reading, draining):
    if not draining:
        return CAP
    if reading is not None and reading[0] < LOW_PERCENT:
        return LOW_CAP
    return DRAIN_CAP


def target_for(lux):
    t = math.log10(lux + 1) / math.log10(FULL_LUX + 1)
    return FLOOR + (CAP - FLOOR) * min(1.0, max(0.0, t))


def seat_session():
    out = subprocess.run(
        ['loginctl', 'list-sessions', '--no-legend'],
        capture_output=True, text=True, check=True,
    ).stdout
    for line in out.splitlines():
        cols = line.split()
        if len(cols) >= 4 and cols[3] == 'seat0':
            return cols[0]
    return None


def set_brightness(value):
    session = seat_session()
    if session is None:
        return False
    path = subprocess.run(
        ['busctl', 'call', 'org.freedesktop.login1', '/org/freedesktop/login1',
         'org.freedesktop.login1.Manager', 'GetSession', 's', session],
        capture_output=True, text=True, check=True,
    ).stdout.split('"')[1]
    subprocess.run(
        ['busctl', 'call', 'org.freedesktop.login1', path,
         'org.freedesktop.login1.Session', 'SetBrightness', 'ssu',
         'backlight', BACKLIGHT.rsplit('/', 1)[1], str(value)],
        check=True,
    )
    return True


def main():
    als = find_als()
    top = int(open(f'{BACKLIGHT}/max_brightness').read())
    level = int(open(f'{BACKLIGHT}/brightness').read()) / top
    bat = find_battery()
    drain = Drain()
    smooth = None
    cap = CAP
    while True:
        try:
            reading = read_battery(bat)
            new_cap = cap_for(reading, drain.update(reading, time.monotonic()))
            if new_cap != cap:
                print(f'als-brightness: cap {cap:.2f} -> {new_cap:.2f} (battery {reading})', flush=True)
                cap = new_cap
            lux = read_lux(als)
            # Smooth in log space so a lamp switching on is one step, not a spike.
            ll = math.log10(lux + 1)
            smooth = ll if smooth is None else smooth + SMOOTH * (ll - smooth)
            goal = min(cap, target_for(10 ** smooth - 1))
            if level > cap:
                level = cap  # drop straight to the cap; never glide down to it
                set_brightness(max(1, round(level * top)))
            elif abs(goal - level) > DEADBAND:
                level += max(-STEP, min(STEP, goal - level))
                set_brightness(max(1, round(level * top)))
        except (OSError, subprocess.CalledProcessError, IndexError) as e:
            print(f'als-brightness: {e}', flush=True)
        time.sleep(POLL)


if __name__ == '__main__':
    main()

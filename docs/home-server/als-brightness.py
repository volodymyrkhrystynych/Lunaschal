#!/usr/bin/env python3
"""Follow the room's light with the wall Surface's backlight.

Reads the ambient light sensor, smooths it, and eases the backlight toward a
target on a log curve. Never above CAP: the Surface runs warm behind the
panel when it is taped to the wall.

When the battery is going down, the cap drops at once instead of gliding:
the screen is the biggest draw, and on 2026-12-08 the Surface ran flat while
plugged in. "Going down" is the battery saying Discharging, or its charge
falling over the last 45 minutes whatever it says, since a charger that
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
TREND_WINDOW = 2700  # seconds of charge history behind the trend check: 2 points
#   in 45 min is about 1 W net on this 42 Wh battery, so a charger that only
#   half keeps up is caught, not just a dead one
NEAR_FULL = 90  # topped off: a little drift up here is the firmware, not a fault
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
    """Is the battery going down? The status first, the charge as backup: a
    charger that cannot keep up can still report Charging, Full or Not
    charging while the charge falls.

    The answer latches. Once the charge has fallen TREND_DROP points within
    TREND_WINDOW, it stays "draining" until the charge has climbed TREND_DROP
    above the lowest it reached, or a charger takes over from Discharging.
    Without the latch, a whole-percent gauge falling slowly drifts in and out
    of the window and the answer flips every few minutes, and one reading
    that ticks up by 1% ends it. A failed read keeps the last answer.

    A battery at NEAR_FULL or above that says Full or Not charging is topped
    off: the firmware lets it drift a little before topping it up again, and
    that is not a charger failing.
    """

    def __init__(self):
        self.history = collections.deque()
        self.draining = False
        self.low = None
        self.status = None

    def reset(self):
        self.history.clear()
        self.draining, self.low = False, None

    def update(self, reading, now):
        if reading is None:
            return self.draining
        percent, status = reading
        if self.status == 'Discharging' and (status in ('Charging', 'Full') or (
                status == 'Not charging' and percent >= NEAR_FULL)):
            self.reset()  # a charger took over; the fall before it says nothing about it
        self.status = status
        self.history.append((now, percent))
        while self.history and now - self.history[0][0] > TREND_WINDOW:
            self.history.popleft()
        if status == 'Discharging':
            self.draining = True
        elif not self.draining:
            topped_off = percent >= NEAR_FULL and status in ('Full', 'Not charging')
            if topped_off or max(p for _, p in self.history) - percent < TREND_DROP:
                return False
            self.draining = True
        self.low = percent if self.low is None else min(self.low, percent)
        if status != 'Discharging' and percent >= self.low + TREND_DROP:
            self.reset()  # climbing back for real, not one tick of gauge noise
        return self.draining


def cap_for(reading, draining):
    if not draining:
        return CAP
    if reading is not None and reading[0] < LOW_PERCENT:
        return LOW_CAP
    return DRAIN_CAP


def next_level(level, goal, cap):
    """Where the backlight goes next: straight down to the cap if it is above
    it, never a glide; otherwise one STEP toward the goal, outside the deadband."""
    if level > cap:
        return cap
    if abs(goal - level) > DEADBAND:
        return level + max(-STEP, min(STEP, goal - level))
    return level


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
            new_cap = cap_for(reading, drain.update(reading, time.clock_gettime(time.CLOCK_BOOTTIME)))
            if new_cap != cap:
                print(f'als-brightness: cap {cap:.2f} -> {new_cap:.2f} (battery {reading})', flush=True)
                cap = new_cap
            lux = read_lux(als)
            # Smooth in log space so a lamp switching on is one step, not a spike.
            ll = math.log10(lux + 1)
            smooth = ll if smooth is None else smooth + SMOOTH * (ll - smooth)
            goal = min(cap, target_for(10 ** smooth - 1))
            new = next_level(level, goal, cap)
            # `level` moves only once the write has landed, so a failed one
            # (no seat session yet, logind busy) is tried again next read
            # rather than recorded as done; above all the drop to the cap.
            if new != level and set_brightness(max(1, round(new * top))):
                level = new
        except (OSError, subprocess.CalledProcessError, IndexError) as e:
            print(f'als-brightness: {e}', flush=True)
        time.sleep(POLL)


if __name__ == '__main__':
    main()

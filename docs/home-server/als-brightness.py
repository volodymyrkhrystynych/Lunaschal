#!/usr/bin/env python3
"""Follow the room's light with the wall Surface's backlight.

Reads the ambient light sensor, smooths it, and eases the backlight toward a
target on a log curve. Never above CAP: the Surface runs warm behind the
panel when it is taped to the wall.

Writes go through logind's SetBrightness on the seat0 session, which lets the
logged-in user set the backlight without root or a udev rule.
"""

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

BACKLIGHT = '/sys/class/backlight/intel_backlight'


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
    smooth = None
    while True:
        try:
            lux = read_lux(als)
            # Smooth in log space so a lamp switching on is one step, not a spike.
            ll = math.log10(lux + 1)
            smooth = ll if smooth is None else smooth + SMOOTH * (ll - smooth)
            goal = min(CAP, target_for(10 ** smooth - 1))
            if level > CAP:
                level = CAP  # drop straight to the cap; never glide down from 100%
                set_brightness(round(level * top))
            elif abs(goal - level) > DEADBAND:
                level += max(-STEP, min(STEP, goal - level))
                set_brightness(max(1, round(level * top)))
        except (OSError, subprocess.CalledProcessError, IndexError) as e:
            print(f'als-brightness: {e}', flush=True)
        time.sleep(POLL)


if __name__ == '__main__':
    main()

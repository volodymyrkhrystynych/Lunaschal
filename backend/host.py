"""Which machine this server runs on, for the features that only work on the desktop.

Some features act on the machine the server process runs on: the gaming lock
closes game launchers found in its `/proc`, meeting recording captures its
sound card, the Code agent runs Docker containers there, and meeting
transcription needs its CPU and RAM. While the server ran on the desktop that
was the same thing. On the Surface (docs/home-server/README.md) the gaming lock
would watch the wrong machine and the rest cannot run at all.

`LUNASCHAL_DESKTOP_FEATURES=0` in the server's `.env` switches them off. It is
an environment setting rather than a settings row because it describes the
machine, not the user's data: the same database moves between machines, and a
flag stored in it would come along and be wrong on arrival. Default on, so
nothing changes on the desktop.

Off, the background loops do not start and the routes that would start the
work answer 409 with `DESKTOP_ONLY_MESSAGE` and `desktopOnly: true`. Records
already made stay readable. Bringing the features back through a helper on the
desktop is later work.
"""
from __future__ import annotations

import functools
import os

DESKTOP_ONLY_MESSAGE = ('This runs on the desktop, and the server is on another '
                        'machine for now.')


def desktop_features() -> bool:
    """Whether this server may use the desktop-only features."""
    return (os.environ.get('LUNASCHAL_DESKTOP_FEATURES') or '1').strip().lower() not in (
        '0', 'false', 'no', 'off')


def desktop_only(view):
    """Route decorator: 409 instead of running when the features are off."""
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        if not desktop_features():
            from flask import jsonify
            return jsonify({'error': DESKTOP_ONLY_MESSAGE, 'desktopOnly': True}), 409
        return view(*args, **kwargs)
    return wrapper

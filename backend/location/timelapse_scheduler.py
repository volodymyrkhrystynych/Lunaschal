"""Render each finished month's timelapse (timelapse.py), once a day in a
window of its own.

Modelled on backend/torrent/scheduler.py: a pure `tick()` that carries its own
`last_run_date`, so the decision is testable without threads or a clock, and
a loop no single failure can kill. No model call, so no llama slot.

Each run looks at the last three finished months and renders any whose
current version is not on disk: last month on the 1st, and again whenever a
late upload changes one of them. Older months are rendered only on request
(`POST /api/location/timelapses/<month>`, or `python -m backend.location.timelapse`).
"""
import datetime
import logging
import os
import threading
import time

from backend.day_boundary import day_key_for
from backend.location import timelapse

logger = logging.getLogger(__name__)

_POLL_SECONDS = 300

# After torrents' purge (08:00–09:00): the others' windows are all earlier,
# and a render keeps a CPU core busy for a minute or two.
WINDOW_START_HOUR = 9
WINDOW_END_HOUR = 10
MONTHS_BACK = 3


def run_once(today: str | None = None) -> dict[str, str]:
    """Render whatever is missing or stale. {month: outcome}."""
    results = {}
    for month in timelapse.finished_months(today or day_key_for(), MONTHS_BACK):
        try:
            if timelapse.version(month) is None:
                continue
            if timelapse.is_current(month):
                results[month] = 'current'
                continue
            timelapse.render_month(month)
            results[month] = 'rendered'
        except timelapse.TimelapseUnavailable as e:
            # ffmpeg missing or failing will not be fixed by the next month.
            logger.warning('timelapse %s: %s', month, e)
            results[month] = 'unavailable'
            break
        except Exception:
            logger.exception('timelapse %s failed', month)
            results[month] = 'error'
    return results


def tick(*, now: datetime.datetime | None = None,
         last_run_date: datetime.date | None = None) -> tuple[dict, datetime.date | None]:
    now = now or datetime.datetime.now()
    if not WINDOW_START_HOUR <= now.hour < WINDOW_END_HOUR or last_run_date == now.date():
        return {}, last_run_date
    return run_once(day_key_for(int(now.timestamp()))), now.date()


def _loop() -> None:
    last = None
    while True:
        try:
            _, last = tick(last_run_date=last)
        except Exception as e:
            logger.warning('Timelapse scheduler tick failed: %s', e)
        time.sleep(_POLL_SECONDS)


def start_timelapse_scheduler() -> None:
    # Werkzeug debug reloader forks two processes; only start in the child.
    if os.environ.get('WERKZEUG_RUN_MAIN') != 'true' and os.environ.get('FLASK_DEBUG'):
        return
    threading.Thread(target=_loop, daemon=True, name='timelapse-scheduler').start()

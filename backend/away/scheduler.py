"""The away profile's loop: one tick a minute, on the desktop only.

Cheap when idle — a settings read and, only while the feature is on, one query
against the location trail — so it never needs a window of its own. It makes no
model call; the model service is consulted only to see whether a chat is going.
"""
import logging
import os
import shutil
import threading

from backend.away import controller
from backend.away.desktop import Hyprland, NoDesktop
from backend.db.connection import get_db

logger = logging.getLogger(__name__)
INTERVAL_S = 60
_started = False


def make_desktop():
    return Hyprland() if shutil.which('hyprctl') else NoDesktop()


def run_once(now: int | None = None, *, desktop=None) -> dict:
    """One tick with the real seams: the router for the model, hyprctl for the windows."""
    from backend.ai.provider import get_model
    from backend.routes.settings import check_chat_model, load_chat_model, switch_chat_model
    return controller.tick(get_db(), now, desktop=desktop or make_desktop(),
                           switch_model=switch_chat_model, get_model=get_model,
                           check_model=check_chat_model, load_model=load_chat_model)


def _loop():
    wake = threading.Event()
    while True:
        try:
            run_once()
        except Exception:
            logger.exception('Away profile tick failed')
        wake.wait(INTERVAL_S)


def start():
    global _started
    if _started or os.environ.get('LUNASCHAL_NO_SCHEDULERS'):
        return
    if os.environ.get('WERKZEUG_RUN_MAIN') != 'true' and os.environ.get('FLASK_DEBUG'):
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name='away-profile').start()

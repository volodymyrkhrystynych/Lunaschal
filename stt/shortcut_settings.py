"""The listener's global shortcuts, read from the server that stores them.

The listener is spawned by the Flask app it reads them from, a few seconds
before that app accepts connections. It used to ask once and treat a refused
connection as "no shortcuts configured": every key came back empty, keyboard
monitoring was switched off, and the process stayed up looking healthy while
no shortcut worked until the next restart happened to win the race. So the
settings are waited for rather than asked for: a server that is not answering
yet is retried, and only an answer from it decides what is configured.
"""
import logging
import time

logger = logging.getLogger(__name__)

# (name, settings field, environment fallback)
SHORTCUTS = (
    ('paste', 'sttPasteKey', 'STT_PASTE_KEY'),
    ('voice', 'sttVoiceKey', 'STT_VOICE_KEY'),
    ('journal', 'sttJournalKey', 'STT_JOURNAL_KEY'),
    ('screenshot', 'sttScreenshotKey', 'STT_SCREENSHOT_KEY'),
)

FIRST_DELAY = 0.5
MAX_DELAY = 5.0
LOG_EVERY = 30.0


def fetch_settings(session, url, timeout=3):
    """One read of `/api/settings`; raises unless the server answered with them."""
    response = session.get(url.rstrip('/') + '/api/settings', timeout=timeout)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError(f'unexpected settings payload: {type(data).__name__}')
    return data


def wait_for_settings(session, url, *, sleep=time.sleep, clock=time.monotonic):
    """The server's settings, retrying with backoff until it answers.

    Never gives up: without the server there is nothing for a shortcut to do
    (transcription and the journal both live there), so waiting costs nothing,
    while giving up is exactly the silent no-shortcuts state this replaces.
    A warning is logged on the first failure and every LOG_EVERY seconds.
    """
    delay = FIRST_DELAY
    last_logged = None
    failures = 0
    while True:
        try:
            data = fetch_settings(session, url)
        except Exception as exc:
            failures += 1
            now = clock()
            if last_logged is None or now - last_logged >= LOG_EVERY:
                logger.warning(
                    'Shortcuts not loaded yet: %s is not answering (%s). '
                    'Keyboard shortcuts start once it does.', url, exc)
                last_logged = now
            sleep(delay)
            delay = min(delay * 2, MAX_DELAY)
            continue
        if failures:
            logger.info('Read shortcuts from %s after %d failed attempt(s).', url, failures)
        return data


def resolve_keys(data, environ):
    """Each shortcut's evdev combo, or None when it is not configured.

    The server's value wins. The screenshot shortcut alone treats an empty
    string as an explicit "off" that the environment cannot override, which is
    how Settings disables it; the others fall back on any empty value.
    """
    keys = {}
    for name, field, env in SHORTCUTS:
        value = data.get(field)
        if name == 'screenshot':
            keys[name] = value if value is not None else environ.get(env)
        else:
            keys[name] = value or environ.get(env)
    return keys

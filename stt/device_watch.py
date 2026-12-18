"""Keeps one monitor thread per keyboard, picking devices up as they appear.

The listener used to look for keyboards once, at startup. A keyboard that was
unplugged ended its monitor thread for good, and the same keyboard plugged back
in was never read again, so every shortcut went dead while the process looked
healthy. This owns the other half: it rescans, and starts a monitor for any
device path that has none.

Pure of evdev on purpose: ``find`` and ``monitor`` are passed in, so the
behaviour is testable without a keyboard or the listener's audio imports.
"""
import logging
import threading
import time
from typing import Callable, Iterable

logger = logging.getLogger(__name__)

RESCAN_SECONDS = 3.0


class DeviceWatcher:
    def __init__(self, find: Callable[[], Iterable], monitor: Callable,
                 interval: float = RESCAN_SECONDS,
                 sleep: Callable[[float], None] = time.sleep):
        self._find = find
        self._monitor = monitor
        self._interval = interval
        self._sleep = sleep
        self._active: set[str] = set()
        self._lock = threading.Lock()

    def active_paths(self) -> set[str]:
        with self._lock:
            return set(self._active)

    def rescan(self, devices: Iterable | None = None) -> list:
        """Start a monitor for each found device that has none. Returns those.

        ``devices`` lets startup hand over the scan it already made.
        """
        started = []
        for device in (self._find() if devices is None else devices):
            with self._lock:
                if device.path in self._active:
                    # Already watched: this scan's handle is a duplicate fd.
                    _close(device)
                    continue
                self._active.add(device.path)
            threading.Thread(target=self._run, args=(device,), daemon=True).start()
            started.append(device)
        return started

    def _run(self, device) -> None:
        try:
            self._monitor(device)
        except Exception:
            logger.exception('Keyboard monitor for %s failed', device.path)
        finally:
            # Free the path so the device is picked up again when it returns.
            with self._lock:
                self._active.discard(device.path)
            _close(device)

    def run_forever(self) -> None:
        while True:
            self._sleep(self._interval)
            try:
                for device in self.rescan():
                    logger.info('Keyboard connected: %s (%s)', device.name, device.path)
            except Exception:
                # A failed scan must not end the loop that is the only way back.
                logger.exception('Keyboard rescan failed')


def _close(device) -> None:
    try:
        device.close()
    except Exception:
        pass

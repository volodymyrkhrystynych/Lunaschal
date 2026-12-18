"""A keyboard that is unplugged and plugged back in is read again."""
import threading

from stt.device_watch import DeviceWatcher


class Dev:
    def __init__(self, path, name='kb'):
        self.path = path
        self.name = name
        self.closed = False

    def close(self):
        self.closed = True


class Fixture:
    """Fake keyboards: a monitor blocks until its device is 'unplugged'."""

    def __init__(self):
        self.plugged: dict[str, threading.Event] = {}
        self.monitored: list[Dev] = []
        self.started = threading.Event()

    def plug(self, path):
        self.plugged[path] = threading.Event()

    def unplug(self, path):
        self.plugged.pop(path).set()  # the monitor's read loop raises OSError

    def find(self):
        return [Dev(p) for p in list(self.plugged)]

    def monitor(self, device):
        gone = self.plugged[device.path]
        self.monitored.append(device)
        self.started.set()
        gone.wait(5)

    def wait_started(self):
        assert self.started.wait(5)
        self.started.clear()


def wait_until(predicate):
    done = threading.Event()
    for _ in range(500):
        if predicate():
            return True
        done.wait(0.01)
    return False


def test_a_replugged_keyboard_gets_a_new_monitor():
    fx = Fixture()
    fx.plug('/dev/input/event8')
    watcher = DeviceWatcher(fx.find, fx.monitor)

    assert len(watcher.rescan()) == 1
    fx.wait_started()

    fx.unplug('/dev/input/event8')
    assert wait_until(lambda: not watcher.active_paths())
    assert watcher.rescan() == []  # nothing plugged: not an error

    fx.plug('/dev/input/event8')  # same path, as a re-enumerated USB device gets
    assert len(watcher.rescan()) == 1
    fx.wait_started()
    assert len(fx.monitored) == 2


def test_a_watched_keyboard_is_not_monitored_twice_and_its_handle_is_closed():
    fx = Fixture()
    fx.plug('/dev/input/event2')
    watcher = DeviceWatcher(fx.find, fx.monitor)
    watcher.rescan()
    fx.wait_started()

    duplicates = [Dev('/dev/input/event2')]
    assert watcher.rescan(duplicates) == []
    assert duplicates[0].closed
    assert len(fx.monitored) == 1
    fx.unplug('/dev/input/event2')


def test_a_second_keyboard_appearing_later_is_picked_up():
    fx = Fixture()
    fx.plug('/dev/input/event8')
    watcher = DeviceWatcher(fx.find, fx.monitor)
    watcher.rescan()
    fx.wait_started()

    fx.plug('/dev/input/event2')
    started = watcher.rescan()
    assert [d.path for d in started] == ['/dev/input/event2']
    assert watcher.active_paths() == {'/dev/input/event8', '/dev/input/event2'}
    fx.unplug('/dev/input/event8')
    fx.unplug('/dev/input/event2')


def test_a_monitor_that_crashes_frees_its_path_and_closes_the_device():
    crashed = threading.Event()
    seen = []

    def monitor(device):
        seen.append(device)
        crashed.set()
        raise RuntimeError('read loop blew up')

    watcher = DeviceWatcher(lambda: [Dev('/dev/input/event8')], monitor)
    watcher.rescan()
    assert crashed.wait(5)
    assert wait_until(lambda: not watcher.active_paths())
    assert seen[0].closed
    assert len(watcher.rescan()) == 1  # and it is tried again


def test_the_loop_survives_a_failed_scan():
    scans = []

    class Stop(BaseException):
        pass

    def find():
        scans.append(1)
        if len(scans) == 1:
            raise OSError('udev hiccup')
        return []

    def sleep(_):
        if len(scans) >= 3:
            raise Stop

    watcher = DeviceWatcher(find, lambda d: None, sleep=sleep)
    try:
        watcher.run_forever()
    except Stop:
        pass
    assert len(scans) == 3  # kept scanning after the first one raised

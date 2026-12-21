"""The desktop half of the away profile: close the windows that hold VRAM, and
bring them back where they were. Hyprland only (`hyprctl`), on the machine the
server runs on (backend/host.py's `desktop_features`).

Three things here are learned from the machine rather than guessable:

* **hyprctl needs its environment recovered.** lunaschal.service starts before
  Hyprland exports `HYPRLAND_INSTANCE_SIGNATURE`, so a server-side call has to
  find the live instance itself (the same recovery stt/screenshots.py does).
* **This Hyprland (0.57) dispatches Lua**: `hl.dsp.exec_cmd(cmd, {workspace="8
  silent"})`. The legacy `exec [workspace 8 silent] cmd` is a syntax error
  there, so it is only the fallback, for an older compositor.
* **`ok` proves nothing.** Moving a window that does not exist answers `ok`, and
  exec answers `ok` for a program that dies at once. Success is judged by
  listing the clients afterwards, never by the dispatch reply.

What gets closed is a fixed list (`APPS`), because the point is the VRAM they
hold, not tidiness: Discord, Steam and this app's own window. Never the
terminal the user's session may live in. Signals go only to the window's own
process tree, never to us, our parents, init, or another user's process.
"""
import json
import logging
import os
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

logger = logging.getLogger(__name__)

PROC = Path('/proc')


class DesktopError(RuntimeError):
    pass


@dataclass(frozen=True)
class AppSpec:
    name: str
    matches: Callable[[dict, list[str]], bool]     # (client, its cmdline argv)
    launch: Callable[[list[str]], list[str]]       # cmdline argv -> argv to relaunch
    keep_cwd: bool = False
    shutdown: tuple[str, ...] | None = None        # a polite way out before signals
    # The window may be a helper: signal from the topmost ancestor that is one
    # of these programs. Matched by program name, never by a word anywhere in
    # the command line: `kitty -e steam` or a tmux session called "steam" would
    # otherwise count as Steam, and the terminal would be signalled with it.
    family: frozenset[str] = frozenset()
    # Set for an app that may be hosting something the user is in the middle of
    # (a game under Steam): the programs that are the app's own plumbing. Any
    # other process in its tree is somebody's session, and the app is left open.
    plumbing: frozenset[str] | None = None
    # Program-name prefixes that count as plumbing too (`pressure-vessel-*`).
    plumbing_prefixes: tuple[str, ...] = ()
    # Never escalate to SIGKILL: a polite stop that did not work is reported.
    graceful_only: bool = False


def _discord(client, argv):
    return client.get('class', '').lower() == 'discord'


def _steam(client, argv):
    return client.get('class', '').lower() == 'steam'


def _lunaschal(client, argv):
    return (client.get('class') == 'python3' and '--server-url' in argv
            and any(a == 'main.py' or a.endswith('/main.py') for a in argv))


APPS: tuple[AppSpec, ...] = (
    # Discord's own argv carries one-shot flags (`--url --`); only the binary is relaunched.
    AppSpec('discord', _discord, lambda argv: argv[:1]),
    # The window's process is steamwebhelper; the client is started as `steam`.
    AppSpec('steam', _steam, lambda argv: ['steam'], shutdown=('steam', '-shutdown'),
            family=frozenset({'steam', 'steam.sh', 'bin_steam.sh', 'steamwebhelper'}),
            plumbing=frozenset({'steam', 'steam.sh', 'bin_steam.sh', 'steamwebhelper', 'srt-logger',
                                'steam-runtime-launcher-service', 'pv-adverb', 'steamerrorreporter',
                                'fossilize_replay', 'gldriverquery', 'vulkandriverquery',
                                # the container runtime and launch wrappers a game is started through;
                                # a game itself is a child of these and so still blocks
                                'bwrap', 'pv-bwrap', 'reaper', 'steam-runtime-supervisor',
                                'steam-runtime-launch-client', 'steam-launch-wrapper',
                                'gameoverlayui', 'gameoverlayui64', 'steam-runtime-system-info'}),
            plumbing_prefixes=('pressure-vessel-', 'pv-'),
            graceful_only=True),
    # This app's own window, a client of the server: relaunched exactly as it was run.
    AppSpec('lunaschal', _lunaschal, lambda argv: argv, keep_cwd=True),
)
_SPECS = {a.name: a for a in APPS}


_SHELLS = frozenset({'sh', 'bash', 'dash', 'zsh'})


def program_of(argv: list[str]) -> str:
    """The program a command line runs: its executable's file name, or the
    script's when the executable is a shell (`/bin/bash /usr/bin/steam`)."""
    if not argv:
        return ''
    name = argv[0].rsplit('/', 1)[-1]
    if name in _SHELLS:
        script = next((a for a in argv[1:] if not a.startswith('-')), '')
        return script.rsplit('/', 1)[-1]
    return name


def lua_str(value: str) -> str:
    """A Lua double-quoted string literal. Refuses control characters it cannot
    escape rather than emit something Hyprland would run differently."""
    out = []
    for ch in value:
        if ch == '\\':
            out.append('\\\\')
        elif ch == '"':
            out.append('\\"')
        elif ch == '\n':
            out.append('\\n')
        elif ch == '\r':
            out.append('\\r')
        elif ord(ch) < 32:
            raise DesktopError(f'control character {ord(ch)} in a command')
        else:
            out.append(ch)
    return '"' + ''.join(out) + '"'


def hyprland_env(environ=None, runtime: Path | None = None) -> dict:
    """The environment hyprctl needs, recovered when it was never inherited."""
    env = dict(os.environ if environ is None else environ)
    base = runtime or Path(env.get('XDG_RUNTIME_DIR') or f'/run/user/{os.getuid()}')
    hypr = base / 'hypr'
    current = env.get('HYPRLAND_INSTANCE_SIGNATURE')
    if current and env.get('WAYLAND_DISPLAY') and (hypr / current / '.socket.sock').exists():
        return env
    try:
        dirs = sorted((d for d in hypr.iterdir() if d.is_dir()), key=lambda d: d.stat().st_mtime, reverse=True)
    except OSError:
        return env
    dirs.sort(key=lambda d: d.name != current)
    for instance in dirs:
        try:
            lines = (instance / 'hyprland.lock').read_text().split()
        except OSError:
            continue
        if len(lines) >= 2 and lines[0].isdigit() and _alive(int(lines[0])) \
                and (instance / '.socket.sock').exists():
            env['HYPRLAND_INSTANCE_SIGNATURE'], env['WAYLAND_DISPLAY'] = instance.name, lines[1]
            break
    return env


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


class Hyprland:
    available = True

    def __init__(self, *, run=subprocess.run, env_fn=hyprland_env, proc: Path = PROC, kill=os.kill,
                 sleep=time.sleep, clock=time.monotonic, uid: int | None = None, self_pid: int | None = None,
                 grace_s: float = 8.0, reopen_wait_s: float = 45.0, settle_s: float = 15.0):
        self._run, self._env_fn, self._proc, self._kill = run, env_fn, proc, kill
        self._sleep, self._clock = sleep, clock
        self._uid = os.getuid() if uid is None else uid
        self._self = os.getpid() if self_pid is None else self_pid
        self.grace_s, self.reopen_wait_s, self.settle_s = grace_s, reopen_wait_s, settle_s

    # -- hyprctl --------------------------------------------------------

    def _hyprctl(self, *args: str) -> str:
        result = self._run(['hyprctl', *args], capture_output=True, text=True, timeout=10,
                           env=self._env_fn())
        out = (result.stdout or '').strip()
        if result.returncode != 0 or out.startswith('error'):
            raise DesktopError(f'hyprctl {" ".join(args[:2])} failed: {out or result.stderr}'[:300])
        return out

    def clients(self) -> list[dict]:
        try:
            data = json.loads(self._hyprctl('-j', 'clients'))
        except ValueError as e:
            raise DesktopError(f'hyprctl clients returned no JSON: {e}') from None
        return [c for c in data if isinstance(c, dict)]

    # -- /proc ----------------------------------------------------------

    def _argv(self, pid: int) -> list[str]:
        try:
            raw = (self._proc / str(pid) / 'cmdline').read_bytes()
        except OSError:
            return []
        return [a.decode(errors='replace') for a in raw.split(b'\0') if a]

    def _cwd(self, pid: int) -> str | None:
        try:
            return os.readlink(self._proc / str(pid) / 'cwd')
        except OSError:
            return None

    def _ppids(self) -> dict[int, int]:
        out = {}
        try:
            entries = list(self._proc.iterdir())
        except OSError:
            return out
        for d in entries:
            if not d.name.isdigit():
                continue
            try:
                stat = (d / 'stat').read_text()
                # comm may contain spaces and parentheses: the fields after the LAST ')' are fixed.
                out[int(d.name)] = int(stat.rsplit(')', 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
        return out

    def _owned(self, pid: int) -> bool:
        try:
            return (self._proc / str(pid)).stat().st_uid == self._uid
        except OSError:
            return False

    def _protected(self) -> set[int]:
        """Us, and everything we were started by: signalling those would end
        the very session doing this."""
        ppids, keep, pid = self._ppids(), {0, 1, self._self}, self._self
        while pid in ppids and ppids[pid] not in keep:
            keep.add(ppids[pid])
            pid = ppids[pid]
        return keep

    def _family_root(self, pid: int, family: frozenset[str]) -> int:
        """The window's process, or — for an app whose window is a helper — the
        topmost ancestor still running that app, so a stubborn client is stopped
        at its root and not just its helper (which it would respawn)."""
        if not family:
            return pid
        ppids, protected = self._ppids(), self._protected()
        while True:
            parent = ppids.get(pid)
            if parent is None or parent in protected or program_of(self._argv(parent)) not in family:
                return pid
            pid = parent

    def _tree(self, root: int) -> list[int]:
        """`root` and its descendants, leaves first, minus anything protected
        or not ours."""
        ppids = self._ppids()
        kids: dict[int, list[int]] = {}
        for child, parent in ppids.items():
            kids.setdefault(parent, []).append(child)
        order, stack = [], [root]
        while stack:
            pid = stack.pop()
            order.append(pid)
            stack.extend(kids.get(pid, []))
        protected = self._protected()
        return [p for p in reversed(order) if p not in protected and self._owned(p)]

    # -- the apps -------------------------------------------------------

    def snapshot(self) -> list[dict]:
        """One entry per listed app that has a window now: where it was and how
        to start it again. Read-only."""
        entries, seen = [], set()
        for client in self.clients():
            pid = client.get('pid')
            if not isinstance(pid, int) or pid <= 1:
                continue
            argv = self._argv(pid)
            for spec in APPS:
                if spec.name in seen or not spec.matches(client, argv):
                    continue
                launch = spec.launch(argv)
                if not launch:
                    continue
                seen.add(spec.name)
                workspace = (client.get('workspace') or {}).get('id')
                entries.append({'name': spec.name, 'pid': pid, 'address': client.get('address'),
                                'workspace': workspace if isinstance(workspace, int) and workspace > 0 else None,
                                'launch': launch, 'cwd': self._cwd(pid) if spec.keep_cwd else None})
        return entries

    def _open(self, name: str) -> list[dict]:
        spec = _SPECS[name]
        return [c for c in self.clients()
                if isinstance(c.get('pid'), int) and spec.matches(c, self._argv(c['pid']))]

    def _wait(self, predicate, seconds: float) -> bool:
        deadline = self._clock() + seconds
        while True:
            if predicate():
                return True
            if self._clock() >= deadline:
                return False
            self._sleep(0.5)

    def _session_in(self, root: int, plumbing: frozenset[str], prefixes: tuple[str, ...] = ()) -> str | None:
        """The program of a process under `root` that is not the app's own
        plumbing — a running game, its reaper, its compat layer — or None. An
        unfamiliar helper counts as a session: the cost of that is Steam left
        open and reported, the cost of the opposite is a killed game."""
        for pid in self._tree(root):
            if pid == root:
                continue
            program = program_of(self._argv(pid))
            if program and program not in plumbing and not program.startswith(prefixes):
                return program
        return None

    def close(self, snapshot: list[dict]) -> None:
        still = []
        for entry in snapshot:
            name = entry.get('name')
            if name not in _SPECS:
                continue
            spec = _SPECS[name]
            try:
                if spec.plumbing is not None:
                    # Before even the polite shutdown, which also ends a game.
                    session = self._session_in(self._family_root(entry['pid'], spec.family),
                                               spec.plumbing, spec.plumbing_prefixes)
                    if session:
                        logger.info('away profile: leaving %s open, %s (program %r) is running under it',
                                    name, session, session)
                        still.append(f'{name} (left open: {session} is running under it)')
                        continue
                if spec.shutdown:
                    try:
                        self._run(list(spec.shutdown), capture_output=True, timeout=15, env=self._env_fn())
                    except Exception as e:                 # a missing binary is not fatal
                        logger.warning('away profile: %s: %s', ' '.join(spec.shutdown), e)
                    if self._wait(lambda: not self._open(name), self.grace_s):
                        continue
                root = self._family_root(entry['pid'], spec.family)
                self._signal(self._tree(root), 15)
                if self._wait(lambda: not self._open(name), self.grace_s):
                    continue
                if spec.graceful_only:
                    still.append(f'{name} (did not exit after SIGTERM, not killed)')
                    continue
                self._signal(self._tree(root), 9)
                if not self._wait(lambda: not self._open(name), 3):
                    still.append(name)
            except DesktopError:
                raise
            except Exception as e:
                logger.exception('away profile: closing %s failed', name)
                still.append(f'{name} ({e})')
        if still:
            raise DesktopError('still open after closing: ' + ', '.join(still))

    def _signal(self, pids: list[int], sig: int) -> None:
        for pid in pids:
            try:
                self._kill(pid, sig)
            except (ProcessLookupError, PermissionError):
                pass

    def reopen(self, snapshot: list[dict]) -> list[dict]:
        failed = []
        for entry in snapshot:
            try:
                if not self._reopen_one(entry):
                    failed.append(entry)
            except Exception:
                logger.exception('away profile: reopening %s failed', entry.get('name'))
                failed.append(entry)
        return failed

    def _reopen_one(self, entry: dict) -> bool:
        name, launch = entry.get('name'), entry.get('launch')
        if name not in _SPECS or not isinstance(launch, list) or not launch \
                or not all(isinstance(a, str) for a in launch):
            return False
        if self._open(name):
            return True                                    # already there: never a second copy
        command = shlex.join(launch)
        if entry.get('cwd'):
            command = f'cd {shlex.quote(entry["cwd"])} && exec {command}'
        command = f'sh -c {shlex.quote(command)}' if entry.get('cwd') else command
        workspace = entry.get('workspace')
        target = f'{workspace} silent' if isinstance(workspace, int) and workspace > 0 else None
        options = f', {{workspace={lua_str(target)}}}' if target else ''
        try:
            self._hyprctl('dispatch', f'hl.dsp.exec_cmd({lua_str(command)}{options})')
        except DesktopError:
            legacy = f'[workspace {target}] {command}' if target else command
            self._hyprctl('dispatch', 'exec', legacy)
        if not self._wait(lambda: bool(self._open(name)), self.reopen_wait_s):
            return False
        if isinstance(workspace, int) and workspace > 0:
            self._settle(name, workspace)
        return True

    def _settle(self, name: str, workspace: int) -> None:
        """Keep putting the app's windows on `workspace` until they stay there.

        The launch rule only reaches the first window the process opens, and
        Discord and Steam hand off to another process that maps its window
        later, somewhere else — measured: both came back on workspace 2. So a
        single move after the first window appears is not enough; watch until
        the placement has held for a few polls. A window that will not move is
        logged, not a failure: the app is back, just not where it was."""
        deadline, steady = self._clock() + self.settle_s, 0
        while True:
            misplaced = [c for c in self._open(name)
                         if (c.get('workspace') or {}).get('id') != workspace and c.get('address')]
            if misplaced:
                steady = 0
                for client in misplaced:
                    try:
                        self._hyprctl('dispatch', 'hl.dsp.window.move({workspace=%s, follow=false, window=%s})'
                                      % (lua_str(str(workspace)), lua_str(f'address:{client["address"]}')))
                    except DesktopError:
                        logger.warning('away profile: could not move %s to workspace %s', name, workspace)
            else:
                steady += 1
            if steady >= 3 or self._clock() >= deadline:
                if misplaced:
                    logger.warning('away profile: %s is still not on workspace %s', name, workspace)
                return
            self._sleep(1.0)


class NoDesktop:
    """For a machine with no Hyprland to ask (a server, or a session that is not
    this one): nothing to close, nothing to reopen. Not `available`, so the model
    stays too: nothing here can say the card was cleared for a bigger one."""

    available = False

    def snapshot(self) -> list[dict]:
        return []

    def close(self, snapshot: list[dict]) -> None:
        return None

    def reopen(self, snapshot: list[dict]) -> list[dict]:
        return []

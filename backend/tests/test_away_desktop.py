"""The Hyprland adapter against a fake /proc and a fake hyprctl. Nothing real
is closed, signalled or launched."""
import json
import os
import signal
import subprocess
from pathlib import Path

import pytest

from backend.away import desktop
from backend.away.desktop import DesktopError, Hyprland, lua_str, program_of

ME = 200            # "this server"; its parent chain is protected


class World:
    """A pretend machine: /proc entries, Hyprland clients, and what happened."""

    def __init__(self, tmp_path):
        self.proc = tmp_path / 'proc'
        self.proc.mkdir()
        self.clients: list[dict] = []
        self.signals: list[tuple[int, int]] = []
        self.dispatches: list[tuple] = []
        self.runs: list[list[str]] = []
        self.now = 0.0
        self.term_works = True          # SIGTERM removes the window
        self.kill_works = True          # SIGKILL removes it
        self.steam_shutdown_works = True
        self.lua_ok = True
        self.lua_soft_fail = False      # `error:` text with a zero exit
        self.appear_after = 0           # exec'd window shows up after this many polls
        self.on_workspace = None        # where a launched window lands (None = as asked)
        self._polls = 0
        self._pending: list[dict] = []
        self.late: list[dict] = []      # extra windows the app maps later (splash, then main)
        self.move_works = True
        self.proc_add(1, 0, 'systemd')

    # -- fake /proc
    def proc_add(self, pid, ppid, comm, argv=None, cwd=None):
        d = self.proc / str(pid)
        d.mkdir(exist_ok=True)
        (d / 'stat').write_text(f'{pid} ({comm}) S {ppid} 0 0 0\n')
        (d / 'cmdline').write_bytes(b'\0'.join(a.encode() for a in (argv or [comm])) + b'\0')
        if cwd:
            (d / 'cwd').symlink_to(cwd)

    def window(self, pid, klass, workspace=8, address=None):
        self.clients.append({'pid': pid, 'class': klass, 'workspace': {'id': workspace},
                             'address': address or f'0x{pid:x}'})

    # -- fakes handed to Hyprland
    def run(self, argv, **kw):
        self.runs.append(argv)
        if argv[:3] == ['hyprctl', '-j', 'clients']:
            self._polls += 1
            due = [p for p in self._pending if self._polls >= p['at']]
            for p in due:
                self.clients.append(p['client'])
                self._pending.remove(p)
            return subprocess.CompletedProcess(argv, 0, json.dumps(self.clients), '')
        if argv[0] == 'hyprctl' and argv[1] == 'dispatch':
            self.dispatches.append(tuple(argv[2:]))
            if argv[2].startswith('hl.dsp.window.move') and self.move_works:
                import re
                ws = int(re.search(r'workspace="(\d+)"', argv[2]).group(1))
                addr = re.search(r'address:(\w+)', argv[2]).group(1)
                for c in self.clients:
                    if c['address'] == addr:
                        c['workspace'] = {'id': ws}
            if argv[2].startswith('hl.dsp.exec_cmd'):
                if self.lua_soft_fail:
                    return subprocess.CompletedProcess(argv, 0, 'error: lua', '')
                if not self.lua_ok:
                    return subprocess.CompletedProcess(argv, 7, 'error: lua', '')
                self._launch(argv[2])
            elif argv[2] == 'exec':
                self._launch(argv[3])
            return subprocess.CompletedProcess(argv, 0, 'ok', '')
        if argv[:2] == ['steam', '-shutdown']:
            if self.steam_shutdown_works:
                self.clients = [c for c in self.clients if c['class'].lower() != 'steam']
            return subprocess.CompletedProcess(argv, 0, '', '')
        raise AssertionError(f'unexpected command {argv}')

    def _launch(self, text):
        klass = 'python3' if 'main.py' in text else 'discord' if 'iscord' in text else 'steam'
        ws = self.on_workspace or 1
        client = {'pid': 900 + len(self.dispatches), 'class': klass, 'workspace': {'id': ws},
                  'address': f'0xnew{len(self.dispatches)}'}
        self._pending = [{'at': self._polls + max(self.appear_after, 1), 'client': client}]
        for i, extra in enumerate(self.late):
            self._pending.append({'at': self._polls + max(self.appear_after, 1) + extra['after'],
                                  'client': {**client, 'pid': client['pid'] + 50 + i, 'address': f'0xlate{i}',
                                             'workspace': {'id': extra.get('ws', ws)}}})
        if klass == 'python3':
            self.proc_add(client['pid'], 1, 'python3', ['.venv/bin/python', 'main.py', '--server-url', 'https://x'])

    def kill(self, pid, sig):
        self.signals.append((pid, sig))
        works = self.term_works if sig == signal.SIGTERM else self.kill_works
        if works:
            self.clients = [c for c in self.clients if c['pid'] != pid]

    def sleep(self, seconds):
        self.now += seconds

    def hypr(self, **kw):
        return Hyprland(run=self.run, env_fn=lambda: {}, proc=self.proc, kill=self.kill,
                        sleep=self.sleep, clock=lambda: self.now, uid=os.getuid(), self_pid=ME,
                        grace_s=2, reopen_wait_s=5, settle_s=8, **kw)


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    # the user's session: init -> kitty -> this server (pid 200)
    w.proc_add(100, 1, 'kitty')
    w.proc_add(ME, 100, 'python')
    w.window(100, 'kitty', workspace=10)
    w.proc_add(50, 1, 'herdr-app')
    w.window(50, 'herdr-app', workspace=2)
    # discord with two renderers; steam's window is a helper under the steam client
    w.proc_add(300, 1, 'Discord', ['/opt/Discord/Discord', '--url', '--'])
    w.proc_add(301, 300, 'Discord', ['/opt/Discord/Discord', '--type=renderer'])
    w.proc_add(302, 301, 'Discord', ['/opt/Discord/Discord', '--type=gpu'])
    w.window(300, 'discord', workspace=8)
    w.proc_add(400, 1, 'steam', ['/usr/lib/steam/steam'])
    w.proc_add(401, 400, 'steamwebhelper', ['./steamwebhelper', '-nocrashdialog'])
    w.window(401, 'steam', workspace=9)
    w.proc_add(500, 1, 'python3', ['.venv/bin/python', 'main.py', '--server-url', 'https://kozak.ts.net:5000'],
               cwd='/home/u/Lunaschal')
    w.window(500, 'python3', workspace=10)
    return w


# ------------------------------------------------------------ small pieces

@pytest.mark.parametrize('raw,literal', [
    ('plain', '"plain"'), ('say "hi"', '"say \\"hi\\""'), ('a\\b', '"a\\\\b"'), ('l1\nl2', '"l1\\nl2"'),
    ("it's", '"it\'s"'), ('ünï', '"ünï"'),
])
def test_lua_strings_are_escaped(raw, literal):
    assert lua_str(raw) == literal


def test_a_control_character_in_a_command_is_refused():
    with pytest.raises(DesktopError):
        lua_str('rm\x07')


def test_env_is_recovered_from_the_live_hyprland_instance(tmp_path):
    inst = tmp_path / 'hypr' / 'sig123'
    inst.mkdir(parents=True)
    (inst / '.socket.sock').write_text('')
    (inst / 'hyprland.lock').write_text(f'{os.getpid()}\nwayland-1\n')
    env = desktop.hyprland_env({'XDG_RUNTIME_DIR': str(tmp_path)})
    assert env['HYPRLAND_INSTANCE_SIGNATURE'] == 'sig123' and env['WAYLAND_DISPLAY'] == 'wayland-1'


def test_env_skips_an_instance_whose_compositor_is_dead(tmp_path):
    inst = tmp_path / 'hypr' / 'stale'
    inst.mkdir(parents=True)
    (inst / '.socket.sock').write_text('')
    (inst / 'hyprland.lock').write_text('999999999\nwayland-9\n')
    env = desktop.hyprland_env({'XDG_RUNTIME_DIR': str(tmp_path)})
    assert 'HYPRLAND_INSTANCE_SIGNATURE' not in env


def test_env_already_valid_is_left_alone(tmp_path):
    inst = tmp_path / 'hypr' / 'cur'
    inst.mkdir(parents=True)
    (inst / '.socket.sock').write_text('')
    given = {'XDG_RUNTIME_DIR': str(tmp_path), 'HYPRLAND_INSTANCE_SIGNATURE': 'cur', 'WAYLAND_DISPLAY': 'wayland-0'}
    assert desktop.hyprland_env(given) == given


def test_hyprctl_error_text_with_a_zero_exit_is_still_an_error(world):
    world.run = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, 'error: boom', '')
    with pytest.raises(DesktopError):
        world.hypr().clients()


def test_non_json_from_hyprctl_is_an_error(world):
    world.run = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, 'Not a json', '')
    with pytest.raises(DesktopError):
        world.hypr().clients()


# ------------------------------------------------------------ snapshot

def test_snapshot_names_exactly_the_three_apps_and_never_the_terminal_or_herdr(world):
    snap = {e['name']: e for e in world.hypr().snapshot()}
    assert set(snap) == {'discord', 'steam', 'lunaschal'}
    assert snap['discord']['workspace'] == 8 and snap['steam']['workspace'] == 9
    assert snap['lunaschal']['workspace'] == 10


def test_how_each_app_is_relaunched(world):
    snap = {e['name']: e for e in world.hypr().snapshot()}
    assert snap['discord']['launch'] == ['/opt/Discord/Discord']            # not the one-shot --url --
    assert snap['steam']['launch'] == ['steam']                             # the client, not the helper
    assert snap['lunaschal']['launch'] == ['.venv/bin/python', 'main.py', '--server-url',
                                           'https://kozak.ts.net:5000']
    assert snap['lunaschal']['cwd'] == '/home/u/Lunaschal'
    assert snap['discord']['cwd'] is None


def test_the_server_itself_is_not_mistaken_for_the_window(world):
    """`python main.py` with no --server-url is the server, not its window."""
    world.proc_add(600, 1, 'python3', ['.venv/bin/python', 'main.py', '--headless'])
    world.window(600, 'python3')
    world.clients = [c for c in world.clients if c['pid'] != 500]
    assert 'lunaschal' not in {e['name'] for e in world.hypr().snapshot()}


def test_two_windows_of_one_app_make_one_entry(world):
    world.window(300, 'discord', workspace=3)
    assert [e['name'] for e in world.hypr().snapshot()].count('discord') == 1


def test_a_special_workspace_is_not_remembered(world):
    world.clients[2]['workspace'] = {'id': -98}
    assert {e['name']: e for e in world.hypr().snapshot()}['discord']['workspace'] is None


def test_snapshot_changes_nothing(world):
    world.hypr().snapshot()
    assert world.signals == [] and world.dispatches == []


# ------------------------------------------------------------ close

def test_close_terminates_the_whole_discord_tree_leaves_first_and_only_that(world):
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'discord']
    world.term_works = False
    world.kill_works = False
    with pytest.raises(DesktopError):
        world.hypr().close(snap)
    first_round = [pid for pid, sig in world.signals if sig == signal.SIGTERM]
    assert first_round == [302, 301, 300]
    assert not {100, 200, 50, 1, 400, 401, 500} & {pid for pid, _ in world.signals}


def test_close_sigterm_is_enough_when_the_app_obeys(world):
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'discord']
    world.hypr().close(snap)
    assert all(sig == signal.SIGTERM for _, sig in world.signals)
    assert {c['class'] for c in world.clients} == {'kitty', 'herdr-app', 'steam', 'python3'}


def test_close_escalates_to_sigkill_when_sigterm_is_ignored(world):
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'discord']
    world.term_works = False
    world.hypr().close(snap)
    assert (300, signal.SIGKILL) in world.signals
    assert not [c for c in world.clients if c['class'] == 'discord']


def test_close_reports_an_app_that_survives_everything(world):
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'discord']
    world.term_works = world.kill_works = False
    with pytest.raises(DesktopError, match='discord'):
        world.hypr().close(snap)


def test_steam_is_asked_to_shut_down_before_anything_is_signalled(world):
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'steam']
    world.hypr().close(snap)
    assert ['steam', '-shutdown'] in world.runs
    assert world.signals == []


def test_steam_that_ignores_shutdown_is_signalled_as_a_tree(world):
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'steam']
    world.steam_shutdown_works = False
    world.hypr().close(snap)
    assert (401, signal.SIGTERM) in world.signals


def test_close_never_signals_this_process_or_its_parents(world):
    """If the window's process is an ANCESTOR of the server, the server's chain
    is spared whatever the snapshot says."""
    world.proc_add(ME, 300, 'python')                   # the server now runs under discord's tree
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'discord']
    with pytest.raises(DesktopError):
        world.term_works = world.kill_works = False
        world.hypr().close(snap)
    assert ME not in {pid for pid, _ in world.signals}
    assert 300 not in {pid for pid, _ in world.signals}     # an ancestor of ours


def test_close_will_not_signal_another_users_process(world):
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'discord']
    h = world.hypr()
    h._uid = os.getuid() + 1                              # nothing in /proc is "ours" now
    world.term_works = world.kill_works = False
    with pytest.raises(DesktopError):
        h.close(snap)
    assert world.signals == []


def test_close_ignores_an_entry_for_an_app_not_on_the_list(world):
    world.hypr().close([{'name': 'kitty', 'pid': 100}, {'name': '../../etc', 'pid': 1}])
    assert world.signals == [] and world.runs == []


# ------------------------------------------------------------ reopen

def entry(name='discord', workspace=8, launch=None, cwd=None):
    return {'name': name, 'workspace': workspace, 'launch': launch or ['/opt/Discord/Discord'], 'cwd': cwd}


def test_reopen_launches_onto_the_remembered_workspace(world):
    world.clients = [c for c in world.clients if c['class'] != 'discord']
    world.on_workspace = 8
    assert world.hypr().reopen([entry()]) == []
    cmd = world.dispatches[0][0]
    assert cmd == 'hl.dsp.exec_cmd("/opt/Discord/Discord", {workspace="8 silent"})'
    assert any(c['class'] == 'discord' for c in world.clients)


def test_reopen_moves_a_window_that_landed_elsewhere(world):
    world.clients = [c for c in world.clients if c['class'] != 'discord']
    world.on_workspace = 1
    assert world.hypr().reopen([entry(workspace=8)]) == []
    move = [d for d in world.dispatches if d[0].startswith('hl.dsp.window.move')]
    assert move and 'workspace="8"' in move[0][0] and 'address:0xnew' in move[0][0]


def test_reopen_does_not_launch_a_second_copy(world):
    assert world.hypr().reopen([entry()]) == []
    assert world.dispatches == []


def test_reopen_reports_an_app_whose_window_never_appears(world):
    world.clients = [c for c in world.clients if c['class'] != 'discord']
    world.appear_after = 10_000
    failed = world.hypr().reopen([entry()])
    assert [e['name'] for e in failed] == ['discord']


def test_reopen_falls_back_to_the_legacy_syntax_on_an_older_hyprland(world):
    world.clients = [c for c in world.clients if c['class'] != 'discord']
    world.lua_ok = False
    world.on_workspace = 8
    assert world.hypr().reopen([entry()]) == []
    assert world.dispatches[-1] == ('exec', '[workspace 8 silent] /opt/Discord/Discord')


def test_reopen_keeps_going_after_one_app_fails(world):
    world.clients = [c for c in world.clients if c['class'] not in ('discord', 'steam')]
    world.on_workspace = 9
    h = world.hypr()
    original = h._reopen_one
    h._reopen_one = lambda e: (_ for _ in ()).throw(OSError('boom')) if e['name'] == 'discord' else original(e)
    failed = h.reopen([entry('discord'), entry('steam', 9, ['steam'])])
    assert [e['name'] for e in failed] == ['discord']
    assert any(c['class'] == 'steam' for c in world.clients)


def test_reopen_runs_the_lunaschal_window_from_its_own_directory(world):
    world.clients = [c for c in world.clients if c['class'] != 'python3']
    world.on_workspace = 10
    e = entry('lunaschal', 10, ['.venv/bin/python', 'main.py', '--server-url', 'https://kozak.ts.net:5000'],
              cwd="/home/u/it's Luna")
    assert world.hypr().reopen([e]) == []
    cmd = world.dispatches[0][0]
    assert cmd.startswith('hl.dsp.exec_cmd("sh -c ')
    import shlex
    inner = cmd.split('exec_cmd(', 1)[1].rsplit(', {', 1)[0]
    outer = json.loads(inner)                           # a Lua string here is valid JSON
    argv = shlex.split(outer)
    assert argv[:2] == ['sh', '-c']
    assert shlex.split(argv[2].split('&& exec ', 1)[0].replace('cd ', '', 1)) == ["/home/u/it's Luna"]


@pytest.mark.parametrize('bad', [
    {'name': 'discord'}, {'name': 'discord', 'launch': 'rm -rf /'}, {'name': 'discord', 'launch': []},
    {'name': 'discord', 'launch': [1, 2]}, {'name': 'kitty', 'launch': ['kitty']},
])
def test_reopen_refuses_a_malformed_or_unknown_entry_without_running_anything(world, bad):
    world.clients = [c for c in world.clients if c['class'] != 'discord']
    assert world.hypr().reopen([bad]) == [bad]
    assert world.dispatches == []


def test_a_dispatch_that_says_error_with_a_zero_exit_still_triggers_the_fallback(world):
    world.clients = [c for c in world.clients if c['class'] != 'discord']
    world.lua_soft_fail = True
    world.on_workspace = 8
    assert world.hypr().reopen([entry()]) == []
    assert world.dispatches[-1][0] == 'exec'


def test_a_stubborn_steam_is_stopped_at_its_client_not_just_its_helper(world):
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'steam']
    world.steam_shutdown_works = False
    world.term_works = world.kill_works = False
    with pytest.raises(DesktopError):
        world.hypr().close(snap)
    first_round = [pid for pid, sig in world.signals if sig == signal.SIGTERM]
    assert first_round == [401, 400]          # helper first, then the client above it


def test_the_family_climb_stops_at_the_user_session(world):
    """Steam launched from the user's own terminal must not take the terminal with it."""
    world.proc_add(ME, 100, 'python', ['steam-run', 'python', 'main.py'])  # our own command even says steam
    world.proc_add(401, ME, 'steamwebhelper', ['./steamwebhelper'])        # helper hangs off our chain
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'steam']
    world.steam_shutdown_works = False
    world.term_works = world.kill_works = False
    with pytest.raises(DesktopError):
        world.hypr().close(snap)
    assert {100, ME, 1}.isdisjoint({pid for pid, _ in world.signals})


@pytest.mark.parametrize('parent', [
    ['kitty', '-e', 'steam'],                    # launched from a terminal
    ['tmux', 'new-session', '-s', 'steam'],      # a tmux session named after it
    ['/usr/bin/foot', '--working-directory', '/home/u/.local/share/Steam'],
])
def test_the_family_climb_never_takes_a_terminal_whose_command_mentions_steam(world, parent):
    """Found in review: the climb once matched "steam" anywhere in the parent's
    command line, so `kitty -e steam` was SIGKILLed with every shell in it."""
    world.proc_add(600, 1, parent[0].rsplit('/', 1)[-1], parent)
    world.proc_add(603, 600, 'zsh', ['-zsh'])                  # another tab, unrelated
    world.proc_add(400, 600, 'steam', ['/usr/lib/steam/steam'])
    world.proc_add(401, 400, 'steamwebhelper', ['./steamwebhelper', '-nocrashdialog'])
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'steam']
    world.steam_shutdown_works = False
    world.term_works = world.kill_works = False
    with pytest.raises(DesktopError):
        world.hypr().close(snap)
    signalled = {pid for pid, _ in world.signals}
    assert {400, 401} <= signalled
    assert {600, 603}.isdisjoint(signalled)


def test_the_family_climb_goes_through_steams_own_launcher_scripts(world):
    world.proc_add(398, 1, 'bash', ['/bin/bash', '/usr/bin/steam'])
    world.proc_add(399, 398, 'steam.sh', ['/bin/bash', '/home/u/.local/share/Steam/steam.sh'])
    world.proc_add(400, 399, 'steam', ['/home/u/.local/share/Steam/ubuntu12_32/steam'])
    world.proc_add(401, 400, 'steamwebhelper', ['./steamwebhelper', '-nocrashdialog'])
    snap = [e for e in world.hypr().snapshot() if e['name'] == 'steam']
    world.steam_shutdown_works = False
    world.term_works = world.kill_works = False
    with pytest.raises(DesktopError):
        world.hypr().close(snap)
    assert 398 in {pid for pid, _ in world.signals}


@pytest.mark.parametrize('argv, program', [
    (['/usr/lib/steam/steam'], 'steam'),
    (['/bin/bash', '/usr/bin/steam'], 'steam'),
    (['bash', '-e', '/x/steam.sh', '-silent'], 'steam.sh'),
    (['kitty', '-e', 'steam'], 'kitty'),
    (['tmux', 'new', '-s', 'steam'], 'tmux'),
    ([], ''),
])
def test_program_of(argv, program):
    assert program_of(argv) == program


def test_a_window_that_maps_late_on_the_wrong_workspace_is_still_moved(world):
    """Measured on the real desktop: Discord and Steam came back on workspace 2."""
    world.clients = [c for c in world.clients if c['class'] != 'discord']
    world.on_workspace = 2
    world.late = [{'after': 3, 'ws': 2}]            # the real window, three polls after the splash
    assert world.hypr().reopen([entry(workspace=8)]) == []
    discord = [c for c in world.clients if c['class'] == 'discord']
    assert len(discord) == 2 and all(c['workspace']['id'] == 8 for c in discord)


def test_a_window_that_will_not_move_leaves_the_app_back_but_not_failed(world):
    world.clients = [c for c in world.clients if c['class'] != 'discord']
    world.on_workspace = 2
    world.move_works = False
    assert world.hypr().reopen([entry(workspace=8)]) == []
    assert any(c['class'] == 'discord' and c['workspace']['id'] == 2 for c in world.clients)


def test_settling_stops_as_soon_as_the_placement_holds(world):
    world.clients = [c for c in world.clients if c['class'] != 'discord']
    world.on_workspace = 8
    world.hypr().reopen([entry(workspace=8)])
    assert [d for d in world.dispatches if d[0].startswith('hl.dsp.window.move')] == []


# ------------------------------------------------- a game is not ours to close

def _steam_snapshot(world):
    return [e for e in world.hypr().snapshot() if e['name'] == 'steam']


def test_steam_with_a_game_running_is_left_alone_and_reported(world):
    """Closing Steam ends the game under it, and nobody is checking the player is away."""
    world.proc_add(410, 400, 'reaper', ['reaper', 'SteamLaunch', 'AppId=1245620', '--', 'proton'])
    world.proc_add(411, 410, 'eldenring.exe', ['Z:\\games\\eldenring.exe'])
    with pytest.raises(DesktopError, match='steam.*left open'):
        world.hypr().close(_steam_snapshot(world))
    assert world.signals == [] and ['steam', '-shutdown'] not in world.runs
    assert [c for c in world.clients if c['class'] == 'steam']


def test_steam_with_only_its_own_helpers_still_closes(world):
    world.proc_add(402, 400, 'steamwebhelper', ['./steamwebhelper', '-type=zygote'])
    world.proc_add(403, 400, 'srt-logger', ['srt-logger'])
    world.hypr().close(_steam_snapshot(world))
    assert not [c for c in world.clients if c['class'] == 'steam']


def test_a_steam_that_ignores_sigterm_is_reported_never_killed(world):
    world.steam_shutdown_works = False
    world.term_works = False
    with pytest.raises(DesktopError, match='steam.*not killed'):
        world.hypr().close(_steam_snapshot(world))
    assert signal.SIGKILL not in {sig for _, sig in world.signals}
    assert signal.SIGTERM in {sig for _, sig in world.signals}


@pytest.mark.parametrize('helper', [
    ['bwrap', '--unshare-pid'], ['pv-bwrap', '--x'], ['/usr/lib/pressure-vessel/x/bin/pressure-vessel-adverb'],
    ['steam-runtime-supervisor', '--'], ['srt-logger'], ['reaper', 'SteamLaunch', 'AppId=0'],
    ['gameoverlayui', '-pid', '1'], ['steamerrorreporter'],
])
def test_idle_steam_container_helpers_do_not_block_closing_it(world, helper):
    world.proc_add(420, 400, helper[0].rsplit('/', 1)[-1], helper)
    world.hypr().close(_steam_snapshot(world))
    assert not [c for c in world.clients if c['class'] == 'steam']


def test_a_game_under_the_container_helpers_still_blocks_and_is_named(world, caplog):
    import logging
    world.proc_add(420, 400, 'pv-bwrap', ['pv-bwrap', '--'])
    world.proc_add(421, 420, 'reaper', ['reaper', 'SteamLaunch', 'AppId=1245620', '--'])
    world.proc_add(422, 421, 'eldenring.exe', ['Z:\\games\\eldenring.exe'])
    with caplog.at_level(logging.INFO, logger='backend.away.desktop'):
        with pytest.raises(DesktopError, match='steam.*left open'):
            world.hypr().close(_steam_snapshot(world))
    assert 'eldenring.exe' in caplog.text and world.signals == []

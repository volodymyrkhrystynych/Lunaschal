"""The deploy unit keeps the smoke boot's database copy off /tmp.

`backend/ops/smoke.py` copies the whole live database into a temporary
directory. /tmp is a RAM disk on many systems (half of RAM on Arch), so on the
3.7 GB Surface a 9 GB copy filled 1.9 GB of memory and then failed, every deploy.
"""
from pathlib import Path

UNIT = Path(__file__).resolve().parents[2] / 'ops' / 'lunaschal-deploy.service'


def _service_lines():
    lines, section = [], None
    for raw in UNIT.read_text().splitlines():
        line = raw.strip()
        if line.startswith('['):
            section = line
        elif section == '[Service]' and line and not line.startswith('#'):
            lines.append(line)
    return lines


def test_tmpdir_is_on_disk_and_created_before_the_check():
    lines = _service_lines()
    env = [l for l in lines if l.startswith('Environment=TMPDIR=')]
    assert len(env) == 1, lines
    tmpdir = env[0].split('=', 2)[2]
    assert tmpdir.startswith('%h/'), tmpdir
    assert not tmpdir.startswith('/tmp')
    clear, make = f'ExecStartPre=rm -rf {tmpdir}', f'ExecStartPre=mkdir -p {tmpdir}'
    assert clear in lines and make in lines
    # Emptied first: a run stopped mid-copy leaves a whole database behind, and
    # on disk nothing else would ever remove it.
    assert lines.index(clear) < lines.index(make)

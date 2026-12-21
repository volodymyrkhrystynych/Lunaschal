"""What the coding agent can see of the *running* Lunaschal, read-only.

The Code tab's agent works in a sealed clone, so on its own it can read the
source of a bug and never the evidence of one. When the task's repository is
this app, `lookups.py` also offers the tools here: the server journals, the
model service's own activity log, a redacted snapshot of runtime state, and a
read-only window onto the database. They run **on the host, inside the Flask
process**, behind the same `/lunaschal/tools` boundary as the library and the
wiki — the container still has no network, no socket and no database file.

Nothing in this module writes. The rules that keep it that way, each tested:

- **Journals** come from the same fixed unit allowlist and argv builder as
  Settings → Logs (`backend/ops/journal_logs.py`); the agent names a key, never
  a unit or a time expression. Lines are scrubbed of anything shaped like a
  credential before they leave.
- **The database is opened a second time**, as its own `mode=ro` connection
  with `query_only` on, behind an authorizer that allows `SELECT` and nothing
  else — so even a statement the prefix check missed cannot write, attach a
  file or run a pragma. Credential columns read as NULL rather than erroring
  (so `SELECT *` still works), whole tables of secrets and personal profile
  text are refused, every cell is clipped, rows are capped, and a runaway
  query is interrupted. The point is state — ids, statuses, timestamps,
  errors — not a way to read the user's journal into a pull request.
- **Settings are an allowlist**, not a redacted dump: a new secret column is
  invisible until somebody decides it is not one.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import subprocess
import time
from pathlib import Path

logger = logging.getLogger(__name__)

MAX_LOG_LINES = 300
MAX_LOG_LINE_CHARS = 400
MAX_ROWS = 50
MAX_CELL_CHARS = 160
QUERY_SECONDS = 3.0
JOURNAL_SECONDS = 10

# What is worth knowing from `settings` for a bug: where the model is, what is
# switched on, which backends. No keys, no codes, no paths to the user's drives.
SETTINGS_ALLOWLIST = (
    'ai_provider', 'ai_model', 'llama_url', 'llama_model', 'stt_backend',
    'tts_backend', 'whisper_model', 'stt_device', 'voice_pipeline_enabled',
    'inference_paused', 'newspapers_auto_download', 'code_agent_web',
)

# Whole tables the agent is not shown: credentials, and the user's own
# profile text, which has nothing to do with a bug in the code.
DENIED_TABLES = frozenset({
    'site_cookies', 'push_devices', 'email_accounts', 'mcp_servers',
    'job_profile', 'profile_answers', 'application_answers',
    'user_memory', 'user_memory_revisions',
})

# A column that reads like a credential comes back NULL. Deliberately broad:
# `token_expires_at` going dark costs nothing, a missed secret costs a lot.
_SECRET_COLUMN = re.compile(
    r'(token|secret|passw|cookie|credential|api_?key|network_code|screenshot_key)', re.I)

_SECRET_TEXT = [
    (re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}'), 'Bearer [redacted]'),
    (re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}'), '[jwt redacted]'),
    (re.compile(r'\b(?:sk|tvly|ghp|github_pat|xox[bp])[-_][A-Za-z0-9_-]{12,}'), '[key redacted]'),
    (re.compile(r'(?i)\b(api[_-]?key|token|secret|password|passwd|cookie|authorization)'
                r'(["\']?\s*[=:]\s*["\']?)[^\s"\',;&]+'), r'\1\2[redacted]'),
]


def redact(text: str) -> str:
    """Scrub anything shaped like a credential from text read off the host."""
    for pattern, repl in _SECRET_TEXT:
        text = pattern.sub(repl, text)
    return text


def is_lunaschal_checkout(root: Path | None) -> bool:
    """Whether a repository checkout is this app. Decided by what is in it, not
    by a name or a URL the user typed: a fork, a rename or a second clone are
    all still Lunaschal, and a repo that merely mentions it is not."""
    if root is None:
        return False
    try:
        return ((Path(root) / 'backend' / 'db' / 'schema.sql').is_file()
                and (Path(root) / 'backend' / 'codeagent' / 'lookups.py').is_file())
    except OSError:
        return False


# ----------------------------------------------------------------- tool specs

TOOLS: dict[str, dict] = {
    'server_logs': {
        'description': (
            "Read the running Lunaschal's logs (the systemd --user journals), newest last. "
            "units: lunaschal (the Flask app), lunaschal-llama (llama.cpp), lunaschal-deploy, "
            'lunaschal-backup. Start narrow: priority 3 is errors, 4 adds warnings; '
            'grep is a case-insensitive substring. Web request lines are hidden unless '
            'requests is true. Reading is all this does.'
        ),
        'parameters': {
            'type': 'object',
            'properties': {
                'unit': {'type': 'string', 'enum': ['lunaschal', 'lunaschal-llama',
                                                    'lunaschal-deploy', 'lunaschal-backup']},
                'since': {'type': 'string', 'enum': ['15m', '1h', '6h', '24h', '3d']},
                'priority': {'type': 'integer', 'minimum': 0, 'maximum': 7,
                             'description': '0-7, lower is worse; shows this and worse.'},
                'grep': {'type': 'string'},
                'lines': {'type': 'integer', 'minimum': 1, 'maximum': MAX_LOG_LINES},
                'requests': {'type': 'boolean'},
            },
            'required': ['unit'],
        },
    },
    'inference_activity': {
        'description': (
            "The model service's own record: why a model call did not happen. Recent "
            'events (paused, preempted, refused, unreachable, errors, each with how long '
            'it waited and ran), the since-startup counters, background jobs that failed '
            'or are still pending, and the nightly scan of server problems.'
        ),
        'parameters': {'type': 'object', 'properties': {
            'events': {'type': 'integer', 'minimum': 1, 'maximum': 100}}},
    },
    'app_state': {
        'description': (
            'A snapshot of the running app: whether inference is paused, whether '
            'llama-server answers, how many background jobs wait, and the handful of '
            'settings that explain behaviour (never keys or codes).'
        ),
        'parameters': {'type': 'object', 'properties': {}},
    },
    'db_schema': {
        'description': (
            "The live database's tables, or one table's CREATE statement. Read it before "
            'writing a query: schema.sql in the repo can be behind the migrations.'
        ),
        'parameters': {'type': 'object', 'properties': {'table': {'type': 'string'}}},
    },
    'db_query': {
        'description': (
            "Run one read-only SELECT against the live database (the user's real data). "
            f'At most {MAX_ROWS} rows and {MAX_CELL_CHARS} characters a cell; add LIMIT, '
            'WHERE and the columns you need. Credential columns read as NULL and a few '
            'tables are refused. Timestamps are unix seconds; days roll over at 4am. '
            "Use it to see state (statuses, ids, error text, counts). Do not copy the "
            "user's personal text into commits, tests or issues."
        ),
        'parameters': {'type': 'object', 'properties': {'sql': {'type': 'string'}},
                       'required': ['sql']},
    },
}


def arg_summary(name: str, args: dict) -> str:
    """The short label the task's terminal shows for a call."""
    if name == 'server_logs':
        bits = [str(args.get('unit') or ''), str(args.get('since') or ''),
                f"p{args['priority']}" if args.get('priority') is not None else '',
                str(args.get('grep') or '')]
        return ' '.join(b for b in bits if b)[:200]
    if name == 'db_query':
        return ' '.join(str(args.get('sql') or '').split())[:200]
    if name == 'db_schema':
        return str(args.get('table') or 'tables')[:200]
    return name


def run(name: str, args: dict) -> tuple[str, dict]:
    """(text for the agent, event). Never raises on bad arguments."""
    args = args if isinstance(args, dict) else {}
    if name == 'server_logs':
        return server_logs(args)
    if name == 'inference_activity':
        return inference_activity(args)
    if name == 'app_state':
        return app_state()
    if name == 'db_schema':
        return db_schema(args.get('table'))
    if name == 'db_query':
        return db_query(args.get('sql'))
    return f'No lookup tool named {name!r}.', {'ok': False}


# ----------------------------------------------------------------------- logs

def _journalctl(argv: list[str]) -> str | None:
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=JOURNAL_SECONDS)
    except (FileNotFoundError, subprocess.SubprocessError):
        return None
    if out.returncode != 0 and not out.stdout.strip():
        return None
    return out.stdout


def format_log_lines(entries: list[dict], *, grep: str = '', requests: bool = False,
                     limit: int = 200) -> list[str]:
    """Filter and render parsed journal entries, oldest first."""
    from backend.ops.journal_logs import looks_like_access_log
    needle = grep.strip().lower()
    lines = []
    for e in entries:
        message = e.get('message') or ''
        if not requests and looks_like_access_log(message):
            continue
        if needle and needle not in message.lower():
            continue
        ts = (e.get('ts') or '')[:19].replace('T', ' ')
        text = redact(message)[:MAX_LOG_LINE_CHARS]
        lines.append(f"{ts} p{e.get('priority', 6)} {text}")
    return lines[-limit:]


def server_logs(args: dict, journal=_journalctl) -> tuple[str, dict]:
    from backend.ops.journal_logs import UNITS, build_argv, parse_journal_json
    unit = args.get('unit')
    if unit not in UNITS:
        return f'unit must be one of: {", ".join(UNITS)}.', {'ok': False}
    try:
        limit = max(1, min(MAX_LOG_LINES, int(args.get('lines') or 100)))
    except (TypeError, ValueError):
        limit = 100
    grep = str(args.get('grep') or '')[:200]
    # Over-read: the access-log and grep filters run after journalctl's own -n,
    # and a filter that leaves nothing of the last 100 lines is a useless answer.
    argv = build_argv(UNITS[unit]['service'], lines=2000,
                      priority=args.get('priority'), since=args.get('since'))
    raw = journal(argv)
    if raw is None:
        return ("The journal is not readable here (no systemd --user bus). That is expected "
                "on a dev run; the production server reads fine."), {'ok': False}
    lines = format_log_lines(parse_journal_json(raw), grep=grep,
                             requests=bool(args.get('requests')), limit=limit)
    if not lines:
        return f'No matching lines in {unit}.', {'ok': True, 'count': 0}
    return '\n'.join(lines), {'ok': True, 'count': len(lines)}


# ------------------------------------------------------------ model service etc.

def _ago(ts: float | None, now: float) -> str:
    return f'{int(now - ts)}s ago' if ts else '?'


def inference_activity(args: dict) -> tuple[str, dict]:
    from backend.ai import service
    from backend.db.connection import get_db
    try:
        limit = max(1, min(100, int(args.get('events') or 40)))
    except (TypeError, ValueError):
        limit = 40
    now = time.time()
    out = ['Counters since the server started: ' + ', '.join(
        f'{k}={v}' for k, v in service.counters().items())]
    events = service.recent_events(limit)
    out.append(f'\nRecent events ({len(events)}, newest first):')
    for e in events:
        extra = ' '.join(f'{k}={v}' for k, v in e.items() if k not in ('at', 'kind') and v is not None)
        out.append(f"- {_ago(e.get('at'), now)} {e.get('kind')} {redact(extra)[:300]}")
    db = get_db()
    rows = db.execute(
        "SELECT kind, status, error, finished_at, created_at, cancels FROM llm_jobs "
        "WHERE status IN ('error','pending','running') "
        'ORDER BY COALESCE(finished_at, created_at) DESC LIMIT 25').fetchall()
    out.append('\nBackground jobs that failed or are waiting:')
    for r in rows or []:
        when = r['finished_at'] or r['created_at']
        out.append(f"- {r['kind']} {r['status']} cancels={r['cancels']} {_ago(when, now)}"
                   + (f": {redact(str(r['error']))[:200]}" if r['error'] else ''))
    if not rows:
        out.append('- none')
    try:
        from backend import oddities_job
        report = oddities_job.briefing_report()
        out.append('\nServer problems found by the nightly scan'
                   + ('' if report.get('ran') else ' (the scan has not run recently)') + ':')
        for it in report.get('items', []):
            out.append(f"- [{it['status']}] {it['unit']} x{it['count']}: "
                       f"{redact(str(it['template']))[:200]}")
        if report.get('ran') and not report.get('items'):
            out.append('- none')
    except Exception:
        logger.exception('code agent: oddities unavailable')
    return '\n'.join(out), {'ok': True, 'count': len(events)}


def app_state() -> tuple[str, dict]:
    from backend.ai import jobs, service
    from backend.ai.provider import get_settings
    s = get_settings() or {}
    out = [f'inference paused: {service.is_paused()}',
           f'background jobs pending: {jobs.pending_count()}']
    for key in SETTINGS_ALLOWLIST:
        if key in s and s[key] is not None:
            out.append(f'setting {key} = {redact(str(s[key]))}')
    return '\n'.join(out), {'ok': True}


# ------------------------------------------------------------------- database

def _authorizer(action, arg1, arg2, dbname, source):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        if arg1 in DENIED_TABLES:
            return sqlite3.SQLITE_DENY
        if arg2 and _SECRET_COLUMN.search(arg2):
            return sqlite3.SQLITE_IGNORE  # reads as NULL
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def _open_readonly() -> sqlite3.Connection:
    from backend.db import connection
    path = Path(connection._DB_PATH).resolve()
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=2,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only = ON')
    conn.set_authorizer(_authorizer)
    return conn


def _cell(value) -> str:
    if value is None:
        return 'NULL'
    if isinstance(value, bytes):
        return f'<{len(value)} bytes>'
    text = str(value).replace('\n', ' ')
    return text[:MAX_CELL_CHARS] + ('…' if len(text) > MAX_CELL_CHARS else '')


def db_query(sql, opener=_open_readonly) -> tuple[str, dict]:
    sql = str(sql or '').strip().rstrip(';').strip()
    if not sql:
        return 'db_query needs a SELECT statement.', {'ok': False}
    if not re.match(r'(?is)^(select|with)\b', sql):
        return 'Only a single SELECT (or WITH … SELECT) is allowed.', {'ok': False}
    try:
        conn = opener()
    except sqlite3.Error as e:
        return f'The database could not be opened read-only: {e}', {'ok': False}
    deadline = time.monotonic() + QUERY_SECONDS
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10_000)
    try:
        cur = conn.execute(sql)
        names = [d[0] for d in cur.description or []]
        rows = cur.fetchmany(MAX_ROWS + 1)
    except sqlite3.OperationalError as e:
        msg = 'the query ran past its time limit' if 'interrupted' in str(e) else str(e)
        return f'Query failed: {msg}', {'ok': False}
    except (sqlite3.Error, ValueError) as e:
        return f'Query failed: {e}', {'ok': False}
    finally:
        conn.close()
    shown = rows[:MAX_ROWS]
    lines = [' | '.join(names)] + [' | '.join(_cell(v) for v in tuple(r)) for r in shown]
    if len(rows) > MAX_ROWS:
        lines.append(f'… more than {MAX_ROWS} rows; narrow the query.')
    return redact('\n'.join(lines)), {'ok': True, 'count': len(shown)}


def db_schema(table, opener=_open_readonly) -> tuple[str, dict]:
    try:
        conn = opener()
    except sqlite3.Error as e:
        return f'The database could not be opened read-only: {e}', {'ok': False}
    try:
        if table:
            name = str(table).strip()[:100]
            if name in DENIED_TABLES:
                return f'{name} is not available to this tool.', {'ok': False}
            row = conn.execute("SELECT sql FROM sqlite_master WHERE name = ? AND type IN "
                               "('table','view')", (name,)).fetchone()
            if row is None or not row[0]:
                return f'No table named {name!r}.', {'ok': False}
            return row[0], {'ok': True}
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' "
            'ORDER BY name')]
    except sqlite3.Error as e:
        return f'Schema read failed: {e}', {'ok': False}
    finally:
        conn.close()
    names = [n for n in names if n not in DENIED_TABLES]
    return ', '.join(names), {'ok': True, 'count': len(names)}

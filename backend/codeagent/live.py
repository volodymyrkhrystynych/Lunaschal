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

# The tables the agent may read, and for each the COLUMNS it may read: an
# allowlist at both levels. These are operational tables (queues, progress and
# status ledgers, the model service's and the agent's own rows), and even there
# a column is hidden (reads as NULL, so `SELECT *` still works) unless it is
# named here — `llm_jobs.payload` carries the raw journal and food text a job
# was enqueued with, `fanfic_browser_requests.html` a whole fetched page,
# `agent_tasks.prompt` the user's words. A column added later is invisible until
# somebody decides it is operational. Everything not a key here is refused
# outright: the user's content (journal, email, chat, food, spending, location,
# health, writing, ...), every FTS and shadow table, credentials and profile
# text. A bug in a content feature is debugged from job ids, statuses and logs,
# never from the user's words; free-text errors reach the agent only through
# the redacted inference_activity / server_oddities paths.
_TS = ('created_at', 'updated_at', 'started_at', 'finished_at')
COLUMN_ALLOWLIST: dict[str, frozenset] = {t: frozenset(c) for t, c in {
    'llm_jobs': ('id', 'kind', 'target_id', 'status', 'priority', 'cancels', 'attempts') + _TS,
    'server_oddities': ('fingerprint', 'unit', 'kind', 'template', 'sample', 'frame', 'status',
                        'total_count', 'last_scan_count', 'note', 'note_written_at',
                        'first_seen', 'last_seen'),
    'server_oddity_days': ('fingerprint', 'day_key', 'count'),
    'server_oddity_scans': ('id', 'since_ts', 'until_ts', 'journal_available', 'event_count',
                            'created_at'),
    'newspaper_downloads': ('id', 'date', 'status', 'attempts', 'next_attempt_at', 'error') + _TS,
    'newspaper_issues': ('id', 'date', 'byte_size', 'page_count', 'revision', 'last_read_at',
                         'created_at'),
    'newspaper_frontpages': ('id', 'paper', 'date', 'created_at'),
    'knowledge_downloads': ('id', 'zim_name', 'filename', 'total_bytes', 'downloaded_bytes',
                            'status', 'error') + _TS,
    'knowledge_archives': ('id', 'filename', 'language', 'zim_date', 'flavour', 'size',
                           'article_count', 'kind', 'kind_source', 'enabled',
                           'has_fulltext_index', 'has_title_index', 'health', 'health_error',
                           'expected_size', 'scanned_at', 'created_at', 'updated_at'),
    'knowledge_docpacks': ('id', 'registry', 'name', 'version', 'filename', 'size',
                           'chunk_count', 'enabled', 'created_at', 'updated_at'),
    'agent_tasks': ('id', 'repo_id', 'harness', 'status', 'phase', 'base_branch', 'base_sha',
                    'head_sha', 'diff_stat', 'test_exit', 'pr_url', 'error') + _TS,
    'agent_task_events': ('id', 'task_id', 'seq', 'kind', 'created_at'),
    'agent_approvals': ('id', 'task_id', 'kind', 'status', 'created_at', 'answered_at'),
    'agent_task_issues': ('id', 'task_id', 'number', 'url', 'created_at'),
    'merged_prs': ('repo', 'number', 'merged_at', 'entry_id', 'summarized_at', 'created_at'),
    'mobile_sync_state': ('id', 'history_floor', 'created_at'),
    'fanfic_site_limits': ('domain', 'request_interval', 'retrieval_mode', 'browser_seen',
                           'next_request', 'cooldown_until', 'strikes', 'paused', 'reason'),
    'fanfic_watched_scans': ('domain', 'next_page', 'found', 'imported', 'already_in_library',
                             'last_error', 'pass_started_at', 'updated_at'),
    'fanfic_bookmark_scans': ('domain', 'next_page', 'found', 'imported', 'already_in_library',
                              'last_error', 'pass_started_at', 'updated_at'),
    'fanfic_collection_scans': ('id', 'site', 'collection', 'status', 'found', 'imported',
                                'skipped', 'pages', 'error', 'retry_after', 'attempts',
                                'pass_started_at', 'updated_at'),
    'fanfic_browser_requests': ('id', 'fic_id', 'scan_id', 'status', 'attempt_id',
                                'lease_until', 'created_at'),
    'job_email_scans': ('email_id', 'scanned_at', 'matched'),
    # the schema itself (db_schema, reading a column list). Its rows name every
    # table in the file, including ones that are refused; that is documented
    # and accepted, the DDL is in the repo anyway.
    'sqlite_master': ('type', 'name', 'tbl_name', 'sql'),
    'sqlite_schema': ('type', 'name', 'tbl_name', 'sql'),
    'settings': SETTINGS_ALLOWLIST,
}.items()}
ALLOWED_TABLES = frozenset(COLUMN_ALLOWLIST)

# Table-valued and other functions that reach outside the allowlist.
_DENIED_FUNCTION_PREFIXES = ('pragma_', 'load_extension', 'readfile', 'writefile')
# Virtual tables that exist without a sqlite_master row (so the CTE-alias rule
# below would wave them through) and describe the file's layout.
_DENIED_TABLE_PREFIXES = _DENIED_FUNCTION_PREFIXES + ('dbstat', 'sqlite_dbpage')

_SECRET_TEXT = [
    # whole header values, to the end of the line: `Cookie: a=1; b=2` and
    # `Authorization: Basic <b64>` carry the credential past the first token.
    (re.compile(r'(?i)\b(cookie|set-cookie|authorization|proxy-authorization)(["\']?\s*:\s*)[^\r\n]+'),
     r'\1\2[redacted]'),
    # user:password@ (or token@) in a URL
    (re.compile(r'(?i)\b([a-z][a-z0-9+.-]*://)[^\s/@]+@'), r'\1[redacted]@'),
    # a bare "password hunter2" with no separator
    (re.compile(r'(?i)\b(password|passwd|passphrase)(\s+)(?!is\b)["\']?[^\s"\',;]+'),
     r'\1\2[redacted]'),
    (re.compile(r'(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{8,}'), 'Bearer [redacted]'),
    (re.compile(r'\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}'), '[jwt redacted]'),
    (re.compile(r'\b(?:sk|tvly|ghp|github_pat|xox[bp])[-_][A-Za-z0-9_-]{12,}'), '[key redacted]'),
    # env-style names too (LLAMA_API_KEY=x, github_agent_token=x, JWT_SECRET=y):
    # \b does not fire after an underscore, so the name is matched whole.
    (re.compile(r'(?i)([A-Za-z0-9_-]*(?:api[_-]?key|[_-]key|token|secret|password|passwd|cookie'
                r'|authorization|session[_-]?id|sessid))(["\']?\s*[=:]\s*["\']?)[^\s"\',;&]+'), r'\1\2[redacted]'),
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
        root = Path(root)
        schema = root / 'backend' / 'db' / 'schema.sql'
        # Files plus a marker in the schema that is this app's own (its model
        # job queue), so a stub with two empty files is not enough. Forks and
        # renames still pass: that is the point. Not a security boundary on
        # its own — the tools only ever read the host's allowlisted tables.
        return (schema.is_file() and (root / 'backend' / 'codeagent' / 'live.py').is_file()
                and 'CREATE TABLE IF NOT EXISTS llm_jobs' in schema.read_text(errors='ignore'))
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


def validate(name: str, args: dict) -> str | None:
    """Why a call's arguments are unusable, or None. Checked before a call is
    charged to the live budget, so a malformed one costs nothing."""
    args = args if isinstance(args, dict) else {}
    if name == 'server_logs':
        from backend.ops.journal_logs import UNITS
        if args.get('unit') not in UNITS:
            return f'unit must be one of: {", ".join(UNITS)}.'
    elif name == 'db_query':
        err = _check_sql(args.get('sql'))
        if err:
            return err
    return None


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

def _authorizer(action, arg1, arg2, dbname, source, real_tables=None):
    # `real_tables` is every table/view in the file. A name outside it is a
    # CTE alias (a recursive CTE "reads" itself), which reads nothing real; a
    # CTE named like a real table is simply treated as that table, so it can
    # only over-deny. With no set given, every unlisted name is refused.
    if action == sqlite3.SQLITE_FUNCTION:
        if arg2 and str(arg2).lower().startswith(_DENIED_FUNCTION_PREFIXES):
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        if arg1 not in ALLOWED_TABLES:
            if (real_tables is not None and arg1 not in real_tables
                    and not str(arg1 or '').lower().startswith(_DENIED_TABLE_PREFIXES)):
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        if not arg2:  # count(*) and friends name no column
            return sqlite3.SQLITE_OK
        if arg2 in COLUMN_ALLOWLIST[arg1]:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_IGNORE  # reads as NULL
    return sqlite3.SQLITE_DENY


def _open_readonly() -> sqlite3.Connection:
    from backend.db import connection
    path = Path(connection._DB_PATH).resolve()
    conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True, timeout=2,
                           check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA query_only = ON')
    real = {r[0] for r in conn.execute('SELECT name FROM sqlite_master')}
    conn.set_authorizer(lambda *a: _authorizer(*a, real_tables=real))
    return conn


def _cell(value) -> str:
    if value is None:
        return 'NULL'
    if isinstance(value, bytes):
        return f'<{len(value)} bytes>'
    text = str(value).replace('\n', ' ')
    return text[:MAX_CELL_CHARS] + ('…' if len(text) > MAX_CELL_CHARS else '')


PROGRESS_STEPS = 1000  # VM instructions between time checks


def _check_sql(sql) -> str | None:
    sql = str(sql or '').strip().rstrip(';').strip()
    if not sql:
        return 'db_query needs a SELECT statement.'
    if not re.match(r'(?is)^(select|with)\b', sql):
        return 'Only a single SELECT (or WITH … SELECT) is allowed.'
    return None


def db_query(sql, opener=_open_readonly) -> tuple[str, dict]:
    err = _check_sql(sql)
    if err:
        return err, {'ok': False}
    sql = str(sql).strip().rstrip(';').strip()
    try:
        conn = opener()
    except sqlite3.Error as e:
        return f'The database could not be opened read-only: {e}', {'ok': False}
    deadline = time.monotonic() + QUERY_SECONDS
    conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, PROGRESS_STEPS)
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
            if name not in ALLOWED_TABLES or name.startswith('sqlite_'):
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
    names = [n for n in names if n in ALLOWED_TABLES]
    return ', '.join(names), {'ok': True, 'count': len(names)}

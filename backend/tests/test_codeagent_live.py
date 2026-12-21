"""The coding agent's read-only window onto the running app (codeagent/live.py)."""
import json
import sqlite3

import pytest

from backend.ai import service
from backend.codeagent import driver, live
from backend.codeagent import lookups as lk
from backend.db import connection
from backend.db.connection import get_db

OFF = {'web': False, 'tavily_key': ''}


@pytest.fixture(autouse=True)
def clean_service():
    service.reset()
    yield
    service.reset()


@pytest.fixture
def lunaschal_root(tmp_path):
    for rel in ('backend/db/schema.sql', 'backend/codeagent/live.py'):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('CREATE TABLE IF NOT EXISTS llm_jobs (id TEXT);')
    return tmp_path


def make(monkeypatch, root, **kw):
    monkeypatch.setattr(lk.Lookups, '_repo_root', lambda self: root)
    return lk.Lookups(None, lambda *a: None, settings=OFF, **kw)


# ------------------------------------------------------------------ offering

def test_offered_only_for_this_app(monkeypatch, lunaschal_root, tmp_path_factory):
    assert set(live.TOOLS) <= set(make(monkeypatch, lunaschal_root).names)
    other = tmp_path_factory.mktemp('other')
    assert not set(live.TOOLS) & set(make(monkeypatch, other).names)
    assert not set(live.TOOLS) & set(make(monkeypatch, None).names)


def test_a_stub_with_the_right_filenames_is_not_this_app(monkeypatch, tmp_path):
    for rel in ('backend/db/schema.sql', 'backend/codeagent/live.py'):
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text('')
    assert not live.is_lunaschal_checkout(tmp_path)


def test_endpoint_refuses_live_tools_for_another_repo(monkeypatch, tmp_path):
    status, body = make(monkeypatch, tmp_path).call('db_query', {'sql': 'select 1'})
    assert status == 404 and not body['ok']


def test_live_budget(monkeypatch, lunaschal_root):
    lks = make(monkeypatch, lunaschal_root)
    for _ in range(lk.MAX_LIVE):
        assert lks.call('app_state', {})[1]['ok']
    status, body = lks.call('app_state', {})
    assert status == 200 and not body['ok'] and 'budget' in body['text']
    # the ordinary lookups are not charged to it
    assert lks.live_runs == lk.MAX_LIVE


# ---------------------------------------------------------------------- logs

def entry(msg, p=6):
    return {'ts': '2026-12-20T10:00:00+00:00', 'priority': p, 'message': msg}


def test_log_lines_hide_requests_and_filter():
    entries = [entry('1.2.3.4 - - [x] "GET /api/x HTTP/1.1" 200 -'),
               entry('Traceback boom', 3), entry('fine')]
    assert live.format_log_lines(entries) == [
        '2026-12-20 10:00:00 p3 Traceback boom', '2026-12-20 10:00:00 p6 fine']
    assert len(live.format_log_lines(entries, requests=True)) == 3
    assert live.format_log_lines(entries, grep='BOOM') == ['2026-12-20 10:00:00 p3 Traceback boom']


def test_logs_redact_credentials():
    out = live.format_log_lines([entry('Authorization: Bearer abcdefghijklmnop token=hunter2xyz '
                                       'key sk-abcdefghijklmnopqrst')])[0]
    for leaked in ('abcdefghijklmnop', 'hunter2xyz', 'sk-abcdefghijklmnopqrst'):
        assert leaked not in out


def test_server_logs_argv_is_built_from_the_allowlist():
    seen = []

    def journal(argv):
        seen.append(argv)
        return json.dumps({'MESSAGE': 'oops', 'PRIORITY': '3',
                           '__REALTIME_TIMESTAMP': '1766000000000000'})

    text, ev = live.server_logs({'unit': 'lunaschal-llama', 'since': '1h', 'priority': 3}, journal)
    assert ev['ok'] and 'oops' in text
    assert 'lunaschal-llama.service' in seen[0] and '1 hour ago' in seen[0]
    # a unit or time the agent invented never reaches the command line
    text, ev = live.server_logs({'unit': 'ssh.service; rm -rf /'}, journal)
    assert not ev['ok'] and len(seen) == 1
    live.server_logs({'unit': 'lunaschal', 'since': '1 year ago; x'}, journal)
    assert '--since' not in seen[-1]


def test_server_logs_without_a_journal():
    text, ev = live.server_logs({'unit': 'lunaschal'}, lambda argv: None)
    assert not ev['ok'] and 'not readable' in text


# ------------------------------------------------------------------ database

@pytest.fixture
def seeded(client):
    db = get_db()
    db.execute("INSERT INTO llm_jobs (id, kind, status, error, created_at, finished_at, cancels) "
                "VALUES ('j1','journal.polish','error','boom sk-abcdefghijklmnopqrst',1,2,0)")
    db.execute("UPDATE settings SET openai_api_key='sk-secretsecretsecret1', llama_model='qwen36'")
    db.execute("INSERT INTO site_cookies (id, site, cookie, created_at, updated_at) "
                "VALUES ('c1','sb','COOKIEVALUE',1,1)") if _has(db, 'site_cookies', 'site') else None
    db.commit()


def _has(db, table, col):
    return col in [r[1] for r in db.execute(f'PRAGMA table_info({table})')]


def test_query_reads_rows(seeded):
    text, ev = live.db_query("SELECT id, kind, status FROM llm_jobs WHERE id='j1'")
    assert ev['ok'] and 'j1 | journal.polish | error' in text


def test_query_redacts_credential_columns_and_text(seeded):
    text, ev = live.db_query('SELECT * FROM settings')
    assert ev['ok'] and 'sk-secretsecretsecret1' not in text and 'qwen36' in text
    text, _ = live.db_query('SELECT error FROM llm_jobs')
    assert 'sk-abcdefghijklmnopqrst' not in text


def test_query_refuses_credential_tables(seeded):
    for table in ('site_cookies', 'push_devices', 'email_accounts'):
        text, ev = live.db_query(f'SELECT * FROM {table}')
        assert not ev['ok'], table
    assert 'site_cookies' not in live.db_schema(None)[0]
    assert not live.db_schema('email_accounts')[1]['ok']


@pytest.mark.parametrize('sql', [
    "DELETE FROM llm_jobs", "UPDATE llm_jobs SET status='done'",
    "INSERT INTO llm_jobs (id) VALUES ('x')", "DROP TABLE llm_jobs",
    "PRAGMA writable_schema=1", "ATTACH DATABASE '/tmp/x' AS x",
    "SELECT 1; DELETE FROM llm_jobs",
    "WITH t AS (DELETE FROM llm_jobs RETURNING *) SELECT * FROM t",
    "VACUUM", "",
])
def test_query_cannot_write(seeded, sql):
    before = get_db().execute('SELECT count(*) FROM llm_jobs').fetchone()[0]
    text, ev = live.db_query(sql)
    assert not ev['ok']
    assert get_db().execute('SELECT count(*) FROM llm_jobs').fetchone()[0] == before
    assert get_db().execute("SELECT status FROM llm_jobs WHERE id='j1'").fetchone()[0] == 'error'


def test_the_connection_itself_is_read_only(seeded):
    # Even if the prefix check and authorizer were bypassed, the file is mode=ro.
    conn = live._open_readonly()
    conn.set_authorizer(None)
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("UPDATE llm_jobs SET status='done'")
    conn.close()


def test_rows_and_cells_are_capped(client):
    db = get_db()
    for i in range(80):
        db.execute("INSERT INTO llm_jobs (id, kind, created_at) VALUES (?,?,1)",
                   (f'id{i}', 'x' * 500))
    db.commit()
    text, ev = live.db_query('SELECT id, kind FROM llm_jobs')
    assert ev['count'] == live.MAX_ROWS and 'narrow the query' in text
    assert 'x' * (live.MAX_CELL_CHARS + 1) not in text


def test_runaway_query_is_interrupted(client, monkeypatch):
    monkeypatch.setattr(live, 'QUERY_SECONDS', 0.05)
    text, ev = live.db_query('WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM c) '
                             'SELECT count(*) FROM c')
    assert not ev['ok'] and 'time limit' in text


def test_schema(client):
    tables, ev = live.db_schema(None)
    assert ev['ok'] and 'llm_jobs' in tables
    create, _ = live.db_schema('llm_jobs')
    assert 'CREATE TABLE' in create
    assert not live.db_schema('nope')[1]['ok']


# ---------------------------------------------------------- activity and state

def test_inference_activity_and_state(seeded):
    text, ev = live.run('inference_activity', {})
    assert ev['ok'] and 'Counters since' in text and 'journal.polish error' in text
    assert 'sk-abcdefghijklmnopqrst' not in text
    text, ev = live.run('app_state', {})
    assert ev['ok'] and 'paused' in text and 'setting llama_model = qwen36' in text
    assert 'sk-secret' not in text and 'openai_api_key' not in text


# ---------------------------------------------------------------- the prompt

def test_prompt_note_only_on_a_fresh_session_for_this_app(monkeypatch, lunaschal_root):
    d = driver.Driver.__new__(driver.Driver)
    monkeypatch.setattr(driver.Driver, '_prompt_body', lambda self, t, f, s=None: 'BODY')
    from backend.repos import registry
    monkeypatch.setattr(registry, 'repo_root', lambda rid: lunaschal_root)
    task = {'repoId': 'r'}
    assert 'server_logs' in d._prompt_for(task, True)
    assert d._prompt_for(task, False) == 'BODY'
    monkeypatch.setattr(registry, 'repo_root', lambda rid: None)
    assert d._prompt_for(task, True) == 'BODY'


# ------------------------------------------------------------ review findings

def test_malformed_calls_are_not_charged_to_the_live_budget(monkeypatch, lunaschal_root):
    lks = make(monkeypatch, lunaschal_root)
    for args in ({}, {'unit': 'ssh'}):
        assert not lks.call('server_logs', args)[1]['ok']
    assert not lks.call('db_query', {'sql': 'DELETE FROM x'})[1]['ok']
    assert not lks.call('db_query', {})[1]['ok']
    assert lks.live_runs == 0
    assert lks.call('db_schema', {})[1]['ok'] and lks.live_runs == 1


@pytest.mark.parametrize('col', ['code_agent_tavily_key', 'research_search_key',
                                 'websearch_search_key', 'adzuna_app_key', 'github_agent_token',
                                 'hf_token', 'google_oauth_client_secret', 'network_code'])
def test_settings_secrets_read_as_null_whatever_their_name(client, col):
    db = get_db()
    if not _has(db, 'settings', col):
        pytest.skip(f'no {col} column')
    db.execute(f"UPDATE settings SET {col}='SUPERSECRETVALUE'")
    db.commit()
    text, ev = live.db_query(f'SELECT {col} FROM settings')
    assert ev['ok'] and 'SUPERSECRETVALUE' not in text
    text, ev = live.db_query('SELECT * FROM settings')
    assert 'SUPERSECRETVALUE' not in text


def test_settings_is_an_allowlist(client):
    cols = [r[1] for r in get_db().execute('PRAGMA table_info(settings)')]
    text, _ = live.db_query('SELECT * FROM settings')
    header = text.splitlines()[0].split(' | ')
    assert header == cols  # SELECT * still works...
    visible = {c for c, v in zip(cols, text.splitlines()[1].split(' | ')) if v != 'NULL'}
    assert visible <= set(live.SETTINGS_ALLOWLIST)  # ...but only these can carry a value


@pytest.mark.parametrize('name', ['LLAMA_API_KEY=abcd1234', 'github_agent_token=xyz98765',
                                  'JWT_SECRET=hunter2', 'code_agent_tavily_key: abcd1234',
                                  'export HF_TOKEN="abcd1234"', 'OPENAI_API_KEY = abcd1234'])
def test_redact_env_style_names(name):
    out = live.redact(name)
    for leaked in ('abcd1234', 'xyz98765', 'hunter2'):
        assert leaked not in out
    assert '[redacted]' in out


def test_redact_leaves_ordinary_text():
    assert live.redact('job j1 failed after 3 tries') == 'job j1 failed after 3 tries'


@pytest.mark.parametrize('table', ['journal_entries', 'emails', 'messages', 'food_entries',
                                   'spending_logs', 'location_points', 'journal_fts',
                                   'journal_fts_data', 'journal_fts_content', 'messages_fts',
                                   'emails_fts', 'conversations', 'health_samples'])
def test_personal_tables_are_refused(seeded, table):
    text, ev = live.db_query(f'SELECT * FROM {table}')
    assert not ev['ok'], table
    assert not live.db_schema(table)[1]['ok']
    assert table not in live.db_schema(None)[0].split(', ')


def test_every_table_not_allowlisted_is_refused_and_unlisted(client):
    listed = set(live.db_schema(None)[0].split(', '))
    assert listed <= live.ALLOWED_TABLES and 'llm_jobs' in listed
    assert not any(t.endswith(('_fts', '_data', '_idx', '_content')) for t in listed)


def test_a_join_or_subquery_cannot_reach_a_denied_table(seeded):
    for sql in ('SELECT j.id FROM llm_jobs j, journal_entries e',
                'SELECT id FROM llm_jobs WHERE id IN (SELECT id FROM journal_entries)',
                'WITH t AS (SELECT content FROM journal_entries) SELECT * FROM t'):
        assert not live.db_query(sql)[1]['ok'], sql


@pytest.mark.parametrize('sql', [
    "SELECT * FROM pragma_table_info('llm_jobs')",
    "SELECT * FROM pragma_database_list",
    "SELECT name FROM pragma_table_list",
    "SELECT * FROM pragma_function_list",
    "SELECT load_extension('x')",
])
def test_pragma_table_functions_are_blocked(seeded, sql):
    text, ev = live.db_query(sql)
    assert not ev['ok']


def test_authorizer_denies_pragma_functions_directly():
    deny = sqlite3.SQLITE_DENY
    assert live._authorizer(sqlite3.SQLITE_FUNCTION, None, 'pragma_table_info', None, None) == deny
    assert live._authorizer(sqlite3.SQLITE_FUNCTION, None, 'count', None, None) == sqlite3.SQLITE_OK


def test_time_limit_is_checked_often(client, monkeypatch):
    import time as _t
    assert live.PROGRESS_STEPS <= 1000
    monkeypatch.setattr(live, 'QUERY_SECONDS', 0.05)
    started = _t.monotonic()
    text, ev = live.db_query('WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM c) '
                             'SELECT count(*) FROM c')
    assert not ev['ok'] and 'time limit' in text
    assert _t.monotonic() - started < 1.0


# ------------------------------------------------- per-table column allowlist

def _visible(table, where=''):
    text, ev = live.db_query(f'SELECT * FROM {table} {where}')
    assert ev['ok'], text
    lines = text.splitlines()
    cols = lines[0].split(' | ')
    assert len(lines) > 1, f'{table} has no row to check'
    return {c for c, v in zip(cols, lines[1].split(' | ')) if v != 'NULL'}


def test_llm_job_payload_and_error_are_not_readable(client):
    db = get_db()
    db.execute("INSERT INTO llm_jobs (id, kind, payload, status, error, created_at) "
               "VALUES ('pj','journal.polish','{\"raw\":\"my diary secret\"}','error',"
               "'failed on: my diary secret',1)")
    db.commit()
    text, ev = live.db_query('SELECT * FROM llm_jobs')
    assert ev['ok'] and 'diary secret' not in text and 'pj | journal.polish' in text
    for sql in ("SELECT payload FROM llm_jobs", "SELECT error FROM llm_jobs",
                "SELECT * FROM llm_jobs WHERE payload LIKE '%diary%'",
                "SELECT id FROM llm_jobs WHERE error LIKE '%diary%'"):
        text, ev = live.db_query(sql)
        assert 'diary secret' not in text
        assert not ev['count'] if ev['ok'] and 'WHERE' in sql else True
    assert live.db_query("SELECT count(*) FROM llm_jobs WHERE payload LIKE '%diary%'")[0].endswith('0')


def test_every_allowlisted_table_only_exposes_allowlisted_columns(client):
    db = get_db()
    for table, allowed in live.COLUMN_ALLOWLIST.items():
        if table.startswith('sqlite_'):
            continue
        cols = [r[1] for r in db.execute(f'PRAGMA table_info({table})')]
        assert cols, table
        hidden = [c for c in cols if c not in allowed]
        names = ', '.join(f'"{c}"' for c in hidden)
        if not hidden:
            continue
        # the authorizer, not the data, decides: every hidden column is IGNOREd
        for c in hidden:
            assert live._authorizer(sqlite3.SQLITE_READ, table, c, 'main', None) == sqlite3.SQLITE_IGNORE
        for c in cols:
            if c in allowed:
                assert live._authorizer(sqlite3.SQLITE_READ, table, c, 'main', None) == sqlite3.SQLITE_OK
        assert names


@pytest.mark.parametrize('table,col', [
    ('llm_jobs', 'payload'), ('llm_jobs', 'error'),
    ('fanfic_browser_requests', 'html'), ('fanfic_browser_requests', 'url'),
    ('fanfic_browser_requests', 'final_url'),
    ('newspaper_issues', 'markup'),
    ('agent_tasks', 'prompt'), ('agent_tasks', 'pending_input'), ('agent_tasks', 'plan'),
    ('agent_tasks', 'test_output'), ('agent_tasks', 'title'), ('agent_tasks', 'summary'),
    ('agent_task_events', 'payload'),
    ('agent_approvals', 'request'), ('agent_approvals', 'response'),
    ('merged_prs', 'body'),
    ('knowledge_docpacks', 'source_url'),
    ('knowledge_downloads', 'meta4_url'), ('knowledge_downloads', 'source_url'),
    ('fanfic_collection_scans', 'remaining_urls'), ('fanfic_collection_scans', 'username'),
])
def test_content_and_url_columns_are_hidden(table, col):
    assert col not in live.COLUMN_ALLOWLIST[table]
    assert live._authorizer(sqlite3.SQLITE_READ, table, col, 'main', None) == sqlite3.SQLITE_IGNORE


def test_a_new_column_is_hidden_by_default():
    assert live._authorizer(sqlite3.SQLITE_READ, 'llm_jobs', 'brand_new_col', 'main', None) \
        == sqlite3.SQLITE_IGNORE


def test_operational_columns_still_read(client):
    db = get_db()
    db.execute("INSERT INTO llm_jobs (id, kind, status, attempts, created_at) "
               "VALUES ('ok1','x','pending',2,1)")
    db.commit()
    assert {'id', 'kind', 'status', 'attempts'} <= _visible('llm_jobs', "WHERE id='ok1'")


@pytest.mark.parametrize('sql', [
    "SELECT * FROM dbstat", "SELECT name, pgsize FROM dbstat",
    "SELECT * FROM sqlite_dbpage", "SELECT * FROM dbstat('main')",
])
def test_dbstat_is_denied(client, sql):
    assert not live.db_query(sql)[1]['ok']


def test_dbstat_denied_by_the_authorizer_even_as_unknown_name():
    assert live._authorizer(sqlite3.SQLITE_READ, 'dbstat', 'name', 'main', None,
                            real_tables=set()) == sqlite3.SQLITE_DENY


# --------------------------------------------------------- redaction forms

@pytest.mark.parametrize('text,leaked', [
    ('Authorization: Basic dXNlcjpodW50ZXIyc2VjcmV0', 'dXNlcjpodW50ZXIyc2VjcmV0'),
    ('authorization: Basic dXNlcjpodW50ZXIyc2VjcmV0', 'dXNlcjpodW50ZXIyc2VjcmV0'),
    ('Proxy-Authorization: Basic abcdEFGH12345', 'abcdEFGH12345'),
    ('Cookie: a=firstvalue1; b=secondvalue2', 'secondvalue2'),
    ('Cookie: a=firstvalue1; b=secondvalue2', 'firstvalue1'),
    ('Set-Cookie: sid=abc123xyz; Path=/; HttpOnly', 'abc123xyz'),
    ('fetching https://user:hunter2pw@example.com/path', 'hunter2pw'),
    ('fetching https://ghp1234tokenonly@example.com/x', 'ghp1234tokenonly'),
    ('sessionid=abcdef123456', 'abcdef123456'),
    ('session_id: abcdef123456', 'abcdef123456'),
    ('login failed, password hunter2', 'hunter2'),
])
def test_redact_header_userinfo_session_and_bare_password_forms(text, leaked):
    out = live.redact(text)
    assert leaked not in out and '[redacted]' in out


def test_redact_cookie_header_keeps_following_lines():
    out = live.redact('Cookie: a=1; b=2\nnext line stays')
    assert out.endswith('next line stays') and 'b=2' not in out


@pytest.mark.parametrize('text', ['token_count=5', 'monkey=banana', 'keyboard=us',
                                  'visit https://example.com/a@b is fine?'.replace('@b', ''),
                                  'passwords table checked'])
def test_redact_leaves_lookalikes_alone(text):
    assert live.redact(text) == text

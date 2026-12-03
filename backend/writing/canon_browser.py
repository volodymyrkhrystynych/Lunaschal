"""A Fandom wiki crawled by the user's own browser, for when the server is refused.

Fandom answers the server's `requests` with a 403 — on `Special:Statistics`, on
the dump links, on the API alike — because it looks like what it is, a bot. The
browser extension's Canon tab (`extension/canon.html`, `extension/lib/canon.js`)
is not refused: it fetches with the user's real browser, cookies and all. So the
server keeps the crawl and the browser only carries requests, the same shape as
the journal's link archive (`backend/journal/web_archive.py`) and FF.net's
browser mode (`backend/fanfic/browser.py`).

The crawl walks the **MediaWiki API**, not the HTML: `generator=allpages` with
`prop=revisions` hands back each page's raw wikitext, fifty at a time, which is
exactly what `canon_import.page_chunks` was written for — so a crawled source
and an imported dump are the same chunks from the same text. Three phases:

1. `siteinfo` — the wiki's name and base URL;
2. `pages` — every main-namespace article, non-redirects only;
3. `redirects` — every redirect's (from, to), which become alias rows.

Things that are not obvious:

- **The server builds every URL.** The extension is handed one URL at a time
  and checks only that it is https and an `api.php`; what host and what query
  are decided here, from the row's `wiki_host`, which passed the SSRF guard
  when the import was created. A result is accepted only for the URL the
  server last handed out (`token`), so a stale or replayed batch is a 409.
- **The position is on the row, the pages are in a staging file.**
  `crawl_phase` and `crawl_continue` (the API's own `continue` object) are
  written after each batch is committed to `CANON_ROOT/.<id>.crawl.sqlite`. A
  restart, a closed tab, a laptop lid — the next poll picks up the next batch.
  That is why `_reset_stale_canon_imports` leaves `method='browser'` rows alone.
  The batch and the position are not one transaction (two databases), so a
  crash between them re-sends at most one batch of fifty, which costs a few
  duplicate chunks and nothing else.
- **A page with no revision in this response is not lost.** MediaWiki splits a
  batch whose text is too large and continues with `rvcontinue`; the pages it
  could not fit come back, with text, on the next request. Only pages that
  carry text are written, so nothing is written twice.
- **A block is not a failure.** A 403 or a challenge page in the browser is
  reported as `blocked`; the source stays `importing` with the message, and the
  same request is handed out again once the user has cleared it in a tab.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlencode, urlparse

from backend.db.connection import get_db
from backend.writing import canon_import
from backend.writing.canon_tools import canon_root

PHASES = ('siteinfo', 'pages', 'redirects')
PAGE_BATCH = 50
REDIRECT_BATCH = 500
# A control tab polls every few seconds; thirty without one is a browser gone.
ONLINE_SECONDS = 30
# Asked of the extension between requests: a person reading a wiki is slower
# than this, and the crawl of a large fandom is hours either way.
DELAY_MS = 750
MAX_BODY_BYTES = 32 * 1024 * 1024

_lock = threading.RLock()
_seen: dict[str, float] = {}
_blocked: dict[str, str] = {}


class CrawlConflict(ValueError):
    """A result for a request this crawl is no longer waiting on."""


def staging_path(source_id: str) -> Path:
    return canon_root() / f'.{source_id}.crawl.sqlite'


def api_base(url: str) -> tuple[str, str]:
    """(host, api.php URL) for a pasted wiki link. Fandom's is /api.php, or
    /<lang>/api.php for a language wiki; a classic MediaWiki is /w/api.php."""
    parsed = urlparse((url or '').strip())
    if parsed.scheme not in ('http', 'https') or not parsed.hostname:
        raise canon_import.CanonImportError('Paste an http(s) link to the wiki')
    host = parsed.hostname.lower()
    path = parsed.path or '/'
    if path.startswith('/w/'):
        prefix = '/w'
    else:
        m = re.match(r'^(/[a-z]{2,3}(?:-[a-z]+)?)/(?:wiki/|api\.php)', path)
        prefix = m.group(1) if m else ''
    return host, f'https://{host}{prefix}/api.php'


def _client(client_id) -> str:
    if not isinstance(client_id, str) or not re.fullmatch(r'[a-zA-Z0-9-]{16,80}', client_id):
        raise ValueError('Invalid browser connection identifier')
    _seen[client_id] = time.time()
    return client_id


def online() -> bool:
    cutoff = time.time() - ONLINE_SECONDS
    with _lock:
        return any(seen > cutoff for seen in _seen.values())


def progress(row) -> dict | None:
    """What the Canon panel shows under a crawling source."""
    if row['method'] != 'browser' or row['status'] != 'importing':
        return None
    return {'stage': row['crawl_phase'] or 'siteinfo', 'pages': row['pages'],
            'waitingForBrowser': not online(), 'blocked': _blocked.get(row['id'])}


def create(name: str, url: str) -> str:
    """A new browser-crawled source. Raises CanonImportError for a bad link."""
    from ulid import ULID

    from backend.research.web import UnsafeUrl, assert_public_url

    host, api = api_base(url)
    try:
        assert_public_url(api)
    except UnsafeUrl as e:
        raise canon_import.CanonImportError(str(e)) from e
    now = int(time.time())
    source_id = str(ULID())
    db = get_db()
    db.execute(
        'INSERT INTO writing_canon_sources(id, name, wiki_host, source_url, status, method,'
        " crawl_phase, created_at, updated_at) VALUES (?,?,?,?,'importing','browser','siteinfo',?,?)",
        (source_id, name, host, api, now, now))
    db.commit()
    return source_id


def _job_url(row) -> str:
    phase = row['crawl_phase'] or 'siteinfo'
    params = {'action': 'query', 'format': 'json', 'formatversion': '2'}
    if phase == 'siteinfo':
        params.update(meta='siteinfo', siprop='general')
    elif phase == 'pages':
        params.update(generator='allpages', gapnamespace='0', gapfilterredir='nonredirects',
                      gaplimit=str(PAGE_BATCH), prop='revisions', rvprop='content',
                      rvslots='main')
    else:
        params.update(generator='allpages', gapnamespace='0', gapfilterredir='redirects',
                      gaplimit=str(REDIRECT_BATCH), redirects='1')
    if row['crawl_continue']:
        try:
            cont = json.loads(row['crawl_continue'])
        except ValueError:
            cont = {}
        if isinstance(cont, dict):
            params.update({str(k): str(v) for k, v in cont.items()})
    return f'{row["source_url"]}?{urlencode(params)}'


def _token(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()[:24]


def _crawling():
    return get_db().execute(
        "SELECT * FROM writing_canon_sources WHERE method='browser' AND status='importing'"
        ' ORDER BY created_at, id LIMIT 1').fetchone()


def connect(client_id) -> dict:
    with _lock:
        _client(client_id)
    return status()


def disconnect(client_id) -> None:
    with _lock:
        if isinstance(client_id, str):
            _seen.pop(client_id, None)


def status() -> dict:
    n = get_db().execute(
        "SELECT COUNT(*) FROM writing_canon_sources WHERE method='browser' AND status='importing'"
    ).fetchone()[0]
    return {'online': online(), 'queued': n}


def poll(client_id) -> dict:
    """The next request the crawl needs, or nothing. One source at a time,
    oldest first; the same request comes back until its result is accepted."""
    with _lock:
        _client(client_id)
        row = _crawling()
        job = None
        if row is not None:
            url = _job_url(row)
            job = {'sourceId': row['id'], 'name': row['name'], 'phase': row['crawl_phase'],
                   'pages': row['pages'], 'url': url, 'token': _token(url),
                   'delayMs': DELAY_MS, 'blocked': _blocked.get(row['id'])}
        return {'job': job, 'crawler': status()}


def _fail(source_id: str, message: str) -> None:
    db = get_db()
    db.execute("UPDATE writing_canon_sources SET status='error', error=?, updated_at=? WHERE id=?",
               (message[:500], int(time.time()), source_id))
    db.commit()
    _blocked.pop(source_id, None)
    staging_path(source_id).unlink(missing_ok=True)


def _advance(source_id: str, phase: str, cont: dict | None, **cols) -> None:
    sets = {'crawl_phase': phase, 'crawl_continue': json.dumps(cont) if cont else None,
            'updated_at': int(time.time()), **cols}
    db = get_db()
    db.execute(f'UPDATE writing_canon_sources SET {", ".join(f"{k}=?" for k in sets)} WHERE id=?',
               (*sets.values(), source_id))
    db.commit()


def _next_phase(phase: str) -> str | None:
    i = PHASES.index(phase)
    return PHASES[i + 1] if i + 1 < len(PHASES) else None


def submit(source_id: str, client_id, *, token: str, outcome: str,
           body=None, message: str | None = None) -> dict:
    """Record one batch the browser fetched. `outcome` is 'ok' (body is the
    API's JSON), 'blocked' (a 403 or challenge page — try again later) or
    'error'. Returns the source's new state."""
    if outcome not in ('ok', 'blocked', 'error'):
        raise ValueError('Unknown outcome')
    with _lock:
        _client(client_id)
        db = get_db()
        row = db.execute('SELECT * FROM writing_canon_sources WHERE id=?', (source_id,)).fetchone()
        if row is None or row['method'] != 'browser' or row['status'] != 'importing':
            raise CrawlConflict('This wiki is not being crawled any more.')
        if token != _token(_job_url(row)):
            raise CrawlConflict('That batch was already taken.')
        if outcome == 'blocked':
            _blocked[source_id] = (message or 'The wiki refused the browser').strip()[:300]
            return {'status': 'importing', 'blocked': _blocked[source_id]}
        _blocked.pop(source_id, None)
        if outcome == 'error':
            _fail(source_id, (message or 'The browser could not fetch the wiki').strip())
            return {'status': 'error'}
        if not isinstance(body, dict):
            raise ValueError('body must be the API response')
        if 'error' in body:
            err = body['error']
            info = err.get('info') if isinstance(err, dict) else str(err)
            _fail(source_id, f'The wiki API answered: {info}')
            return {'status': 'error'}
        try:
            return _apply(row, body)
        except canon_import.CanonImportError as e:
            _fail(source_id, str(e))
            return {'status': 'error'}


def _apply(row, body: dict) -> dict:
    source_id = row['id']
    phase = row['crawl_phase'] or 'siteinfo'
    query = body.get('query') or {}
    cont = body.get('continue') if isinstance(body.get('continue'), dict) else None
    root = canon_root()
    root.mkdir(parents=True, exist_ok=True)

    if phase == 'siteinfo':
        general = query.get('general') or {}
        if not general:
            raise canon_import.CanonImportError('That link is not a MediaWiki wiki')
        name = row['name']
        if not name or name == 'Canon wiki':
            name = (general.get('sitename') or row['wiki_host'] or 'Canon wiki').strip()
        writer = canon_import.CanonWriter(staging_path(source_id), fresh=True)
        writer.close()
        _advance(source_id, 'pages', None, name=name, pages=0, chunks=0)
        return {'status': 'importing', 'phase': 'pages'}

    writer = canon_import.CanonWriter(staging_path(source_id), fresh=False)
    try:
        if phase == 'pages':
            for page in query.get('pages') or []:
                if page.get('ns', 0) != 0:
                    continue
                revs = page.get('revisions') or []
                if not revs:
                    continue
                slot = (revs[-1].get('slots') or {}).get('main') or revs[-1]
                text = slot.get('content')
                if text is None:
                    text = slot.get('*')
                if isinstance(text, str):
                    writer.add_page(page.get('title') or '', text)
        else:
            for r in query.get('redirects') or []:
                writer.add_redirect(r.get('from') or '', r.get('to') or '')
        writer.flush()
    finally:
        writer.close()

    pages = row['pages'] + writer.pages
    chunks = row['chunks'] + writer.chunks
    if cont:
        _advance(source_id, phase, cont, pages=pages, chunks=chunks)
        return {'status': 'importing', 'phase': phase, 'pages': pages}
    following = _next_phase(phase)
    if following:
        _advance(source_id, following, None, pages=pages, chunks=chunks)
        return {'status': 'importing', 'phase': following, 'pages': pages}
    return _finish(row, pages, chunks)


def _finish(row, pages: int, chunks: int) -> dict:
    source_id = row['id']
    part = staging_path(source_id)
    db = get_db()
    name = db.execute('SELECT name FROM writing_canon_sources WHERE id=?',
                      (source_id,)).fetchone()['name']
    writer = canon_import.CanonWriter(part, fresh=False)
    try:
        writer.finish(name=name, description=f'{name} — crawled through the MediaWiki API',
                      source_url=f'https://{row["wiki_host"]}/')
    finally:
        writer.close()
    filename = canon_import.install(source_id, part)
    db.execute(
        "UPDATE writing_canon_sources SET status='ready', error=NULL, filename=?, pages=?,"
        ' chunks=?, crawl_phase=NULL, crawl_continue=NULL, updated_at=? WHERE id=?',
        (filename, pages, chunks, int(time.time()), source_id))
    db.commit()
    return {'status': 'ready', 'pages': pages}


def cancel(source_id: str) -> None:
    _blocked.pop(source_id, None)
    staging_path(source_id).unlink(missing_ok=True)

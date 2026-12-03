"""A Fandom wiki crawled by the browser extension through the MediaWiki API.

The extension is played by the test: it polls, "fetches" the URL it was
handed by answering with recorded API JSON, and posts that back.
"""
from urllib.parse import parse_qs, urlparse

import pytest

from backend.db import connection
from backend.db.connection import get_db
from backend.research import web
from backend.writing import canon_browser
from backend.writing.canon_tools import CanonTools

CLIENT = 'test-client-0123456789'

ARTICLE = """{{Infobox character
|name = Mara Vell
|affiliation = The Harbour Guild
}}
'''Mara Vell''' is a smuggler from [[Port Ash]].

== Abilities ==
She can pick any lock in Port Ash.
"""


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setenv('CANON_ROOT', str(tmp_path / 'canon'))
    monkeypatch.setattr(web, 'assert_public_url', lambda url: url)
    canon_browser._seen.clear()
    canon_browser._blocked.clear()


def _page(title, text):
    return {'ns': 0, 'title': title, 'revisions': [{'slots': {'main': {'content': text}}}]}


def _answer(url):
    """What saltroads.fandom.com's API says to each request the crawl makes."""
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    if q.get('meta') == 'siteinfo':
        return {'query': {'general': {'sitename': 'Salt Roads Wiki'}}}
    if q.get('gapfilterredir') == 'nonredirects':
        if 'gapcontinue' not in q:
            # The second page had no room in this response: it comes back
            # with its text on the next request, as MediaWiki does.
            return {'continue': {'gapcontinue': 'Port_Ash', 'continue': 'gapcontinue||'},
                    'query': {'pages': [_page('Mara Vell', ARTICLE),
                                        {'ns': 0, 'title': 'Port Ash'}]}}
        return {'query': {'pages': [_page('Port Ash', 'A harbour town where smugglers meet.')]}}
    return {'query': {'redirects': [{'from': 'Mara', 'to': 'Mara Vell'}],
                      'pages': [{'ns': 0, 'title': 'Mara Vell'}]}}


def _crawl(client, *, max_steps=20, stop_after=None):
    for step in range(max_steps):
        if stop_after is not None and step == stop_after:
            return
        job = client.post('/api/writing/canon/browser/poll', json={'clientId': CLIENT}).get_json()['job']
        if job is None:
            return
        assert job['url'].startswith('https://saltroads.fandom.com/api.php?')
        resp = client.post(f'/api/writing/canon/browser/{job["sourceId"]}/result', json={
            'clientId': CLIENT, 'token': job['token'], 'outcome': 'ok', 'body': _answer(job['url'])})
        assert resp.status_code == 200, resp.get_json()
    raise AssertionError('the crawl never finished')


def _start(client, url='https://saltroads.fandom.com/wiki/Mara_Vell'):
    resp = client.post('/api/writing/canon/fetch', json={'url': url})
    assert resp.status_code == 202
    assert resp.get_json()['method'] == 'browser'
    return resp.get_json()['id']


def _link(sid):
    get_db().execute("INSERT INTO writing_projects(id, title, created_at, updated_at)"
                     " VALUES ('p1', 'Book', 0, 0)")
    get_db().execute("INSERT INTO writing_project_canon VALUES ('p1', ?, 0)", (sid,))
    get_db().commit()


def test_a_wiki_link_becomes_a_browser_crawl_that_waits_for_the_extension(client):
    sid = _start(client)
    row = client.get('/api/writing/canon').get_json()[0]
    assert row['id'] == sid and row['status'] == 'importing'
    assert row['progress']['waitingForBrowser'] is True
    client.post('/api/writing/canon/browser/connect', json={'clientId': CLIENT})
    assert client.get('/api/writing/canon').get_json()[0]['progress']['waitingForBrowser'] is False


def test_the_crawl_builds_a_searchable_canon_with_aliases(client):
    sid = _start(client)
    _crawl(client)
    row = get_db().execute('SELECT * FROM writing_canon_sources WHERE id=?', (sid,)).fetchone()
    assert row['status'] == 'ready', row['error']
    assert row['name'] == 'Salt Roads Wiki'
    assert row['pages'] == 2
    assert row['crawl_continue'] is None
    assert not canon_browser.staging_path(sid).exists()

    _link(sid)
    tools = CanonTools('p1')
    hits = tools.hits('lock', 5)
    assert hits and hits[0]['title'].startswith('Mara Vell')
    assert 'Harbour Guild' in tools.article(hits[0]['id'])['text']
    assert any(h['title'].startswith('Mara') for h in tools.hits('Mara', 5))
    assert tools.hits('harbour town', 5)


def test_a_restart_mid_crawl_resumes_rather_than_failing(client):
    sid = _start(client)
    _crawl(client, stop_after=2)  # siteinfo and the first batch of pages
    connection._reset_stale_canon_imports(get_db())
    row = get_db().execute('SELECT * FROM writing_canon_sources WHERE id=?', (sid,)).fetchone()
    assert row['status'] == 'importing'
    assert row['crawl_phase'] == 'pages' and 'Port_Ash' in row['crawl_continue']
    _crawl(client)
    assert get_db().execute('SELECT status, pages FROM writing_canon_sources WHERE id=?',
                            (sid,)).fetchone()['pages'] == 2


def test_a_stale_batch_is_refused(client):
    sid = _start(client)
    job = client.post('/api/writing/canon/browser/poll', json={'clientId': CLIENT}).get_json()['job']
    body = {'clientId': CLIENT, 'token': job['token'], 'outcome': 'ok', 'body': _answer(job['url'])}
    assert client.post(f'/api/writing/canon/browser/{sid}/result', json=body).status_code == 200
    assert client.post(f'/api/writing/canon/browser/{sid}/result', json=body).status_code == 409


def test_a_block_keeps_the_crawl_and_reports_it(client):
    sid = _start(client)
    job = client.post('/api/writing/canon/browser/poll', json={'clientId': CLIENT}).get_json()['job']
    resp = client.post(f'/api/writing/canon/browser/{sid}/result', json={
        'clientId': CLIENT, 'token': job['token'], 'outcome': 'blocked', 'message': 'HTTP 403'})
    assert resp.get_json() == {'status': 'importing', 'blocked': 'HTTP 403'}
    again = client.post('/api/writing/canon/browser/poll', json={'clientId': CLIENT}).get_json()['job']
    assert again['token'] == job['token'] and again['blocked'] == 'HTTP 403'
    assert client.get('/api/writing/canon').get_json()[0]['progress']['blocked'] == 'HTTP 403'
    _crawl(client)
    assert client.get('/api/writing/canon').get_json()[0]['status'] == 'ready'


def test_an_api_error_fails_the_source(client):
    sid = _start(client)
    job = client.post('/api/writing/canon/browser/poll', json={'clientId': CLIENT}).get_json()['job']
    client.post(f'/api/writing/canon/browser/{sid}/result', json={
        'clientId': CLIENT, 'token': job['token'], 'outcome': 'ok',
        'body': {'error': {'code': 'readapidenied', 'info': 'You need read permission'}}})
    row = client.get('/api/writing/canon').get_json()[0]
    assert row['status'] == 'error' and 'read permission' in row['error']


def test_deleting_a_crawl_cancels_it(client):
    sid = _start(client)
    _crawl(client, stop_after=2)
    assert canon_browser.staging_path(sid).exists()
    assert client.delete(f'/api/writing/canon/{sid}').status_code == 200
    assert not canon_browser.staging_path(sid).exists()
    assert client.post('/api/writing/canon/browser/poll',
                       json={'clientId': CLIENT}).get_json()['job'] is None


def test_a_bad_client_id_is_refused(client):
    assert client.post('/api/writing/canon/browser/poll', json={'clientId': 'x'}).status_code == 400


@pytest.mark.parametrize('url,api', [
    ('https://saltroads.fandom.com/wiki/Mara_Vell', 'https://saltroads.fandom.com/api.php'),
    ('https://saltroads.fandom.com/de/wiki/Mara_Vell', 'https://saltroads.fandom.com/de/api.php'),
    ('https://saltroads.fandom.com/pt-br/wiki/X', 'https://saltroads.fandom.com/pt-br/api.php'),
    ('https://en.wikipedia.org/w/index.php?title=X', 'https://en.wikipedia.org/w/api.php'),
    ('http://saltroads.fandom.com', 'https://saltroads.fandom.com/api.php'),
])
def test_the_api_url_comes_from_the_wiki_link(url, api):
    assert canon_browser.api_base(url)[1] == api


def test_the_server_builds_every_url_on_the_wiki_host(client):
    sid = _start(client)
    get_db().execute('UPDATE writing_canon_sources SET crawl_continue=? WHERE id=?',
                     ('{"gapcontinue": "B&action=delete"}', sid))
    get_db().commit()
    job = client.post('/api/writing/canon/browser/poll', json={'clientId': CLIENT}).get_json()['job']
    parsed = urlparse(job['url'])
    assert parsed.hostname == 'saltroads.fandom.com'
    assert parse_qs(parsed.query)['action'] == ['query']

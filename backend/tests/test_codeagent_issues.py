"""The coding agent filing GitHub issues: offered only when it can work, capped
per task from the database, never filed twice under one title, and a refusal
from GitHub is a result the agent reads rather than a crash."""
import time

import pytest
import requests
from ulid import ULID

from backend.codeagent import github, tasks
from backend.codeagent import lookups as lk
from backend.db.connection import get_db
from backend.push import notify

GH = {'web': False, 'tavily_key': '', 'github_token': 'machine-token'}


def add_repo(remote='https://github.com/me/Lunaschal'):
    rid = str(ULID())
    now = int(time.time())
    get_db().execute(
        "INSERT INTO repos (id, slug, name, remote_url, clone_state, is_default, created_at, "
        "updated_at) VALUES (?, ?, 'Lunaschal', ?, 'ready', 0, ?, ?)",
        (rid, f'r-{rid[-6:].lower()}', remote, now, now))
    get_db().commit()
    return rid


@pytest.fixture
def repo_id():
    return add_repo()


@pytest.fixture
def task_id(repo_id):
    return tasks.create(repo_id, 'Why is the feed slow?', mode='ask')['id']


@pytest.fixture
def filed(monkeypatch):
    calls = []

    def open_issue(token, owner, repo, *, title, body):
        calls.append({'token': token, 'owner': owner, 'repo': repo, 'title': title, 'body': body})
        return 40 + len(calls), f'https://github.com/{owner}/{repo}/issues/{40 + len(calls)}'

    monkeypatch.setattr(github, 'open_issue', open_issue)
    monkeypatch.setattr(notify, 'issue_filed', lambda task_id, issue: None)
    return calls


def make(repo_id, task_id, events=None, settings=GH):
    sink = events if events is not None else []
    return lk.Lookups(repo_id, lambda kind, p: sink.append((kind, p)), settings=settings,
                      task_id=task_id)


# ---------------------------------------------------------------- offering

def test_offered_only_with_a_token_a_github_remote_and_a_task(repo_id, task_id):
    assert 'github_issue_create' in make(repo_id, task_id).names
    assert 'github_issue_create' not in make(repo_id, task_id, settings={**GH, 'github_token': ''}).names
    assert 'github_issue_create' not in make(repo_id, None).names
    gitlab = add_repo('https://gitlab.com/me/Lunaschal')
    assert 'github_issue_create' not in make(gitlab, task_id).names


def test_the_setting_is_read_from_the_machine_account_token():
    get_db().execute("UPDATE settings SET github_agent_token=' tok '")
    get_db().commit()
    assert lk._code_agent_settings()['github_token'] == 'tok'


# ----------------------------------------------------------------- filing

def test_an_issue_is_filed_recorded_and_logged(repo_id, task_id, filed):
    events = []
    status, result = make(repo_id, task_id, events).call(
        'github_issue_create', {'title': '  Feed   is slow ', 'body': 'Evidence: feed.py:12'})
    assert status == 200 and result['ok'] is True
    assert result['text'] == 'Filed issue #41: https://github.com/me/Lunaschal/issues/41'

    [call] = filed
    assert (call['token'], call['owner'], call['repo']) == ('machine-token', 'me', 'Lunaschal')
    assert call['title'] == 'Feed is slow'
    assert call['body'].startswith('Evidence: feed.py:12') and task_id in call['body']

    assert tasks.issues_for(task_id) == [
        {'number': 41, 'url': 'https://github.com/me/Lunaschal/issues/41', 'title': 'Feed is slow'}]
    [(kind, ev)] = events
    assert kind == 'proxy' and ev['tool'] == 'github_issue_create' and ev['ok'] is True
    assert ev['issue']['number'] == 41


def test_the_same_title_returns_the_first_issue(repo_id, task_id, filed):
    lookups = make(repo_id, task_id)
    lookups.call('github_issue_create', {'title': 'Feed is slow', 'body': 'a'})
    _, again = lookups.call('github_issue_create', {'title': 'feed is SLOW', 'body': 'b'})
    assert len(filed) == 1
    assert again['ok'] is True and 'Already filed as #41' in again['text']


def test_the_cap_is_counted_from_the_database(repo_id, task_id, filed, monkeypatch):
    monkeypatch.setattr(lk, 'MAX_ISSUES', 2)
    make(repo_id, task_id).call('github_issue_create', {'title': 'One', 'body': 'x'})
    make(repo_id, task_id).call('github_issue_create', {'title': 'Two', 'body': 'x'})
    # A fresh Lookups is a resumed session or a restarted server.
    _, result = make(repo_id, task_id).call('github_issue_create', {'title': 'Three', 'body': 'x'})
    assert result['ok'] is False and 'already filed 2 issues' in result['text']
    assert len(filed) == 2


def test_title_and_body_are_required_and_clipped(repo_id, task_id, filed):
    lookups = make(repo_id, task_id)
    _, result = lookups.call('github_issue_create', {'title': ' ', 'body': 'x'})
    assert result['ok'] is False and 'needs a title' in result['text']
    _, result = lookups.call('github_issue_create', {'title': 'T'})
    assert result['ok'] is False and 'needs a body' in result['text']
    assert filed == []

    lookups.call('github_issue_create', {'title': 't' * 1000, 'body': 'b' * 100_000})
    [call] = filed
    assert len(call['title']) == lk.MAX_ISSUE_TITLE
    assert call['body'].startswith('b' * lk.MAX_ISSUE_BODY)
    assert len(call['body']) < lk.MAX_ISSUE_BODY + 500


def test_a_refusal_from_github_is_a_result_and_records_nothing(repo_id, task_id, monkeypatch):
    def refuse(*a, **k):
        raise github.GitHubError('GitHub refused the issue (403): Resource not accessible')

    monkeypatch.setattr(github, 'open_issue', refuse)
    status, result = make(repo_id, task_id).call('github_issue_create', {'title': 'T', 'body': 'B'})
    assert status == 200 and result['ok'] is False and '403' in result['text']
    assert tasks.issues_for(task_id) == []


def test_a_failed_push_does_not_fail_the_filing(repo_id, task_id, filed, monkeypatch):
    def boom(task_id, issue):
        raise RuntimeError('apns down')

    monkeypatch.setattr(notify, 'issue_filed', boom)
    _, result = make(repo_id, task_id).call('github_issue_create', {'title': 'T', 'body': 'B'})
    assert result['ok'] is True and len(tasks.issues_for(task_id)) == 1


def test_the_task_payload_carries_its_issues(client, repo_id, task_id):
    tasks.record_issue(task_id, 7, 'https://github.com/me/Lunaschal/issues/7', 'Seven')
    body = client.get(f'/api/code/tasks/{task_id}').get_json()
    assert body['task']['issues'] == [
        {'number': 7, 'url': 'https://github.com/me/Lunaschal/issues/7', 'title': 'Seven'}]
    [listed] = client.get('/api/code/tasks').get_json()['tasks']
    assert listed['issues'][0]['number'] == 7


# ------------------------------------------------------------- open_issue

class FakeResponse:
    def __init__(self, status, data=None, text=''):
        self.status_code, self._data, self.text = status, data, text

    def json(self):
        if self._data is None:
            raise ValueError('no json')
        return self._data


def test_open_issue_posts_and_returns_number_and_url(monkeypatch):
    seen = {}

    def post(url, headers, timeout, json):
        seen.update(url=url, auth=headers.get('Authorization'), json=json)
        return FakeResponse(201, {'number': 12, 'html_url': 'https://github.com/o/r/issues/12'})

    monkeypatch.setattr(requests, 'post', post)
    assert github.open_issue('tok', 'o', 'r', title='T', body='B') == (
        12, 'https://github.com/o/r/issues/12')
    assert seen == {'url': 'https://api.github.com/repos/o/r/issues', 'auth': 'Bearer tok',
                    'json': {'title': 'T', 'body': 'B'}}


def test_open_issue_names_the_missing_permission(monkeypatch):
    monkeypatch.setattr(requests, 'post', lambda *a, **k: FakeResponse(
        403, {'message': 'Resource not accessible by personal access token'}))
    with pytest.raises(github.GitHubError, match='cannot open issues here'):
        github.open_issue('tok', 'o', 'r', title='T', body='B')


def test_open_issue_when_github_is_unreachable(monkeypatch):
    def down(*a, **k):
        raise requests.ConnectionError('no route')

    monkeypatch.setattr(requests, 'post', down)
    with pytest.raises(github.GitHubError, match='unreachable'):
        github.open_issue('tok', 'o', 'r', title='T', body='B')

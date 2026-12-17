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
    tasks.confirm_issue(tasks.begin_issue(task_id, 'Seven'), 7,
                        'https://github.com/me/Lunaschal/issues/7')
    tasks.begin_issue(task_id, 'Not confirmed yet')  # clients never see this one
    body = client.get(f'/api/code/tasks/{task_id}').get_json()
    assert body['task']['issues'] == [
        {'number': 7, 'url': 'https://github.com/me/Lunaschal/issues/7', 'title': 'Seven'}]
    [listed] = client.get('/api/code/tasks').get_json()['tasks']
    assert listed['issues'][0]['number'] == 7


# --------------------------------------------------- when the answer is lost

class LossyGitHub:
    """Creates the issue, then loses the answer, the way a read timeout does."""

    def __init__(self, creates=True, lists=True):
        self.creates, self.lists = creates, lists
        self.issues, self.posts = [], 0

    def post(self, url, headers, timeout, json):
        self.posts += 1
        if self.creates:
            n = 50 + len(self.issues)
            self.issues.append({'number': n, 'html_url': f'https://github.com/me/Lunaschal/issues/{n}',
                                **json})
        raise requests.ReadTimeout('read timed out')

    def get(self, url, headers, timeout, params):
        if not self.lists:
            raise requests.ConnectionError('down')
        return FakeResponse(200, list(self.issues))


@pytest.fixture
def lossy(monkeypatch):
    def install(**kw):
        gh = LossyGitHub(**kw)
        monkeypatch.setattr(requests, 'post', gh.post)
        monkeypatch.setattr(requests, 'get', gh.get)
        monkeypatch.setattr(notify, 'issue_filed', lambda task_id, issue: None)
        return gh
    return install


def file(repo_id, task_id, title='T'):
    return make(repo_id, task_id).call('github_issue_create', {'title': title, 'body': 'B'})[1]


def age(task_id, seconds):
    get_db().execute('UPDATE agent_task_issues SET created_at = created_at - ? WHERE task_id=?',
                     (seconds, task_id))
    get_db().commit()


def test_an_issue_whose_answer_was_lost_is_found_at_once(repo_id, task_id, lossy):
    gh = lossy()
    result = file(repo_id, task_id)
    assert result['ok'] is True and 'Filed issue #50' in result['text']
    assert [i['number'] for i in tasks.issues_for(task_id)] == [50] and gh.posts == 1


def test_retries_never_send_twice_while_github_cannot_be_checked(repo_id, task_id, lossy):
    gh = lossy(lists=False)
    for _ in range(5):
        result = file(repo_id, task_id)
        assert result['ok'] is False and 'may or may not exist' in result['text']
    assert gh.posts == 1 and tasks.issues_for(task_id) == []
    age(task_id, 3600)  # old enough to settle, but GitHub still cannot say
    file(repo_id, task_id)
    assert gh.posts == 1

    gh.lists = True
    result = file(repo_id, task_id)
    assert result['ok'] is True and 'Already filed as #50' in result['text']
    assert gh.posts == 1 and len(tasks.issues_for(task_id)) == 1


def test_it_is_sent_again_only_once_github_has_had_time_to_create_it(repo_id, task_id, lossy):
    gh = lossy(creates=False)
    file(repo_id, task_id)
    assert file(repo_id, task_id)['ok'] is False and gh.posts == 1
    age(task_id, lk.ISSUE_SETTLE_SECONDS)
    gh.creates = True
    assert file(repo_id, task_id)['ok'] is True
    assert gh.posts == 2 and len(gh.issues) == 1 and len(tasks.issue_rows(task_id)) == 1


def test_unconfirmed_issues_count_toward_the_cap(repo_id, task_id, lossy):
    gh = lossy(lists=False)
    for title in ('One', 'Two', 'Three', 'Four', 'Five'):
        result = file(repo_id, task_id, title)
    assert gh.posts == lk.MAX_ISSUES and 'the most it may' in result['text']


def test_another_issue_by_the_same_task_is_not_mistaken_for_it(monkeypatch):
    other = {'number': 1, 'html_url': 'u', 'body': github.issue_footer('task', 'other-row')}
    monkeypatch.setattr(requests, 'get', lambda *a, **k: FakeResponse(200, [other, {'body': None}]))
    assert github.find_issue('tok', 'o', 'r', 'this-row', 0) is None


def test_a_full_list_is_not_read_as_no_such_issue(monkeypatch):
    monkeypatch.setattr(requests, 'get', lambda *a, **k: FakeResponse(200, [{'body': ''}] * 100))
    with pytest.raises(github.GitHubError, match='Too many'):
        github.find_issue('tok', 'o', 'r', 'row', 0)


# --------------------------------------------------------------- mentions

def test_an_issue_cannot_mention_anyone(repo_id, task_id, filed):
    make(repo_id, task_id).call('github_issue_create', {
        'title': 'Ask @alice', 'body': 'cc @bob, `@org/team`\n```\n@app.route\n```\nme@example.com'})
    [call] = filed
    assert call['title'] == 'Ask @\u200balice'
    assert call['body'].startswith(
        'cc @\u200bbob, `@\u200borg/team`\n```\n@\u200bapp.route\n```\nme@example.com')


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
        raise requests.ConnectTimeout('no route')

    monkeypatch.setattr(requests, 'post', down)
    with pytest.raises(github.GitHubError, match='unreachable'):
        github.open_issue('tok', 'o', 'r', title='T', body='B')


def test_a_connection_that_was_never_made_is_definite(monkeypatch):
    from urllib3.exceptions import MaxRetryError, NewConnectionError

    for error in (requests.ConnectTimeout('slow'), requests.ConnectionError(
            MaxRetryError(None, '/', NewConnectionError(None, 'refused')))):
        def down(*a, _e=error, **k):
            raise _e
        monkeypatch.setattr(requests, 'post', down)
        with pytest.raises(github.GitHubError) as caught:
            github.open_issue('tok', 'o', 'r', title='T', body='B')
        assert not isinstance(caught.value, github.GitHubUnconfirmed)


@pytest.mark.parametrize('response', [FakeResponse(502, None, 'bad gateway'), FakeResponse(201, {})])
def test_an_unclear_answer_is_unconfirmed(monkeypatch, response):
    monkeypatch.setattr(requests, 'post', lambda *a, **k: response)
    with pytest.raises(github.GitHubUnconfirmed):
        github.open_issue('tok', 'o', 'r', title='T', body='B')


def test_a_malformed_token_never_reaches_the_agent_or_the_log(repo_id, task_id, caplog):
    """`requests` quotes the whole header in its error. This one is the real
    library refusing to build the request, so nothing is sent."""
    settings = {**GH, 'github_token': 'ghp_SECRET\nrest'}
    _, result = make(repo_id, task_id, settings=settings).call(
        'github_issue_create', {'title': 'T', 'body': 'B'})
    assert result['ok'] is False and 'token' in result['text']
    assert 'SECRET' not in result['text'] and 'SECRET' not in caplog.text
    assert tasks.issue_rows(task_id) == []

"""Opening the pull request for a pushed agent branch, as the machine account.

The machine account is a collaborator on the repo but not on the `main`
ruleset's bypass list, so the PR is the only way its work reaches `main` —
merged by the owner. See docs/code-agent.md for the one-time setup.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

import requests
from urllib3.exceptions import NewConnectionError

logger = logging.getLogger(__name__)

API = 'https://api.github.com'
TIMEOUT = 30
FIND_PAGES = 3


class GitHubError(RuntimeError):
    pass


class GitHubUnconfirmed(GitHubError):
    """The request may have worked; only its answer was lost."""


def _unreachable(e: requests.RequestException) -> GitHubError:
    """The exception's own text never leaves here: for a malformed token,
    requests quotes the whole Authorization header, and this message reaches the
    agent and the logs. Its type is enough to diagnose with."""
    logger.warning('GitHub request failed: %s', type(e).__name__)
    if isinstance(e, ValueError):
        return GitHubError('GitHub is unreachable: the request could not be built. '
                           'Check the saved machine-account token')
    return GitHubError('GitHub is unreachable')


def headers(token: str | None) -> dict:
    """GitHub REST headers; no Authorization when there is no token, which is
    enough for reading a public repository (backend/github_prs/)."""
    out = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}
    if token:
        out['Authorization'] = f'Bearer {token}'
    return out


def open_pull_request(token: str, owner: str, repo: str, *, head: str, base: str,
                      title: str, body: str) -> str:
    """Open (or find the already-open) PR for `head` and return its URL."""
    url = f'{API}/repos/{owner}/{repo}/pulls'
    try:
        resp = requests.post(url, headers=headers(token), timeout=TIMEOUT, json={
            'title': title, 'head': head, 'base': base, 'body': body, 'draft': False,
        })
    except requests.RequestException as e:
        raise _unreachable(e) from None
    if resp.status_code == 201:
        return resp.json()['html_url']
    if resp.status_code == 422:
        # Most often "a pull request already exists" — a second push of the
        # same task. Return that one rather than failing the push.
        existing = requests.get(url, headers=headers(token), timeout=TIMEOUT,
                                params={'head': f'{owner}:{head}', 'state': 'open'})
        if existing.ok and existing.json():
            return existing.json()[0]['html_url']
    try:
        message = resp.json().get('message') or resp.text
    except ValueError:
        message = resp.text
    raise GitHubError(f'GitHub refused the pull request ({resp.status_code}): {message[:300]}')


def _never_sent(e: requests.RequestException) -> bool:
    """True when the request cannot have reached GitHub: no connection was made,
    or requests refused to build it. Anything else (a read timeout, a dropped
    connection) may have lost only the answer."""
    if isinstance(e, (requests.ConnectTimeout, ValueError)):
        return True
    reason = getattr(e.args[0], 'reason', None) if e.args else None
    return isinstance(reason, NewConnectionError)


def open_issue(token: str, owner: str, repo: str, *, title: str, body: str) -> tuple[int, str]:
    """File an issue and return (number, html_url). Unlike a PR there is no
    "already exists" to fall back to: GitHub accepts the same title twice, so
    the caller (lookups.Lookups) is what refuses a repeat.

    A plain GitHubError means no issue was created. GitHubUnconfirmed means one
    may have been: `find_issue` is how to tell."""
    try:
        resp = requests.post(f'{API}/repos/{owner}/{repo}/issues', headers=headers(token),
                             timeout=TIMEOUT, json={'title': title, 'body': body})
    except requests.RequestException as e:
        if _never_sent(e):
            raise _unreachable(e) from None
        logger.warning('GitHub did not answer an issue request: %s', type(e).__name__)
        raise GitHubUnconfirmed('GitHub did not answer, so the issue may or may not exist') from None
    if resp.status_code == 201:
        try:
            data = resp.json()
            return int(data['number']), str(data['html_url'])
        except (ValueError, KeyError, TypeError):
            raise GitHubUnconfirmed('GitHub created the issue but its answer was unreadable') from None
    if not 400 <= resp.status_code < 500 or resp.status_code == 408:
        raise GitHubUnconfirmed(f'GitHub answered {resp.status_code}, so the issue may or may not exist')
    try:
        message = resp.json().get('message') or resp.text
    except (ValueError, AttributeError):
        message = resp.text
    hint = (" — the machine account's token cannot open issues here: it needs `public_repo` "
            '(`repo` for a private repository), and issues must be enabled on the repository'
            if resp.status_code in (401, 403, 404) else '')
    raise GitHubError(f'GitHub refused the issue ({resp.status_code}): {message[:300]}{hint}')


def find_issue(token: str, owner: str, repo: str, issue_id: str, since: int) -> tuple[int, str] | None:
    """The issue whose body carries `issue_id`'s marker, or None when GitHub
    definitely has none. Reads the issue list rather than the search API, whose
    index lags behind by minutes. Raises GitHubError when it cannot tell."""
    marker = issue_marker(issue_id)
    after = datetime.fromtimestamp(since, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    for page in range(1, FIND_PAGES + 1):
        try:
            resp = requests.get(
                f'{API}/repos/{owner}/{repo}/issues', headers=headers(token), timeout=TIMEOUT,
                params={'state': 'all', 'since': after, 'sort': 'created', 'direction': 'desc',
                        'per_page': 100, 'page': page})
            rows = resp.json() if resp.status_code == 200 else None
        except requests.RequestException as e:
            raise _unreachable(e) from None
        except ValueError:
            rows = None
        if not isinstance(rows, list):
            raise GitHubError(f'GitHub could not list the issues ({resp.status_code})')
        for row in rows:
            if marker in (row.get('body') or ''):
                return int(row['number']), str(row['html_url'])
        if len(rows) < 100:
            return None
    raise GitHubError('Too many recent issues to check')


def issue_marker(issue_id: str) -> str:
    return f'<!-- lunaschal-issue:{issue_id} -->'


def issue_footer(task_id: str, issue_id: str) -> str:
    """Appended to every issue the agent files, so one is always recognisable
    as the agent's rather than the owner's. The hidden marker is how an issue
    whose answer was lost is found again (`find_issue`)."""
    return (f"\n\n---\n🤖 Filed by Lunaschal's local code agent from task `{task_id}`, "
            f'after a research conversation in the Code tab.\n{issue_marker(issue_id)}')


def without_mentions(text: str) -> str:
    """`text` with a zero-width space after each `@` that could notify someone.

    The agent reads web pages and repository files, so its words are not
    trusted to ping people from the machine account. Applied inside code too:
    telling code from prose means parsing Markdown exactly as GitHub does, and
    any difference would let a mention through. An email address has a letter
    before its `@`, which GitHub does not read as a mention, so it is left."""
    return re.sub(r'(?<![A-Za-z0-9])@(?=[A-Za-z0-9])', '@\u200b', text)


def pr_body(task: dict, thread: dict | None = None) -> str:
    """`thread` is tasks.question_thread: a task that began as a question keeps
    the question as its prompt, so the change asked for is stated separately."""
    tests = task.get('testExit')
    verdict = ('passed' if tests == 0 else f'failed (exit {tests})') if tests is not None \
        else 'not run'
    if thread and thread['planned']:
        intro = ['## Task', thread['request'] or '_The change the answer to the question below pointed to._',
                 '## Question', '\n\nThen:\n\n'.join(thread['questions']) or task.get('prompt') or '']
    else:
        intro = ['## Task', task.get('prompt') or '']
    parts = [
        *intro,
        '## Plan', task.get('plan') or '_none recorded_',
        '## Summary', task.get('summary') or '_none_',
        f'## Tests\nRun by Lunaschal after the agent finished: **{verdict}**.',
        f"---\n🤖 Written by Lunaschal's local code agent (`{task.get('harness')}`) "
        'and reviewed on the phone before pushing.',
    ]
    return '\n\n'.join(parts)

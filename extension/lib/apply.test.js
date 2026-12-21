import { describe, expect, it } from 'vitest';
import { createApplyHandlers } from './apply.js';

/** A fake Lunaschal: records every call and answers from a table. */
function fakeServer(routes) {
  const calls = [];
  const api = async (path, { method = 'GET', body } = {}) => {
    calls.push({ path, method, body });
    const route = Object.keys(routes).find(prefix => path.startsWith(prefix));
    if (!route) throw new Error(`unexpected ${path}`);
    return typeof routes[route] === 'function'
      ? routes[route](body)
      : routes[route];
  };
  return { api, calls };
}

function memory() {
  const map = new Map();
  return {
    get: async k => map.get(k),
    set: async (k, v) => void map.set(k, v),
  };
}

const DETAIL = {
  id: 'A1',
  title: 'Backend Engineer',
  company: 'Globex',
  status: 'ready',
  resumes: [
    { id: 'V-old', purgedAt: '2026-01-01' },
    { id: 'V1', purgedAt: null },
  ],
  recordedAnswers: [{}, {}],
};

describe('the shared application handlers', () => {
  it('matches a tab by URL, and keeps it on a later step the server cannot place', async () => {
    const server = fakeServer({
      '/api/jobs/applications/for-url?url=https%3A%2F%2Fboards.example%2F1%2Fpage-2':
        { application: null },
      '/api/jobs/applications/for-url': { application: { id: 'A1' } },
      '/api/jobs/applications/A1': DETAIL,
    });
    const { handlers } = createApplyHandlers({
      api: server.api,
      fetchResume: null,
      memory: memory(),
    });
    const first = await handlers.status({
      tabId: 7,
      url: 'https://boards.example/1',
    });
    expect(first.application).toMatchObject({
      id: 'A1',
      hasResume: true,
      recordedCount: 2,
    });
    for (let i = 0; i < 3; i += 1) {
      const next = await handlers.status({
        tabId: 7,
        url: 'https://boards.example/1/page-2',
      });
      expect(next.application.id).toBe('A1');
    }
    // Once per address, not once per message.
    expect(server.calls.filter(c => c.path.includes('for-url'))).toHaveLength(
      2
    );
  });

  it('a choice made by hand beats the URL match', async () => {
    const server = fakeServer({
      '/api/jobs/applications/A2': { ...DETAIL, id: 'A2' },
    });
    const apply = createApplyHandlers({
      api: server.api,
      fetchResume: null,
      memory: memory(),
    });
    await apply.handlers.chooseApplication({ tabId: 3, applicationId: 'A2' });
    expect(await apply.applicationForTab(3, 'https://anything')).toBe('A2');
    expect(server.calls).toHaveLength(0);
  });

  it('passes the facts mode through, and only when asked', async () => {
    const server = fakeServer({
      '/api/jobs/applications/A1/answers': { answers: [] },
    });
    const mem = memory();
    await mem.set('tab:1', 'A1');
    const { handlers } = createApplyHandlers({
      api: server.api,
      fetchResume: null,
      memory: mem,
    });
    await handlers.answerQuestions({
      tabId: 1,
      questions: [{ label: 'Email' }],
      mode: 'facts',
    });
    await handlers.answerQuestions({
      tabId: 1,
      questions: [{ label: 'Why us?' }],
    });
    expect(server.calls.map(c => c.body)).toEqual([
      { questions: [{ label: 'Email' }], mode: 'facts' },
      { questions: [{ label: 'Why us?' }] },
    ]);
  });

  it('refuses to answer for a tab with no application', async () => {
    const server = fakeServer({
      '/api/jobs/applications/for-url': { application: null },
    });
    const { handlers } = createApplyHandlers({
      api: server.api,
      fetchResume: null,
      memory: memory(),
    });
    await expect(
      handlers.answerQuestions({ tabId: 1, url: 'https://x', questions: [] })
    ).rejects.toThrow(/No application is linked/);
  });

  it('attaches the newest unpurged resume under the candidate’s name', async () => {
    const server = fakeServer({
      '/api/jobs/applications/A1': DETAIL,
      '/api/jobs/profile': { profile: { fullName: 'Ada Lovelace' } },
    });
    const fetched = [];
    const fetchResume = async (id, ext) => {
      fetched.push([id, ext]);
      return { base64: 'JVBERi0=', mimeType: 'application/pdf' };
    };
    const mem = memory();
    await mem.set('tab:1', 'A1');
    const { handlers } = createApplyHandlers({
      api: server.api,
      fetchResume,
      memory: mem,
    });
    const file = await handlers.resume({ tabId: 1 });
    expect(fetched).toEqual([['V1', 'pdf']]);
    expect(file).toEqual({
      name: 'Ada Lovelace Resume.pdf',
      base64: 'JVBERi0=',
      mimeType: 'application/pdf',
    });
  });
});

describe('which application a tab is', () => {
  it("keeps a match across one company's pages and looks again on another company's", async () => {
    const server = fakeServer({
      '/api/jobs/applications/for-url?url=https%3A%2F%2Fboards.greenhouse.io%2Facme':
        { application: { id: 'A1' } },
      '/api/jobs/applications/for-url?url=https%3A%2F%2Fboards.greenhouse.io%2Fglobex':
        { application: { id: 'G1' } },
    });
    const apply = createApplyHandlers({
      api: server.api,
      fetchResume: null,
      memory: memory(),
    });
    expect(
      await apply.applicationForTab(
        4,
        'https://boards.greenhouse.io/acme/jobs/1'
      )
    ).toBe('A1');
    expect(
      await apply.applicationForTab(
        4,
        'https://boards.greenhouse.io/acme/jobs/1/apply'
      )
    ).toBe('A1');
    expect(
      await apply.applicationForTab(
        4,
        'https://boards.greenhouse.io/globex/jobs/9'
      )
    ).toBe('G1');
    expect(server.calls).toHaveLength(3);
  });

  it("forgets a match on another company's page that the server cannot place", async () => {
    const server = fakeServer({
      '/api/jobs/applications/for-url?url=https%3A%2F%2Facme.wd5': {
        application: { id: 'A1' },
      },
      '/api/jobs/applications/for-url?url=https%3A%2F%2Fjobs.lever.co': {
        application: null,
      },
    });
    const apply = createApplyHandlers({
      api: server.api,
      fetchResume: null,
      memory: memory(),
    });
    expect(
      await apply.applicationForTab(
        5,
        'https://acme.wd5.myworkdayjobs.com/en-US/careers/job/1'
      )
    ).toBe('A1');
    expect(
      await apply.applicationForTab(5, 'https://jobs.lever.co/other/2')
    ).toBeNull();
  });

  it("a hand choice holds on that company's pages, not on another's", async () => {
    const server = fakeServer({
      '/api/jobs/applications/for-url': { application: null },
    });
    const apply = createApplyHandlers({
      api: server.api,
      fetchResume: null,
      memory: memory(),
    });
    await apply.handlers.chooseApplication({
      tabId: 6,
      applicationId: 'A2',
      url: 'https://careers.acme.com/apply/7',
    });
    expect(
      await apply.applicationForTab(
        6,
        'https://careers.acme.com/apply/7/step-2'
      )
    ).toBe('A2');
    expect(
      await apply.applicationForTab(6, 'https://jobs.lever.co/other/2')
    ).toBeNull();
  });
});

describe('two postings at one company', () => {
  const at = n => `https://boards.greenhouse.io/acme/jobs/${n}`;
  const forUrl = table => async path => {
    const url = new URL(path, 'https://x').searchParams.get('url');
    return { application: table[url] ? { id: table[url] } : null };
  };
  const tab = api =>
    createApplyHandlers({ api, fetchResume: null, memory: memory() });

  it('follows the tab from one to the other', async () => {
    const apply = tab(forUrl({ [at(1)]: 'A1', [at(2)]: 'A2' }));
    expect(await apply.applicationForTab(1, at(1))).toBe('A1');
    expect(await apply.applicationForTab(1, at(2))).toBe('A2');
  });

  it('does not file a posting it has no application for under the last one', async () => {
    const apply = tab(forUrl({ [at(1)]: 'A1' }));
    expect(await apply.applicationForTab(1, at(1))).toBe('A1');
    expect(await apply.applicationForTab(1, at(2))).toBeNull();
    expect(
      await apply.applicationForTab(1, 'https://boards.greenhouse.io/acme')
    ).toBe('A1');
  });

  it('a hand choice overrules the match on its own posting, not on the next', async () => {
    const apply = tab(
      forUrl({ [at(1)]: 'A1', [`${at(1)}?step=2`]: 'A1', [at(2)]: 'A2' })
    );
    await apply.handlers.chooseApplication({
      tabId: 1,
      applicationId: 'B',
      url: at(1),
    });
    expect(await apply.applicationForTab(1, at(1))).toBe('B');
    expect(await apply.applicationForTab(1, `${at(1)}?step=2`)).toBe('B');
    expect(await apply.applicationForTab(1, at(2))).toBe('A2');
  });
});

describe('postingId', () => {
  it.each([
    ['https://job-boards.eu.greenhouse.io/acme/jobs/12', '12'],
    ['https://boards.greenhouse.io/embed/job_app?for=acme&token=12', '12'],
    ['https://acme.com/careers?gh_jid=12', '12'],
    [
      'https://jobs.lever.co/acme/0a1b2c3d-1111-2222-3333-444455556666/apply',
      '0a1b2c3d-1111-2222-3333-444455556666',
    ],
    ['https://apply.workable.com/acme/j/AB12/apply/', 'ab12'],
    [
      'https://acme.wd5.myworkdayjobs.com/en-US/c/job/Toronto/Dev_R1/apply',
      'dev_r1',
    ],
    ['https://jobs.smartrecruiters.com/Acme/743999-dev', '743999'],
    ['https://acme.com/thanks', null],
    ['nope', null],
  ])('%s → %s', async (url, id) => {
    const { postingId } = await import('./apply.js');
    expect(postingId(url)).toBe(id);
  });
});

describe('applicationScope', () => {
  it('is the company path on a shared board and the host anywhere else', async () => {
    const { applicationScope } = await import('./apply.js');
    expect(applicationScope('https://boards.greenhouse.io/Acme/jobs/1')).toBe(
      'boards.greenhouse.io/acme'
    );
    expect(applicationScope('https://jobs.lever.co/acme/123/apply')).toBe(
      'jobs.lever.co/acme'
    );
    // SmartRecruiters' apply step leaves the company's path; a careers site
    // moves from /jobs to /apply. Both are still the same application.
    expect(applicationScope('https://jobs.smartrecruiters.com/Acme/123')).toBe(
      applicationScope(
        'https://jobs.smartrecruiters.com/oneclick-ui/company/Acme/123'
      )
    );
    expect(
      applicationScope('https://jobs.smartrecruiters.com/Globex/123')
    ).not.toBe(applicationScope('https://jobs.smartrecruiters.com/Acme/123'));
    expect(applicationScope('https://job-boards.eu.greenhouse.io/Acme/1')).toBe(
      'boards.eu.greenhouse.io/acme'
    );
    expect(applicationScope('https://careers.acme.com/jobs/1')).toBe(
      applicationScope('https://careers.acme.com/apply/1')
    );
    expect(applicationScope('not a url')).toBeNull();
  });
});

import { describe, expect, it } from 'vitest';
import { createApplyHandlers } from './apply.js';

/** A fake Lunaschal: records every call and answers from a table. */
function fakeServer(routes) {
  const calls = [];
  const api = async (path, { method = 'GET', body } = {}) => {
    calls.push({ path, method, body });
    const route = Object.keys(routes).find(prefix => path.startsWith(prefix));
    if (!route) throw new Error(`unexpected ${path}`);
    return typeof routes[route] === 'function' ? routes[route](body) : routes[route];
  };
  return { api, calls };
}

function memory() {
  const map = new Map();
  return { get: async k => map.get(k), set: async (k, v) => void map.set(k, v) };
}

const DETAIL = {
  id: 'A1',
  title: 'Backend Engineer',
  company: 'Globex',
  status: 'ready',
  resumes: [{ id: 'V-old', purgedAt: '2026-01-01' }, { id: 'V1', purgedAt: null }],
  recordedAnswers: [{}, {}],
};

describe('the shared application handlers', () => {
  it('matches a tab by URL once, then remembers it for the next page', async () => {
    const server = fakeServer({
      '/api/jobs/applications/for-url': { application: { id: 'A1' } },
      '/api/jobs/applications/A1': DETAIL,
    });
    const { handlers } = createApplyHandlers({ api: server.api, fetchResume: null, memory: memory() });
    const first = await handlers.status({ tabId: 7, url: 'https://boards.example/1' });
    expect(first.application).toMatchObject({ id: 'A1', hasResume: true, recordedCount: 2 });
    await handlers.status({ tabId: 7, url: 'https://boards.example/1/page-2' });
    expect(server.calls.filter(c => c.path.includes('for-url'))).toHaveLength(1);
  });

  it('a choice made by hand beats the URL match', async () => {
    const server = fakeServer({ '/api/jobs/applications/A2': { ...DETAIL, id: 'A2' } });
    const apply = createApplyHandlers({ api: server.api, fetchResume: null, memory: memory() });
    await apply.handlers.chooseApplication({ tabId: 3, applicationId: 'A2' });
    expect(await apply.applicationForTab(3, 'https://anything')).toBe('A2');
    expect(server.calls).toHaveLength(0);
  });

  it('passes the facts mode through, and only when asked', async () => {
    const server = fakeServer({ '/api/jobs/applications/A1/answers': { answers: [] } });
    const mem = memory();
    await mem.set('tab:1', 'A1');
    const { handlers } = createApplyHandlers({ api: server.api, fetchResume: null, memory: mem });
    await handlers.answerQuestions({ tabId: 1, questions: [{ label: 'Email' }], mode: 'facts' });
    await handlers.answerQuestions({ tabId: 1, questions: [{ label: 'Why us?' }] });
    expect(server.calls.map(c => c.body)).toEqual([
      { questions: [{ label: 'Email' }], mode: 'facts' },
      { questions: [{ label: 'Why us?' }] },
    ]);
  });

  it('refuses to answer for a tab with no application', async () => {
    const server = fakeServer({ '/api/jobs/applications/for-url': { application: null } });
    const { handlers } = createApplyHandlers({ api: server.api, fetchResume: null, memory: memory() });
    await expect(handlers.answerQuestions({ tabId: 1, url: 'https://x', questions: [] })).rejects.toThrow(
      /No application is linked/
    );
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
    const { handlers } = createApplyHandlers({ api: server.api, fetchResume, memory: mem });
    const file = await handlers.resume({ tabId: 1 });
    expect(fetched).toEqual([['V1', 'pdf']]);
    expect(file).toEqual({ name: 'Ada Lovelace Resume.pdf', base64: 'JVBERi0=', mimeType: 'application/pdf' });
  });
});

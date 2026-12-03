import { expect, it, vi } from 'vitest';
import { createRunner, fetchBatch, isApiUrl, originPattern } from './canon.js';

const API = 'https://saltroads.fandom.com/api.php?action=query&meta=siteinfo';

const reply = (status, body, { json = true } = {}) => ({
  status,
  ok: status >= 200 && status < 300,
  text: async () => (json ? JSON.stringify(body) : body),
});

it.each([
  [API, true],
  ['https://saltroads.fandom.com/de/api.php?x=1', true],
  ['http://saltroads.fandom.com/api.php', false],
  ['https://saltroads.fandom.com/wiki/Main_Page', false],
  ['https://user:pw@saltroads.fandom.com/api.php', false],
  ['not a url', false],
])('isApiUrl(%s) is %s', (url, ok) => {
  expect(isApiUrl(url)).toBe(ok);
});

it('names the wiki origin for a permission request', () => {
  expect(originPattern(API)).toBe('https://saltroads.fandom.com/*');
});

it('fetches with the browser session and returns the JSON', async () => {
  const fetchImpl = vi.fn(async () => reply(200, { query: { general: {} } }));
  expect(await fetchBatch(fetchImpl, API)).toEqual({
    outcome: 'ok',
    body: { query: { general: {} } },
  });
  expect(fetchImpl.mock.calls[0][1].credentials).toBe('include');
});

it.each([403, 429, 503])('treats HTTP %i as blocked', async status => {
  const result = await fetchBatch(async () => reply(status, ''), API);
  expect(result.outcome).toBe('blocked');
  expect(result.message).toContain(String(status));
});

it('treats an HTML challenge page as blocked', async () => {
  const result = await fetchBatch(
    async () =>
      reply(200, '<html>Checking your browser</html>', { json: false }),
    API
  );
  expect(result.outcome).toBe('blocked');
});

it('treats a 404 as an error', async () => {
  expect((await fetchBatch(async () => reply(404, {}), API)).outcome).toBe(
    'error'
  );
});

function harness({
  job,
  fetchReply = reply(200, { query: {} }),
  access = true,
}) {
  const sent = [];
  const send = vi.fn(async (type, payload) => {
    sent.push([type, payload]);
    return type === 'canonPoll' ? { ok: true, job } : { ok: true };
  });
  const state = { clientId: 'client-0123456789abcdef' };
  const runner = createRunner({
    send,
    state,
    fetchImpl: async () => fetchReply,
    hasAccess: async () => access,
  });
  return { runner, sent, state };
}

const JOB = {
  sourceId: 's1',
  token: 't1',
  url: API,
  phase: 'siteinfo',
  delayMs: 750,
};

it('posts each batch back with its token and paces by delayMs', async () => {
  const { runner, sent } = harness({ job: JOB });
  const step = await runner.tick();
  expect(step.wait).toBe(750);
  expect(sent[1]).toEqual([
    'canonResult',
    {
      clientId: 'client-0123456789abcdef',
      sourceId: 's1',
      result: { token: 't1', outcome: 'ok', body: { query: {} } },
    },
  ]);
});

it('idles when there is nothing to crawl', async () => {
  const { runner, sent } = harness({ job: null });
  expect((await runner.tick()).wait).toBe(5000);
  expect(sent).toHaveLength(1);
});

it('asks for access rather than fetching without it', async () => {
  const { runner, sent } = harness({ job: JOB, access: false });
  const step = await runner.tick();
  expect(step.needsAccess).toBe('https://saltroads.fandom.com/*');
  expect(sent).toHaveLength(1);
});

it('holds a blocked request until Retry', async () => {
  const { runner, sent } = harness({ job: JOB, fetchReply: reply(403, '') });
  expect((await runner.tick()).blocked).toContain('403');
  expect(sent.filter(([t]) => t === 'canonResult')).toHaveLength(1);
  await runner.tick();
  expect(sent.filter(([t]) => t === 'canonResult')).toHaveLength(1);
  runner.retry();
  await runner.tick();
  expect(sent.filter(([t]) => t === 'canonResult')).toHaveLength(2);
});

it('refuses to fetch a URL that is not a wiki API', async () => {
  const { runner, sent } = harness({
    job: { ...JOB, url: 'https://evil.example/x' },
  });
  await runner.tick();
  expect(sent[1][1].result.outcome).toBe('error');
});

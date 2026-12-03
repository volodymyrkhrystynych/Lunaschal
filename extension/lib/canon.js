// A Fandom wiki crawled for the Writing tab's canon, through this browser.
//
// Fandom refuses the server (HTTP 403) but not a person's browser. Lunaschal
// keeps the crawl (backend/writing/canon_browser.py): the Canon control tab
// polls for the next MediaWiki API request, fetches it here — with this
// browser's cookies, and through the host permission the user granted, which
// is what lets an extension page read a cross-origin response — and posts the
// JSON back. The server builds every URL; this side only checks it is an
// https `api.php` before fetching it.

const BLOCK_STATUSES = new Set([401, 403, 429, 503]);
const IDLE_MS = 5000;

/** Pure: the only URLs the crawl will fetch. */
export function isApiUrl(url) {
  try {
    const u = new URL(url);
    return (
      u.protocol === 'https:' &&
      /\/api\.php$/.test(u.pathname) &&
      !u.username &&
      !u.password
    );
  } catch {
    return false;
  }
}

/** The origin pattern a permission request names for this URL. */
export function originPattern(url) {
  return `${new URL(url).origin}/*`;
}

/**
 * Fetch one batch. Never throws: a 403, a rate limit, or an HTML challenge
 * page in place of JSON is `blocked` (the user clears it in a tab, then
 * retries); anything else that is not JSON is an `error`.
 */
export async function fetchBatch(fetchImpl, url) {
  let response;
  try {
    response = await fetchImpl(url, {
      credentials: 'include',
      headers: { Accept: 'application/json' },
    });
  } catch (error) {
    return {
      outcome: 'blocked',
      message: `Could not reach the wiki: ${error.message}`,
    };
  }
  if (BLOCK_STATUSES.has(response.status))
    return {
      outcome: 'blocked',
      message: `The wiki answered HTTP ${response.status}. Open it in a tab, clear any check, then Retry.`,
    };
  const text = await response.text();
  if (!response.ok)
    return {
      outcome: 'error',
      message: `The wiki answered HTTP ${response.status}.`,
    };
  try {
    return { outcome: 'ok', body: JSON.parse(text) };
  } catch {
    // A challenge page arrives as a 200 of HTML.
    return {
      outcome: 'blocked',
      message:
        'The wiki sent a web page instead of data — probably a bot check. Open it in a tab, then Retry.',
    };
  }
}

export function createRunner({
  send,
  fetchImpl = (...args) => fetch(...args),
  hasAccess = async () => true,
  state,
  onJob = () => {},
}) {
  let busy = false;

  /**
   * One step. Returns { wait } — how long to sleep before the next — plus
   * what happened, for the page to show.
   */
  async function tick() {
    if (busy) return { wait: IDLE_MS, busy: true };
    busy = true;
    try {
      const reply = await send('canonPoll', { clientId: state.clientId });
      const job = reply.job;
      if (!job) {
        state.blocked = null;
        return { wait: IDLE_MS, reply };
      }
      onJob(job);
      if (state.blocked && state.blocked === job.token)
        return { wait: IDLE_MS, reply, blocked: job.blocked };
      if (!isApiUrl(job.url)) {
        await send('canonResult', {
          clientId: state.clientId,
          sourceId: job.sourceId,
          result: {
            token: job.token,
            outcome: 'error',
            message: 'Not a wiki API link.',
          },
        });
        return { wait: IDLE_MS, reply };
      }
      if (!(await hasAccess(job.url)))
        return { wait: IDLE_MS, reply, needsAccess: originPattern(job.url) };
      const result = await fetchBatch(fetchImpl, job.url);
      const saved = await send('canonResult', {
        clientId: state.clientId,
        sourceId: job.sourceId,
        result: { token: job.token, ...result },
      });
      if (result.outcome === 'blocked') {
        // Hold this request until the user presses Retry; the server hands
        // the same one out again, so nothing is skipped.
        state.blocked = job.token;
        return { wait: IDLE_MS, reply, blocked: result.message };
      }
      state.blocked = null;
      return { wait: job.delayMs ?? 1000, reply, saved };
    } finally {
      busy = false;
    }
  }

  return {
    tick,
    retry() {
      state.blocked = null;
    },
  };
}

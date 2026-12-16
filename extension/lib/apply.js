/**
 * The job-application messages, shared by the desktop service worker
 * (`background.js`) and Safari on iOS (`apple/Safari/Resources/background.js`).
 *
 * The two differ only in how they reach Lunaschal — a `fetch` with the
 * options page's address and password on the desktop, the app's own sign-in
 * through native messaging on the phone — so that is all each supplies:
 *
 * - `api(path, { method, body })` → the parsed JSON, throwing with the server's
 *   own message on an error.
 * - `fetchResume(versionId, ext)` → `{ base64, mimeType }`.
 * - `memory` → `{ get(key), set(key, value) }`, where the application chosen
 *   for a tab is kept so it survives the next page of a multi-step form.
 *
 * No `chrome.*` in here, so it can be tested with fakes.
 */
import { downloadFilename } from './filename.js';

const tabKey = tabId => `tab:${tabId}`;

// Job boards that host many employers, each under its own first path segment
// for the whole application (`boards.greenhouse.io/acme/jobs/1/…`). Anywhere
// else the host is the company: a careers site, or a Workday tenant.
const SHARED_BOARDS = new Set([
  'boards.greenhouse.io',
  'boards.eu.greenhouse.io',
  'jobs.lever.co',
  'jobs.eu.lever.co',
  'jobs.ashbyhq.com',
  'apply.workable.com',
  'jobs.smartrecruiters.com',
]);

function parse(url) {
  try {
    const { host, pathname, searchParams } = new URL(url);
    return {
      // Greenhouse serves the same boards at both of these.
      host: host.toLowerCase().replace(/^job-boards\./, 'boards.'),
      parts: pathname.split('/').filter(Boolean),
      pathname,
      searchParams,
    };
  } catch {
    return null;
  }
}

/**
 * The part of a URL one company's applications stay inside: the host, plus
 * the company's path segment on a shared board.
 */
export function applicationScope(url) {
  const at = parse(url);
  if (!at) return null;
  if (!SHARED_BOARDS.has(at.host)) return at.host;
  let company = at.parts[0] || '';
  // SmartRecruiters' apply step: /oneclick-ui/company/<company>/…
  if (company === 'oneclick-ui') company = at.parts[2] || '';
  // Greenhouse's embedded form: /embed/job_app?for=<company>
  if (company === 'embed') company = at.searchParams.get('for') || '';
  return `${at.host}/${company.toLowerCase()}`;
}

/**
 * Which of a company's postings a URL names, or null where it does not say
 * (a later step, a thank-you page, a careers site of unknown shape).
 */
export function postingId(url) {
  const at = parse(url);
  if (!at) return null;
  const query =
    at.searchParams.get('gh_jid') ||
    (at.parts[0] === 'embed' && at.searchParams.get('token'));
  if (query) return query;
  const patterns = [
    /\/jobs\/(\d+)/, // Greenhouse, iCIMS
    /\/j\/([^/]+)/, // Workable
    /\/job\/(?:.*\/)?([^/]+_[^/]+)/, // Workday
    /\/careers\/(\d+)/, // BambooHR
    /^\/[^/]+\/([0-9a-f]{8}-[0-9a-f-]{27})/i, // Lever, Ashby
    /^\/[^/]+\/(\d{6,})/, // SmartRecruiters
  ];
  for (const pattern of patterns) {
    const found = pattern.exec(at.pathname);
    if (found) return found[1].toLowerCase();
  }
  return null;
}

/** Whether `url` can still be the application linked while on `from`. */
function sameApplication(from, url) {
  if (applicationScope(from) !== applicationScope(url)) return false;
  const [a, b] = [postingId(from), postingId(url)];
  return !a || !b || a === b;
}

export function createApplyHandlers({ api, fetchResume, memory }) {
  async function matchOnServer(url) {
    const found = await api(
      `/api/jobs/applications/for-url?url=${encodeURIComponent(url)}`
    );
    return found?.application?.id || null;
  }

  /**
   * `url` is where the link was made; without one it holds on any page.
   * `over` is what the server said that page was when a person said otherwise.
   */
  async function rememberApplication(
    tabId,
    applicationId,
    url = null,
    over = null
  ) {
    await memory.set(tabKey(tabId), {
      id: applicationId,
      url,
      over,
      checked: url,
    });
  }

  /**
   * Which application this tab is; answers get filed under whatever this says.
   *
   * The server is asked about every new address, and a match there wins: the
   * same tab goes from one posting to the next, often at the same company.
   * Only an address it cannot place (the later steps of a form) falls back to
   * what the tab was before, and then only while nothing says it has moved to
   * another posting. The one match that loses is the one a person has already
   * overruled by choosing by hand.
   */
  async function applicationForTab(tabId, url) {
    const stored = await memory.get(tabKey(tabId));
    const known = typeof stored === 'string' ? { id: stored } : stored;
    if (known?.id && (!known.url || !url || known.checked === url))
      return known.id;
    if (!url) return null;
    const matched = await matchOnServer(url);
    const holds = Boolean(known?.id) && sameApplication(known.url, url);
    if (matched && !(holds && matched === known.over)) {
      await rememberApplication(tabId, matched, url);
      return matched;
    }
    if (!holds) return null;
    await memory.set(tabKey(tabId), { ...known, checked: url });
    return known.id;
  }

  async function requireApplication(tabId, url) {
    const applicationId = await applicationForTab(tabId, url);
    if (!applicationId) {
      throw new Error(
        'No application is linked to this tab. Choose one in the bar or the Lunaschal menu first.'
      );
    }
    return applicationId;
  }

  async function resumeFile(applicationId, ext = 'pdf') {
    const detail = await api(`/api/jobs/applications/${applicationId}`);
    const version = (detail.resumes || []).find(r => !r.purgedAt);
    if (!version)
      throw new Error('No resume has been generated for this application yet.');
    const file = await fetchResume(version.id, ext);
    const profile = await api('/api/jobs/profile');
    return {
      name: downloadFilename(profile?.profile?.fullName || '', ext),
      ...file,
    };
  }

  const handlers = {
    async status({ tabId, url }) {
      const applicationId = await applicationForTab(tabId, url);
      if (!applicationId) return { application: null };
      const detail = await api(`/api/jobs/applications/${applicationId}`);
      return {
        application: {
          id: detail.id,
          title: detail.title,
          company: detail.company,
          status: detail.status,
          hasResume: (detail.resumes || []).some(r => !r.purgedAt),
          recordedCount: (detail.recordedAnswers || []).length,
        },
      };
    },

    /** Applications with a resume waiting — what the popup offers to pick from. */
    async readyApplications() {
      return { applications: await api('/api/jobs/applications?status=ready') };
    },

    async chooseApplication({ tabId, applicationId, url }) {
      const over = url ? await matchOnServer(url).catch(() => null) : null;
      await rememberApplication(tabId, applicationId, url, over);
      return { ok: true };
    },

    /** `mode: 'facts'` is "Fill visible": profile and saved answers only, no model. */
    async answerQuestions({ tabId, url, questions, mode }) {
      const applicationId = await requireApplication(tabId, url);
      const result = await api(
        `/api/jobs/applications/${applicationId}/answers`,
        {
          method: 'POST',
          body: mode ? { questions, mode } : { questions },
        }
      );
      return { applicationId, answers: result.answers || [] };
    },

    async recordAnswers({ tabId, url, answers }) {
      const applicationId = await applicationForTab(tabId, url);
      if (!applicationId) return { written: 0 };
      const result = await api(
        `/api/jobs/applications/${applicationId}/recorded-answers`,
        {
          method: 'POST',
          body: { answers },
        }
      );
      return { written: result.written };
    },

    async resume({ tabId, url, ext }) {
      return resumeFile(await requireApplication(tabId, url), ext || 'pdf');
    },
  };

  return { handlers, applicationForTab, rememberApplication, tabKey };
}

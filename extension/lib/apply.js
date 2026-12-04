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

export function createApplyHandlers({ api, fetchResume, memory }) {
  async function rememberApplication(tabId, applicationId) {
    await memory.set(tabKey(tabId), applicationId);
  }

  /**
   * Which application this tab is. A choice made by hand in the popup wins;
   * otherwise the server matches the URL, strictly — `urlmatch.py` returns
   * nothing rather than a guess, since answers get filed under whatever this
   * says.
   */
  async function applicationForTab(tabId, url) {
    const remembered = await memory.get(tabKey(tabId));
    if (remembered) return remembered;
    if (!url) return null;
    const found = await api(`/api/jobs/applications/for-url?url=${encodeURIComponent(url)}`);
    const id = found?.application?.id || null;
    if (id) await rememberApplication(tabId, id);
    return id;
  }

  async function requireApplication(tabId, url) {
    const applicationId = await applicationForTab(tabId, url);
    if (!applicationId) {
      throw new Error('No application is linked to this tab. Pick one from the Lunaschal menu.');
    }
    return applicationId;
  }

  async function resumeFile(applicationId, ext = 'pdf') {
    const detail = await api(`/api/jobs/applications/${applicationId}`);
    const version = (detail.resumes || []).find(r => !r.purgedAt);
    if (!version) throw new Error('No resume has been generated for this application yet.');
    const file = await fetchResume(version.id, ext);
    const profile = await api('/api/jobs/profile');
    return { name: downloadFilename(profile?.profile?.fullName || '', ext), ...file };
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

    async chooseApplication({ tabId, applicationId }) {
      await rememberApplication(tabId, applicationId);
      return { ok: true };
    },

    /** `mode: 'facts'` is "Fill visible": profile and saved answers only, no model. */
    async answerQuestions({ tabId, url, questions, mode }) {
      const applicationId = await requireApplication(tabId, url);
      const result = await api(`/api/jobs/applications/${applicationId}/answers`, {
        method: 'POST',
        body: mode ? { questions, mode } : { questions },
      });
      return { applicationId, answers: result.answers || [] };
    },

    async recordAnswers({ tabId, url, answers }) {
      const applicationId = await applicationForTab(tabId, url);
      if (!applicationId) return { written: 0 };
      const result = await api(`/api/jobs/applications/${applicationId}/recorded-answers`, {
        method: 'POST',
        body: { answers },
      });
      return { written: result.written };
    },

    async resume({ tabId, url, ext }) {
      return resumeFile(await requireApplication(tabId, url), ext || 'pdf');
    },
  };

  return { handlers, applicationForTab, rememberApplication, tabKey };
}

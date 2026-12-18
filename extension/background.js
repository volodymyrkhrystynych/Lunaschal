/**
 * The service worker: everything that talks to Lunaschal, and nothing that
 * touches a page.
 *
 * **All backend traffic goes through here.** Content scripts have been subject
 * to CORS since Chrome 85 and Flask sends no CORS headers, so a fetch issued
 * from the page would be blocked; a service-worker fetch covered by
 * `host_permissions` is exempt. The content script therefore owns no URLs and
 * no credentials — it asks over `chrome.runtime.sendMessage` and gets data.
 *
 * Auth is usually a non-event: `backend/auth.py`'s `is_localhost` lets a
 * connection from this machine skip the middleware, so `http://localhost:5000`
 * needs nothing. The password is only for a backend on another machine, or one
 * run with `LUNASCHAL_LOCAL_BYPASS=0`.
 */
import { downloadFilename } from './lib/filename.js';

const DEFAULT_BASE_URL = 'http://localhost:5000';

async function settings() {
  const stored = await chrome.storage.local.get(['baseUrl', 'password']);
  return {
    baseUrl: (stored.baseUrl || DEFAULT_BASE_URL).replace(/\/+$/, ''),
    password: stored.password || '',
  };
}

async function authHeaders() {
  const { password } = await settings();
  return password ? { 'X-Lunaschal-Password': password } : {};
}

/** One JSON call to the backend. Throws with the server's own message. */
async function api(path, { method = 'GET', body } = {}) {
  const { baseUrl } = await settings();
  let response;
  try {
    response = await fetch(`${baseUrl}${path}`, {
      method,
      headers: { 'Content-Type': 'application/json', ...(await authHeaders()) },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    // Distinguished from an HTTP error because the fix is different: the
    // server is not running, or the options page points somewhere wrong.
    throw new Error(`Could not reach Lunaschal at ${baseUrl}. Is it running?`);
  }

  const text = await response.text();
  let parsed = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = null;
  }
  if (!response.ok) {
    const error = new Error(
      parsed?.error || `Lunaschal returned ${response.status}.`
    );
    error.status = response.status;
    throw error;
  }
  return parsed;
}

// --------------------------------------------------------------------------
// Which application belongs to a tab
// --------------------------------------------------------------------------
//
// Remembered per tab in session storage rather than recomputed: the user may
// have overridden the URL match by hand in the popup, and that choice has to
// survive navigating to the next page of a multi-step form.

const tabKey = tabId => `tab:${tabId}`;

async function rememberApplication(tabId, applicationId) {
  await chrome.storage.session.set({ [tabKey(tabId)]: applicationId });
}

async function applicationForTab(tabId, url) {
  const stored = await chrome.storage.session.get(tabKey(tabId));
  const remembered = stored[tabKey(tabId)];
  if (remembered) return remembered;

  if (!url) return null;
  const found = await api(
    `/api/jobs/applications/for-url?url=${encodeURIComponent(url)}`
  );
  const id = found?.application?.id || null;
  if (id) await rememberApplication(tabId, id);
  return id;
}

chrome.tabs.onRemoved.addListener(tabId => {
  chrome.storage.session.remove(tabKey(tabId));
});

// --------------------------------------------------------------------------
// Context menu
// --------------------------------------------------------------------------

const MENU = {
  answer: 'lunaschal-answer',
  fill: 'lunaschal-fill',
  resume: 'lunaschal-resume',
};

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.removeAll(() => {
    chrome.contextMenus.create({
      id: MENU.answer,
      title: 'Answer this with Lunaschal',
      contexts: ['editable'],
    });
    chrome.contextMenus.create({
      id: MENU.fill,
      title: 'Fill this form from my profile',
      contexts: ['page', 'editable'],
    });
    chrome.contextMenus.create({
      id: MENU.resume,
      title: 'Attach my tailored resume',
      contexts: ['page', 'editable'],
    });
  });
});

/**
 * Make sure the content script is running in `tabId`.
 *
 * Injected on demand rather than declared in the manifest, so the extension
 * needs no host permission for the sites it works on — a context-menu or
 * toolbar click grants `activeTab` for that tab, and that is enough. It is
 * also what lets it work on a Greenhouse board embedded in a company's own
 * domain, which no fixed match-pattern list could cover.
 */
async function ensureContentScript(tabId) {
  try {
    await chrome.tabs.sendMessage(tabId, { type: 'ping' });
    return;
  } catch {
    // Not there yet — fall through and inject.
  }
  await chrome.scripting.insertCSS({
    target: { tabId },
    files: ['content.css'],
  });
  await chrome.scripting.executeScript({
    target: { tabId },
    files: ['content.js'],
  });
}

chrome.contextMenus.onClicked.addListener(async (info, tab) => {
  if (!tab?.id) return;
  const action = {
    [MENU.answer]: 'answerFocused',
    [MENU.fill]: 'fillForm',
    [MENU.resume]: 'attachResume',
  }[info.menuItemId];
  if (!action) return;

  try {
    await ensureContentScript(tab.id);
    await chrome.tabs.sendMessage(tab.id, { type: action });
  } catch (error) {
    console.error('Lunaschal:', error);
  }
});

// --------------------------------------------------------------------------
// Fetching the resume as bytes
// --------------------------------------------------------------------------

/** Blobs do not survive `chrome.runtime.sendMessage`, so bytes cross as base64. */
function toBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  const CHUNK = 0x8000; // apply() has an argument-count ceiling
  for (let i = 0; i < bytes.length; i += CHUNK) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK));
  }
  return btoa(binary);
}

const MIME = {
  pdf: 'application/pdf',
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
};

async function resumeFile(applicationId, ext = 'pdf') {
  const detail = await api(`/api/jobs/applications/${applicationId}`);
  const version = (detail.resumes || []).find(r => !r.purgedAt);
  if (!version) {
    throw new Error('No resume has been generated for this application yet.');
  }

  const { baseUrl } = await settings();
  const response = await fetch(
    `${baseUrl}/api/jobs/resumes/${version.id}/download.${ext}`,
    { headers: await authHeaders() }
  );
  if (!response.ok) {
    throw new Error(
      ext === 'pdf'
        ? 'That resume has no rendered PDF. Is WeasyPrint installed?'
        : `Could not download the resume (${response.status}).`
    );
  }

  const profile = await api('/api/jobs/profile');
  return {
    name: downloadFilename(profile?.profile?.fullName || '', ext),
    mimeType: MIME[ext],
    base64: toBase64(await response.arrayBuffer()),
  };
}

function base64Blob(data, type) {
  const binary = atob(data);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type });
}

// --------------------------------------------------------------------------
// Message router
// --------------------------------------------------------------------------

const handlers = {
  async ffnConnect({ clientId }) {
    return api('/api/fanfic/browser/connect', {
      method: 'POST',
      body: { clientId },
    });
  },
  async ffnPoll({ clientId }) {
    return api('/api/fanfic/browser/poll', {
      method: 'POST',
      body: { clientId },
    });
  },
  async ffnDisconnect({ clientId }) {
    return api('/api/fanfic/browser/disconnect', {
      method: 'POST',
      body: { clientId },
    });
  },
  async ffnResult({ requestId, clientId, result }) {
    return api(`/api/fanfic/browser/${encodeURIComponent(requestId)}/result`, {
      method: 'POST',
      body: { ...result, clientId },
    });
  },
  async ffnRetry({ requestId, clientId }) {
    return api(`/api/fanfic/browser/${encodeURIComponent(requestId)}/retry`, {
      method: 'POST',
      body: { clientId },
    });
  },
  async ffnResume() {
    return api('/api/fanfic/site-limit/resume', { method: 'POST' });
  },

  // Canon wikis crawled for the Writing tab (canon.html, lib/canon.js).
  async canonConnect({ clientId }) {
    return api('/api/writing/canon/browser/connect', {
      method: 'POST',
      body: { clientId },
    });
  },
  async canonPoll({ clientId }) {
    return api('/api/writing/canon/browser/poll', {
      method: 'POST',
      body: { clientId },
    });
  },
  async canonDisconnect({ clientId }) {
    return api('/api/writing/canon/browser/disconnect', {
      method: 'POST',
      body: { clientId },
    });
  },
  async canonResult({ clientId, sourceId, result }) {
    return api(
      `/api/writing/canon/browser/${encodeURIComponent(sourceId)}/result`,
      { method: 'POST', body: { ...result, clientId } }
    );
  },

  // Journal links printed to PDF (archive.html, lib/archive.js).
  async archiveConnect({ clientId }) {
    return api('/api/journal/web-archive/connect', {
      method: 'POST',
      body: { clientId },
    });
  },
  async archivePoll({ clientId }) {
    return api('/api/journal/web-archive/poll', {
      method: 'POST',
      body: { clientId },
    });
  },
  async archiveDisconnect({ clientId }) {
    return api('/api/journal/web-archive/disconnect', {
      method: 'POST',
      body: { clientId },
    });
  },
  async archiveResult({ clientId, attachmentId, result }) {
    const { baseUrl } = await settings();
    const form = new FormData();
    form.append(
      'meta',
      JSON.stringify({
        clientId,
        outcome: result.outcome,
        title: result.title,
        finalUrl: result.finalUrl,
        message: result.message,
      })
    );
    if (result.pdf)
      form.append('pdf', base64Blob(result.pdf, 'application/pdf'), 'page.pdf');
    if (result.poster)
      form.append(
        'poster',
        base64Blob(result.poster, 'image/jpeg'),
        'poster.jpg'
      );
    const response = await fetch(
      `${baseUrl}/api/journal/web-archive/${encodeURIComponent(attachmentId)}/result`,
      { method: 'POST', headers: await authHeaders(), body: form }
    );
    const parsed = await response.json().catch(() => null);
    if (!response.ok) {
      const error = new Error(
        parsed?.error || `Lunaschal returned ${response.status}.`
      );
      error.status = response.status;
      throw error;
    }
    return { attachment: parsed };
  },
  // YouTube watch history (youtube.html, lib/ytHistory.js).
  async ytHistoryStatus() {
    return api('/api/youtube-history/status');
  },
  async ytHistoryIngest({ items }) {
    return api('/api/youtube-history/ingest', {
      method: 'POST',
      body: { items },
    });
  },
  async ping() {
    return { ok: true };
  },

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
    const applications = await api('/api/jobs/applications?status=ready');
    return { applications };
  },

  async chooseApplication({ tabId, applicationId }) {
    await rememberApplication(tabId, applicationId);
    return { ok: true };
  },

  async answerQuestions({ tabId, url, questions }) {
    const applicationId = await applicationForTab(tabId, url);
    if (!applicationId) {
      throw new Error(
        'No application is linked to this tab. Pick one from the Lunaschal popup.'
      );
    }
    const result = await api(
      `/api/jobs/applications/${applicationId}/answers`,
      { method: 'POST', body: { questions } }
    );
    return { applicationId, answers: result.answers || [] };
  },

  async recordAnswers({ tabId, url, answers }) {
    const applicationId = await applicationForTab(tabId, url);
    if (!applicationId) return { written: 0 };
    const result = await api(
      `/api/jobs/applications/${applicationId}/recorded-answers`,
      { method: 'POST', body: { answers } }
    );
    return { written: result.written };
  },

  async recordFillRun({ tabId, windowId, url, pageTitle, fields }) {
    const applicationId = await applicationForTab(tabId, url);
    if (!applicationId) return { recorded: false };
    let screenshotBase64 = '';
    try {
      const dataUrl = await chrome.tabs.captureVisibleTab(windowId, {
        format: 'png',
      });
      screenshotBase64 = dataUrl.split(',', 2)[1] || '';
    } catch {
      // The page-state record is still valuable when capture permission has
      // expired or the tab is no longer visible.
    }
    const result = await api(
      `/api/jobs/applications/${applicationId}/fill-runs`,
      {
        method: 'POST',
        body: { pageUrl: url, pageTitle, fields, screenshotBase64 },
      }
    );
    return { recorded: true, runId: result.id, screenshot: result.screenshot };
  },

  async resume({ tabId, url, ext }) {
    const applicationId = await applicationForTab(tabId, url);
    if (!applicationId) {
      throw new Error(
        'No application is linked to this tab. Pick one from the Lunaschal popup.'
      );
    }
    return resumeFile(applicationId, ext || 'pdf');
  },

  /** Dictation, through the same local Whisper/Parakeet the rest of the app
   * uses — deliberately not the Web Speech API, which would ship audio to
   * Google from an otherwise entirely local product. */
  async transcribe({ base64, mimeType }) {
    const { baseUrl } = await settings();
    const binary = atob(base64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);

    const form = new FormData();
    form.append(
      'audio',
      new Blob([bytes], { type: mimeType }),
      'dictation.webm'
    );
    form.append('source', 'extension');

    const response = await fetch(`${baseUrl}/api/transcribe`, {
      method: 'POST',
      headers: await authHeaders(),
      body: form,
    });
    const parsed = await response.json().catch(() => null);
    if (!response.ok) {
      throw new Error(parsed?.error || 'Transcription failed.');
    }
    return { text: parsed?.text || '' };
  },
};

chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  // Only our control page can claim pages or submit HTML. A content script
  // injected into a job site must not be able to drive the FF.net queue.
  if (
    message?.type?.startsWith('ffn') &&
    sender.url !== chrome.runtime.getURL('ffn.html')
  ) {
    sendResponse({ ok: false, error: 'Open the FF.net download control tab.' });
    return false;
  }
  // Same rule for the journal archive queue: only archive.html submits PDFs.
  if (
    message?.type?.startsWith('archive') &&
    sender.url !== chrome.runtime.getURL('archive.html')
  ) {
    sendResponse({ ok: false, error: 'Open the journal archive control tab.' });
    return false;
  }
  // And for the YouTube history: only youtube.html posts what it read.
  if (
    message?.type?.startsWith('ytHistory') &&
    sender.url !== chrome.runtime.getURL('youtube.html')
  ) {
    sendResponse({ ok: false, error: 'Open the YouTube history control tab.' });
    return false;
  }
  // And for the canon crawl: only canon.html posts wiki batches.
  if (
    message?.type?.startsWith('canon') &&
    sender.url !== chrome.runtime.getURL('canon.html')
  ) {
    sendResponse({ ok: false, error: 'Open the canon wiki control tab.' });
    return false;
  }
  const handler = handlers[message?.type];
  if (!handler) return false;

  // A content script does not know its own tab id; the popup has to say which
  // tab it is acting for.
  const tabId = message.tabId ?? sender.tab?.id ?? null;
  const url = message.url ?? sender.tab?.url ?? null;
  const windowId = message.windowId ?? sender.tab?.windowId ?? null;

  handler({ ...message, tabId, windowId, url })
    .then(result => sendResponse({ ok: true, ...result }))
    .catch(error =>
      sendResponse({
        ok: false,
        error: String(error.message || error),
        status: error.status,
      })
    );

  // Keeps the message channel open for the async reply above.
  return true;
});

// Only the explicitly assigned download tab's main document is observed.
// Cookies and other browsing traffic are never read or sent to Lunaschal.
chrome.webRequest.onHeadersReceived.addListener(
  details => {
    chrome.storage.session
      .get('ffnTabId')
      .then(({ ffnTabId }) => {
        if (details.tabId !== ffnTabId) return;
        const header = name =>
          details.responseHeaders?.find(h => h.name.toLowerCase() === name)
            ?.value;
        return chrome.storage.session.set({
          ffnResponse: {
            tabId: details.tabId,
            url: details.url,
            status: details.statusCode,
            retryAfter: header('retry-after'),
            challenge: header('cf-mitigated') === 'challenge',
          },
        });
      })
      .catch(error => console.error('FF.net response:', error));
  },
  { urls: ['https://www.fanfiction.net/*'], types: ['main_frame'] },
  ['responseHeaders']
);

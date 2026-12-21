/**
 * Safari on iOS: the extension's background script.
 *
 * The job-application handlers are the desktop extension's, shared through
 * `lib/apply.js`; this file supplies only the iPhone's way to Lunaschal. That
 * is the app, not `fetch`: every request goes over native messaging to
 * `SafariWebExtensionHandler.swift`, which makes it with the sign-in the app
 * keeps in the App Group (`ApplyBridge` decides what is allowed). So there is
 * no server address or password in the extension, and no CORS.
 *
 * A classic script, so `lib/apply.js` (an ES module) is loaded with a dynamic
 * import. Safari may unload this page whenever it is idle; nothing it needs is
 * kept in memory between messages — the tab's application lives in storage.
 */

async function native(message) {
  const reply = await browser.runtime.sendNativeMessage(
    'application.id',
    message
  );
  if (!reply)
    throw new Error('Lunaschal did not answer. Is the app installed?');
  return reply;
}

function failed(reply) {
  return !(reply.status >= 200 && reply.status < 300);
}

/** One JSON call, through the app. Throws with the server's own message. */
async function api(path, { method = 'GET', body } = {}) {
  const reply = await native({ type: 'api', method, path, body });
  if (failed(reply)) {
    const error = new Error(
      reply.json?.error || reply.error || `Lunaschal returned ${reply.status}.`
    );
    error.status = reply.status;
    throw error;
  }
  return reply.json ?? null;
}

// A resume is a page or two. Anything past this is not one, and a base64 string
// that size would be copied through the native bridge, the message channel and
// a Blob for no reason (the app refuses past 10 MB itself; this is the second
// check, on what actually arrived).
const MAX_RESUME_BASE64 = 14 * 1024 * 1024;

async function fetchResume(versionId, ext = 'pdf') {
  const reply = await native({
    type: 'api',
    method: 'GET',
    path: `/api/jobs/resumes/${versionId}/download.${ext}`,
  });
  if (failed(reply) || !reply.base64) {
    throw new Error(
      reply.json?.error || reply.error || 'Could not download the resume.'
    );
  }
  if (
    typeof reply.base64 !== 'string' ||
    reply.base64.length > MAX_RESUME_BASE64
  ) {
    throw new Error('The resume is too large to attach from Safari.');
  }
  return {
    base64: reply.base64,
    mimeType: reply.contentType || 'application/pdf',
  };
}

// Which application each tab is. Session storage, like the desktop's: tab ids
// start over when Safari does, and a link kept across a relaunch would file a
// new tab's answers under whatever application an old tab with that id had.
const tabMemory = browser.storage.session ?? browser.storage.local;
const memory = {
  get: async key => (await tabMemory.get(key))[key],
  set: (key, value) => tabMemory.set({ [key]: value }),
};

const ready = import(browser.runtime.getURL('lib/apply.js')).then(
  ({ createApplyHandlers }) => {
    const apply = createApplyHandlers({ api, fetchResume, memory });
    return {
      ...apply,
      handlers: {
        ...apply.handlers,
        async ping() {
          return { ok: true };
        },
        // The desktop also attaches a screenshot; Safari on iOS cannot take one,
        // and the record of what was filled is the valuable half anyway.
        async recordFillRun({ tabId, url, pageTitle, fields }) {
          const applicationId = await apply.applicationForTab(tabId, url);
          if (!applicationId) return { recorded: false };
          const result = await api(
            `/api/jobs/applications/${applicationId}/fill-runs`,
            {
              method: 'POST',
              body: { pageUrl: url, pageTitle, fields, screenshotBase64: '' },
            }
          );
          return { recorded: true, runId: result.id };
        },
      },
    };
  }
);

browser.tabs.onRemoved.addListener(tabId => {
  ready.then(apply => tabMemory.remove(apply.tabKey(tabId)));
});

browser.runtime.onMessage.addListener((message, sender, sendResponse) => {
  ready
    .then(async apply => {
      const handler = apply.handlers[message?.type];
      if (!handler) {
        sendResponse({ ok: false, error: `Unknown request ${message?.type}` });
        return;
      }
      const tabId = message.tabId ?? sender.tab?.id ?? null;
      const url = message.url ?? sender.tab?.url ?? sender.url ?? null;
      try {
        sendResponse({
          ok: true,
          ...(await handler({ ...message, tabId, url })),
        });
      } catch (error) {
        sendResponse({
          ok: false,
          error: String(error.message || error),
          status: error.status,
        });
      }
    })
    .catch(error =>
      sendResponse({ ok: false, error: String(error.message || error) })
    );
  return true;
});

/**
 * Tapping Lunaschal in Safari's extensions menu: on a job board the bar is
 * already there; anywhere else (a company's own careers page with an embedded
 * form) this puts it there.
 */
browser.action.onClicked.addListener(async tab => {
  if (!tab?.id) return;
  try {
    await browser.tabs.sendMessage(tab.id, { type: 'showOverlay' });
  } catch {
    await browser.scripting.insertCSS({
      target: { tabId: tab.id, allFrames: true },
      files: ['content.css'],
    });
    await browser.scripting.executeScript({
      target: { tabId: tab.id, allFrames: true },
      files: ['content.js'],
    });
    await browser.tabs
      .sendMessage(tab.id, { type: 'showOverlay' })
      .catch(() => {});
  }
});

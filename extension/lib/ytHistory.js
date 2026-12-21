// YouTube watch history, read off youtube.com/feed/history by this browser.
//
// The history page is account-wide — a video watched on the phone or the TV is
// on it — and the browser is the one that is signed in, so the control tab
// (youtube.html) keeps that page open in a background tab, reloads it on a
// timer, scrolls it, and posts what is on it to Lunaschal, which stores it and
// lets the Journal turn a video into an entry (and downloads it, through the
// ordinary journal link path). Nothing is clicked on the page and nothing on
// it is changed: it is read, never written.
//
// Reading needs a host permission for youtube.com. That is requested from a
// click on the control tab (optional_host_permissions), not held by default,
// so the extension still has no standing access to any site it was not asked
// to read.

export const HISTORY_URL = 'https://www.youtube.com/feed/history';
export const YOUTUBE_ORIGIN = 'https://www.youtube.com/*';
// The page is read at most this deep each time. The first sync, with nothing
// stored yet, goes much further; after that the new entries are at the top.
export const DEEP_SCROLLS = 40;
export const SHALLOW_SCROLLS = 4;

const MONTHS = [
  'jan',
  'feb',
  'mar',
  'apr',
  'may',
  'jun',
  'jul',
  'aug',
  'sep',
  'oct',
  'nov',
  'dec',
];
const WEEKDAYS = [
  'sunday',
  'monday',
  'tuesday',
  'wednesday',
  'thursday',
  'friday',
  'saturday',
];

const pad = n => String(n).padStart(2, '0');
export const isoDay = d =>
  `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

/**
 * The calendar date a section heading names, as YYYY-MM-DD, or null when it
 * cannot be read ("Today", "Yesterday", "Monday", "Dec 15", "December 15,
 * 2025", "15 Dec"). English only: a heading in another language is null, and
 * toIngestItems then leaves that item out rather than filing it under today.
 *
 * Days are YouTube's calendar dates, the same ones the server keys by (it
 * does not use the app's 4am day here): at 01:00 and at 05:00 on one date,
 * "Today" is one day, so a watch is never stored twice around 04:00.
 */
export function resolveDay(heading, now = new Date()) {
  const text = String(heading || '')
    .trim()
    .toLowerCase()
    .replace(/\s+/g, ' ');
  if (!text) return null;
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const back = days => {
    const d = new Date(today);
    d.setDate(d.getDate() - days);
    return isoDay(d);
  };
  if (text === 'today') return back(0);
  if (text === 'yesterday') return back(1);

  const weekday = WEEKDAYS.indexOf(text);
  if (weekday >= 0) {
    // The most recent such weekday strictly before today: the page spells
    // today and yesterday out, so a weekday is always two to six days back.
    const diff = (today.getDay() - weekday + 7) % 7;
    return back(diff === 0 ? 7 : diff);
  }

  const m =
    /^(?:[a-z]+,? )?([a-z]{3,9})\.? (\d{1,2})(?:,? (\d{4}))?$/.exec(text) ||
    /^(?:[a-z]+,? )?(\d{1,2}) ([a-z]{3,9})\.?(?:,? (\d{4}))?$/.exec(text);
  if (!m) return null;
  const swapped = /^\d/.test(m[1]);
  const monthName = (swapped ? m[2] : m[1]).slice(0, 3);
  const dayOfMonth = Number(swapped ? m[1] : m[2]);
  const month = MONTHS.indexOf(monthName);
  if (month < 0 || dayOfMonth < 1 || dayOfMonth > 31) return null;
  let year = m[3] ? Number(m[3]) : today.getFullYear();
  let d = new Date(year, month, dayOfMonth);
  // No year means this year, unless that is still ahead: "Dec 28" read in
  // January is last December's.
  if (!m[3] && d > today) d = new Date(year - 1, month, dayOfMonth);
  if (d.getMonth() !== month) return null; // Feb 30 and the like
  return isoDay(d);
}

/** "1:02:03" / "12:34" → seconds; null for anything else ("LIVE", "SHORTS"). */
export function parseClock(text) {
  const m = /^(?:(\d+):)?(\d{1,2}):(\d{2})$/.exec(String(text || '').trim());
  if (!m) return null;
  return Number(m[1] || 0) * 3600 + Number(m[2]) * 60 + Number(m[3]);
}

// Self-contained: serialized into the page by chrome.scripting.executeScript,
// so it can reference nothing outside itself. It scrolls the page to load more
// history, then reads the rendered DOM — no cookies, no page JavaScript state,
// and nothing is clicked. Ids are matched as attributes: YouTube reuses ids
// like #title across components, and a scoped `#id` lookup is not reliable
// with duplicates. YouTube's markup changes; every lookup has a second
// selector for the newer lockup components, and an item it cannot read a video
// id from is dropped rather than guessed at.
export async function scrapeHistory({ maxScrolls = 0, settleMs = 900 } = {}) {
  const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));
  const count = () => document.querySelectorAll('a[href*="/watch?v="]').length;

  let last = -1;
  for (let i = 0; i < maxScrolls; i++) {
    window.scrollTo(0, document.documentElement.scrollHeight);
    await sleep(settleMs);
    const now = count();
    if (now === last) break;
    last = now;
  }
  if (maxScrolls > 0) window.scrollTo(0, 0);

  const first = (root, selectors) => {
    for (const selector of selectors) {
      const el = root.querySelector(selector);
      if (el) return el;
    }
    return null;
  };
  const clean = text => (text || '').replace(/\s+/g, ' ').trim();

  const items = [];
  const seen = new Set();
  const sections = document.querySelectorAll('ytd-item-section-renderer');
  for (const section of sections) {
    const heading = clean(
      first(section, [
        '[id="header"] [id="title"]',
        '[id="title-text"]',
        '[id="title"]',
        'h2',
      ])?.textContent
    );
    const nodes = section.querySelectorAll(
      'ytd-video-renderer, yt-lockup-view-model'
    );
    for (const node of nodes) {
      const link = first(node, [
        'a[id="video-title"]',
        'a.yt-lockup-metadata-view-model-wiz__title',
        'a[href*="/watch?v="]',
      ]);
      const href = link?.getAttribute('href') || '';
      const match = /[?&]v=([A-Za-z0-9_-]{11})(?:[&#]|$)/.exec(href);
      if (!match) continue; // a Short, a playlist, an ad
      const key = `${heading}|${match[1]}`;
      if (seen.has(key)) continue;
      seen.add(key);

      const title = clean(link.getAttribute('title') || link.textContent);
      const channel = clean(
        first(node, [
          'ytd-channel-name a',
          '[id="channel-name"] a',
          '[id="channel-name"]',
          '.yt-content-metadata-view-model-wiz__metadata-text',
        ])?.textContent
      );
      const clock = clean(
        first(node, [
          'ytd-thumbnail-overlay-time-status-renderer [id="text"]',
          '.badge-shape-wiz__text',
          'yt-thumbnail-overlay-badge-view-model .yt-badge-shape__text',
        ])?.textContent
      );
      const bar = first(node, [
        'ytd-thumbnail-overlay-resume-playback-renderer [id="progress"]',
        'yt-thumbnail-overlay-progress-bar-view-model [class*="ProgressBarSegment"]',
      ]);
      const width = /([\d.]+)%/.exec(bar?.getAttribute('style') || '');
      items.push({
        videoId: match[1],
        title,
        channel,
        clock,
        progress: width ? Math.round(Number(width[1])) : null,
        heading,
      });
    }
  }
  return {
    items,
    signedOut:
      !items.length &&
      (/accounts\.google\.com/.test(location.href) ||
        !!document.querySelector(
          'a[href*="ServiceLogin"], ytd-button-renderer a[href*="accounts.google.com"]'
        )),
  };
}

/** What the server's ingest takes, from what scrapeHistory read. */
export function toIngestItems(scraped, now = new Date()) {
  const items = [];
  for (const item of scraped) {
    const day = resolveDay(item.heading, now);
    // A heading we cannot read (another language, a new wording) is left out,
    // not guessed at: filing it under today would date old watches as new.
    // A page with no heading at all is the top of the list, which is today.
    if (!day && item.heading) {
      console.warn('Lunaschal: unreadable history heading', item.heading);
      continue;
    }
    items.push({
      videoId: item.videoId,
      title: item.title,
      channel: item.channel || undefined,
      durationSeconds: parseClock(item.clock) ?? undefined,
      progress: item.progress ?? undefined,
      day: day ?? undefined,
    });
  }
  return items;
}

// Resolves when `tabId` finishes loading. The listener is registered before
// anything is awaited; `recheck` also asks the tab once, for a tab just
// created, which may have completed before a listener could hear it.
function waitComplete(tabs, tabId, timeoutMs, { recheck = false } = {}) {
  return new Promise((resolve, reject) => {
    const finish = fn => {
      clearTimeout(timer);
      tabs.onUpdated.removeListener(listener);
      fn();
    };
    const timer = setTimeout(
      () =>
        finish(() =>
          reject(new Error('The YouTube history page did not finish loading.'))
        ),
      timeoutMs
    );
    function listener(id, info) {
      if (id === tabId && info.status === 'complete') finish(resolve);
    }
    tabs.onUpdated.addListener(listener);
    if (recheck) {
      Promise.resolve(tabs.get(tabId))
        .then(tab => {
          if (tab?.status === 'complete') finish(resolve);
        })
        .catch(() => {});
    }
  });
}

/**
 * One pass: make sure the history tab exists and is fresh, read it, post it.
 * `send(type, payload)` talks to the service worker. Returns
 * `{ added, seen, read }`.
 */
export function createRunner({
  send,
  tabs,
  scripting,
  state,
  now = () => new Date(),
  loadTimeoutMs = 60000,
}) {
  async function historyTab() {
    if (state.tabId != null) {
      try {
        const tab = await tabs.get(state.tabId);
        if (tab) {
          // Listener first, then the navigation, so a fast load is not missed.
          const loaded = waitComplete(tabs, tab.id, loadTimeoutMs);
          loaded.catch(() => {});
          if (tab.url?.startsWith(HISTORY_URL)) await tabs.reload(tab.id);
          else await tabs.update(tab.id, { url: HISTORY_URL }); // navigated away: take it back
          await loaded;
          return tab.id;
        }
      } catch {
        // closed since the last pass — open a new one below
      }
    }
    const tab = await tabs.create({
      url: HISTORY_URL,
      active: false,
      pinned: true,
    });
    state.tabId = tab.id;
    if (tab.status !== 'complete')
      await waitComplete(tabs, tab.id, loadTimeoutMs, { recheck: true });
    return tab.id;
  }

  return {
    async tick({ deep = false } = {}) {
      const { total } = await send('ytHistoryStatus');
      const tabId = await historyTab();
      const [{ result }] = await scripting.executeScript({
        target: { tabId },
        func: scrapeHistory,
        args: [{ maxScrolls: deep || !total ? DEEP_SCROLLS : SHALLOW_SCROLLS }],
      });
      if (result?.signedOut)
        throw new Error('Sign in to YouTube in this browser, then Sync now.');
      if (!result?.items?.length)
        throw new Error(
          'No videos found on the history page — is watch history turned off?'
        );
      const reply = await send('ytHistoryIngest', {
        items: toIngestItems(result.items, now()),
      });
      return {
        added: reply.added,
        seen: reply.seen,
        read: result.items.length,
      };
    },
  };
}

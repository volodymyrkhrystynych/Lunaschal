import { createRunner, YOUTUBE_ORIGIN } from './lib/ytHistory.js';

const $ = id => document.getElementById(id);
const INTERVAL_MS = 10 * 60 * 1000;
const state = { tabId: null };
let busy = false;

async function send(type, payload = {}) {
  const reply = await chrome.runtime.sendMessage({ type, ...payload });
  if (!reply?.ok)
    throw new Error(reply?.error || 'Could not contact Lunaschal.');
  return reply;
}

const runner = createRunner({
  send,
  tabs: chrome.tabs,
  scripting: chrome.scripting,
  state,
});

const hasAccess = () =>
  chrome.permissions.contains({ origins: [YOUTUBE_ORIGIN] });

async function sync({ deep = false } = {}) {
  if (busy) return;
  if (!(await hasAccess())) {
    $('allow').hidden = false;
    $('status').textContent = 'Allow reading YouTube to start.';
    return;
  }
  busy = true;
  $('allow').hidden = true;
  $('status').textContent = 'Reading the history page…';
  try {
    const { added, read } = await runner.tick({ deep });
    $('error').textContent = '';
    $('status').textContent = `Connected. Checks every ten minutes.`;
    $('last').textContent =
      `Last sync ${new Date().toLocaleTimeString()}: read ${read}, ${added} new.`;
  } catch (error) {
    $('error').textContent = error.message;
    $('status').textContent = 'Last sync failed.';
  } finally {
    busy = false;
  }
}

$('settings').onclick = () => chrome.runtime.openOptionsPage();
$('sync').onclick = () => sync();
$('deep').onclick = () => sync({ deep: true });
// A click is the user gesture permissions.request needs.
$('allow').onclick = async () => {
  const granted = await chrome.permissions.request({
    origins: [YOUTUBE_ORIGIN],
  });
  if (granted) await sync();
};

// An extension tab owns the timer, so an MV3 service worker suspending between
// syncs cannot strand one (as in archive.js).
setInterval(() => sync(), INTERVAL_MS);
sync();

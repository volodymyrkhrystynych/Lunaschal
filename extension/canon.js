import { createRunner } from './lib/canon.js';

const $ = id => document.getElementById(id);
const state = JSON.parse(sessionStorage.getItem('canon') || 'null') || {
  clientId: crypto.randomUUID(),
};
sessionStorage.setItem('canon', JSON.stringify({ clientId: state.clientId }));
let connected = false;
let timer = null;
let pendingOrigin = null;

async function send(type, payload = {}) {
  const reply = await chrome.runtime.sendMessage({ type, ...payload });
  if (!reply?.ok)
    throw new Error(reply?.error || 'Could not contact Lunaschal.');
  return reply;
}

const runner = createRunner({
  send,
  state,
  // An extension page reads a cross-origin response only for hosts it holds a
  // permission for; `optional_host_permissions` covers every https host, and
  // the user grants the wiki's once (it has to be a click — see #grant).
  hasAccess: url =>
    chrome.permissions.contains({ origins: [`${new URL(url).origin}/*`] }),
  onJob: job => {
    $('status').textContent =
      `Crawling ${job.name || 'a wiki'} — ${job.phase}, ${job.pages ?? 0} pages so far…`;
  },
});

function schedule(ms) {
  clearTimeout(timer);
  if (connected) timer = setTimeout(loop, ms);
}

async function loop() {
  if (!connected) return;
  let wait = 5000;
  try {
    const step = await runner.tick();
    wait = step.wait;
    $('error').textContent = '';
    pendingOrigin = step.needsAccess || null;
    $('grant').hidden = !pendingOrigin;
    $('retry').hidden = !step.blocked;
    if (step.needsAccess)
      $('status').textContent =
        `Lunaschal needs permission to read ${step.needsAccess}.`;
    else if (step.blocked) $('status').textContent = step.blocked;
    else if (!step.reply?.job)
      $('status').textContent = 'Connected. No wiki waiting to be crawled.';
  } catch (error) {
    $('error').textContent = error.message;
  }
  schedule(wait);
}

$('settings').onclick = () => chrome.runtime.openOptionsPage();
$('grant').onclick = async () => {
  if (!pendingOrigin) return;
  const granted = await chrome.permissions.request({
    origins: [pendingOrigin],
  });
  if (granted) {
    pendingOrigin = null;
    $('grant').hidden = true;
    schedule(0);
  }
};
$('retry').onclick = () => {
  runner.retry();
  $('retry').hidden = true;
  schedule(0);
};
$('connect').onclick = async () => {
  try {
    await send('canonConnect', { clientId: state.clientId });
    connected = true;
    $('connect').disabled = true;
    $('disconnect').disabled = false;
    schedule(0);
  } catch (error) {
    $('error').textContent = error.message;
  }
};
$('disconnect').onclick = async () => {
  connected = false;
  clearTimeout(timer);
  try {
    await send('canonDisconnect', { clientId: state.clientId });
  } catch (error) {
    $('error').textContent = error.message;
  }
  $('connect').disabled = false;
  $('disconnect').disabled = true;
  $('status').textContent =
    'Disconnected. The crawl waits in Lunaschal and resumes on connect.';
};
// Reconnect on load, as the archive tab does: this tab is meant to be left open.
$('connect').click();

# Lunaschal Apply — the browser extension

The last mile of the Jobs feature. The backend can discover postings, score
them and tailor a resume, but it cannot fill in a Greenhouse form behind your
logged-in session. This can.

On the desktop it is an unpacked Chrome extension. On the iPhone the same code
runs as a **Safari extension inside the Lunaschal app** — see
[Safari on iOS](#safari-on-ios) below.

## Installing

No build step — the source _is_ the extension.

1. `chrome://extensions` → enable **Developer mode**
2. **Load unpacked** → select this `extension/` directory
3. If Lunaschal is not on `http://localhost:5000`, open the extension's
   **Settings** and set the address (the dev server is `:5001`)

There is no icon set, so Chrome shows the default puzzle piece. Pin it.

## Using it

Open a posting you have queued in Lunaschal. The extension matches the tab's
URL against your applications; if it cannot (or several match), pick one from
the popup — that choice sticks for the tab, which is what makes multi-page
Workday forms work.

- **Toolbar → Fill this form** — reads every labelled field, answers them all
  in one call, and shows what came from where.
- **Right-click a field → Answer this with Lunaschal** — just that one.
- **Attach my resume** — downloads the tailored PDF and puts it in the file
  input, named `Your Name Resume.pdf`.
- **Dictate** — records in the popup, transcribes through Lunaschal's own
  local Whisper/Parakeet, and appends to the last field you touched.

Answers are recorded against the application as they are filled, so they are
still there a year later when someone asks what you told them. Nothing is ever
submitted for you — the extension fills, you press the button.

### The floating bar

Once a page has a form, a small bar sits over it (drag it anywhere; it
remembers where, per site, and stays above the iPhone keyboard):

- **Fill visible** — the empty fields on screen, from your profile and saved
  answers only. No model call, so it is instant, and it only ever says things
  you have already said. Fields it could not answer are outlined.
- **Draft field** — the field you were last in, written for this job by the
  model. Demographic and legal questions (gender, race, disability, veteran
  status, sponsorship, criminal record…) are never drafted: those are yours.
- **Next empty** — jumps to the next empty field below where you are.
- **Resume** — attaches the tailored PDF.
- **Undo** — takes back the last fill.

Three rules apply to every fill, including the toolbar's Fill this form:

- **A field that already holds something is never overwritten** — you typed it,
  or the job site filled it from your uploaded resume.
- **A dropdown only ever gets one of its own options.**
- **Only your own words are reused.** A recorded answer is marked `edited` if
  you changed what was filled and `typed` if you wrote it yourself; the server
  reuses those (and profile/saved answers) on later forms, but never a model
  draft that went in untouched.

The pure parts are `lib/fill.js` (what a fill may touch, what to call the
result) and `lib/overlay.js` (where the bar sits), both Vitest-covered. The
application handlers both browsers share are `lib/apply.js`.

## Safari on iOS

The same `content.js` and `lib/` files, built into the app as
`LunaschalSafari` (`apple/project.yml` copies them in at build time, so there is
one copy of the form code). Only two files are Safari's own, under
`apple/Safari/`:

- `Resources/background.js` — gives `lib/apply.js` an `api()` that goes
  **through the app** (`browser.runtime.sendNativeMessage`) rather than
  `fetch`. The native side, `SafariWebExtensionHandler.swift`, makes each
  request with the sign-in the app keeps in the `group.com.lunaschal.mobile`
  App Group, and Core's `ApplyBridge` allows only GET/POST under `/api/jobs/`.
  So there is no server address or password in the extension, and nothing a
  page's script relays can reach the rest of the server.
- `Resources/manifest.json` — **declares the content script on the common job
  boards** (Greenhouse, Lever, Ashby, Workday, iCIMS, SmartRecruiters,
  Workable, BambooHR), unlike the desktop's inject-on-click: tapping through
  Safari's extension menu on every page of a Workday form is too much on a
  phone. Anywhere else, tap Lunaschal in that menu and the bar appears. It runs in
  frames too, so a board embedded in a company's own page gets its bar.

To turn it on: Settings → Apps → Safari → Extensions → Lunaschal, then allow it
on the job sites (or all websites). No context menu, no dictation (the
keyboard's own does that) and no screenshot with the fill record — iOS Safari
offers none of the three.

The bar's top line says **which application the form is for**, since everything
filled is recorded against it. It is matched from the posting's address as soon
as the page opens, and kept through the steps after it; a new posting in the
same tab is matched afresh, even at the same company. When nothing matches it
says "Choose application…", and tapping it lists the ones with a resume ready.

A fill rechecks each field right before writing, so typing while the answers
load wins. Undo skips fields changed since. The panel and bar are closed shadow
roots whose buttons ignore clicks the page makes up, so a page cannot read the
candidate's answers off them or press Fill itself.

Not verified on a device yet: everything above passes its unit tests and the
archive check, but no live form has been filled in Safari on an iPhone.

## Archiving journal links

Toolbar → **Journal link archive** opens a control tab that prints every
non-YouTube link attached to a journal entry to PDF, in this browser, with its
signed-in sessions. Leave the tab open (it reconnects on load). Each page
opens in a background tab, is checked for a login wall or paywall
(`lib/archive.js`'s `classify`), printed through `chrome.debugger`, and
closed. Chrome shows a "started debugging this browser" bar while that
happens. A page that is a wall even here is not printed: the journal shows
it as needing a login, and Retry on the card re-queues it after you sign in.

## YouTube watch history

Toolbar → **YouTube watch history** opens a control tab that keeps
`youtube.com/feed/history` open in a pinned background tab, reloads it every
ten minutes, scrolls it (far on the first sync, a few screens after that) and
posts the videos on it to Lunaschal (`lib/ytHistory.js`). The page is
account-wide, so videos watched on the phone or the TV are included. It only
**reads** — nothing on YouTube is clicked or changed. Reading needs a host
permission for youtube.com, asked for by a button on the control tab
(`optional_host_permissions`), not held by default. YouTube's history page has
section headings ("Today", "Dec 15") and no clock times, so a video is
recorded with the day, and ordered by the page's order. Shorts are skipped.
The Journal then lists the history and turns a video into an entry, which also
downloads it (the ordinary journal link import).

## Crawling canon wikis

Toolbar → **Canon wiki crawl** opens a control tab that reads Fandom wikis for
the Writing tab's canon. Fandom answers the server with HTTP 403, so
Lunaschal keeps the crawl (`backend/writing/canon_browser.py`) and this tab
carries its requests: it polls for the next MediaWiki API URL (fifty articles'
wikitext at a time, then the redirects), fetches it with this browser's
cookies, and posts the JSON back. The server builds every URL; `lib/canon.js`
only checks it is an https `api.php`.

The first time a wiki is crawled the tab asks, with an **Allow access** button,
for permission to read that wiki's origin. It must be a click: Chrome grants
optional host permissions only from a user gesture, and it is what lets an
extension page read a cross-origin response. A 403, a rate limit or a
bot-check page holds the crawl; open the wiki in a tab, get past the check,
then press **Retry**. Nothing is lost while the tab is closed — the position
is on the server, and the crawl resumes when the tab reconnects.

## How it is put together

| file                      | role                                                                                       |
| ------------------------- | ------------------------------------------------------------------------------------------ |
| `background.js`           | service worker: the only thing that talks to Lunaschal                                     |
| `content.js`              | injected on demand; reads and fills the page                                               |
| `lib/fields.js`           | pure: label derivation, field classification. Vitest-covered                               |
| `lib/filename.js`         | pure: mirrors `backend/jobs/render.py`'s sanitizer; background-only, so not web-accessible |
| `lib/archive.js`          | journal link archive: wall classifier + print runner, tested                               |
| `archive.html` / `.js`    | the archive control tab that owns the poll timer                                           |
| `lib/ytHistory.js`        | YouTube history: heading→date, page scraper, sync runner, tested                           |
| `youtube.html` / `.js`    | the YouTube history control tab that owns the sync timer                                   |
| `lib/canon.js`            | canon wiki crawl: URL check, batch fetch, runner, tested                                   |
| `canon.html` / `.js`      | the canon control tab: poll timer, permission, Retry                                       |
| `popup.js` / `options.js` | extension pages                                                                            |

Three constraints shaped all of it:

**Content scripts cannot call the backend.** They have been subject to CORS
since Chrome 85 and Flask sends no CORS headers. A service-worker fetch covered
by `host_permissions` is exempt, so every request goes through
`chrome.runtime.sendMessage`.

**There is no host permission for job sites.** `content.js` is injected with
`chrome.scripting.executeScript` after a click, which `activeTab` covers. That
is also why it works on a Greenhouse board embedded in a company's own domain —
no match-pattern list could enumerate those.

**Setting `.value` does not work on React forms**, and nearly every modern ATS
is React. React ignores an `input` event whose value matches what it last
wrote, so fills go through the prototype's native setter. See `setNativeValue`
in `content.js` before changing anything there.

## Tests

`lib/` is plain ES modules with no `chrome.*` in them, so Vitest imports them
directly — `vite.config.ts`'s `include` covers `extension/**/*.test.js`.

```bash
npx vitest run extension/
```

Label derivation is where the risk is (a wrong label means the model answers a
question nobody asked), so the fixtures there are the real shapes: Greenhouse's
`label[for]`, Lever's wrapping label, Ashby's `aria-label`, and Workday's bare
`<div>` above the input.

What no test covers is injection into a live ATS page. That one is manual.

## FF.net browser downloads

The same Chrome/Chromium extension can fetch FF.net stories and account lists
through a dedicated tab in your ordinary browser session. It reads rendered
pages; it does not export cookies, solve challenges, or disguise automation.
Lunaschal continues to own parsing, saved chapters, the queue, and pacing.

1. Load this directory unpacked as above. If already installed, **Reload** it
   in `chrome://extensions` to load the new scripts and permission.
2. In extension Settings, set your Lunaschal server address (and password for
   a remote server). Use the same address as the app whose queue you want.
3. Open the extension popup → **FF.net downloads** → **Connect browser**.
   Grant the requested access to `https://www.fanfiction.net/*`. Connect selects
   browser mode in Lunaschal, but does not clear an existing manual/challenge
   pause; use **Resume paused downloads** if needed.
4. Start or resume a story/collection import in Lunaschal. FF.net collection
   scans in browser mode do not require copied cookies. Sign in within the
   download tab when prompted, using the account whose favorites/follows you
   want to import.
5. Keep the **control tab and download tab open**. You can use other tabs.
   Most stalls clear without you: a passive Cloudflare check gets 30 seconds
   before it counts as blocking, and a blocked page is re-read every 15 seconds
   and taken as soon as it is readable. A tab that is unusable for any other
   reason (wrong page, closed, never loaded) is re-navigated automatically
   after 1, 5 and then 15 minutes, still paced by the server.
   Ordinary FF.net pages that the server cannot parse are
   refreshed repeatedly after a newly randomized 9–11 minute wait each time,
   with no retry limit and with the server's pacing and cooldowns still applied.
   A challenge or sign-in is never reloaded automatically: complete it in the FF.net tab
   and it is picked up on the next check, or choose **Continue after
   verification / sign-in**. If sign-in redirected you elsewhere, use **Retry
   page after interval**. The control tab's status line says which of these it
   is doing.

Pause / Resume and the editable interval remain in the Library. The interval
paces top-level navigations requested by Lunaschal; the browser controls its
redirects and subresources. A Retry respects the existing deadline and any
server cooldown. Browser protection may still ask for verification later.

**Disconnect never switches back to HTTP.** Saved chapters, pending page
requests, and scan checkpoints stay on the server. After a browser restart,
extension reload, or closed control tab, reopen FF.net downloads and Connect.
If the old connection disappeared without Disconnect, its ownership expires
after three minutes. A missing/closed download tab is reported; Retry recreates
it at the next allowed time. Only one control tab may drive the queue at once.
Use the Library's download-method selector to explicitly return to Direct HTTP.

The new `webRequest` permission observes response status/Retry-After only for
the assigned download tab's FF.net main document. FF.net host access is optional
and requested on Connect. No site-page content script can call the browser
queue handlers; those messages are accepted only from `ffn.html`.

Implementation: `ffn.js` is the control UI, `lib/ffn.js` is the tested navigation
and capture loop, and `background.js` keeps the shared server/auth path. Tests
cover navigation, manual challenges, wrong pages, disconnects, cooldowns and
durable replies. A Chromium smoke test was also run with a fake backend; live
FF.net challenge acceptance has not been verified.

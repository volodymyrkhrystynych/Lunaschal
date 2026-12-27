# Apple offline client

Native iPhone/iPad offline client, targeting iOS/iPadOS 26. The Linux app and
Flask server remain in place. This is a development implementation, not
yet a signed or device-validated release.

The full product scope, staged implementation checklist, and verification status
live in the [Apple/offline implementation tracker](../docs/apple-offline-implementation.md).
See the [supported-feature matrix and recovery notes](SUPPORTED_FEATURES.md) for
what each device can currently do and which work remains device-only.

## Included

- A PencilKit drawing workspace with fixed A4 coordinates, native tool picker,
  local checkpoints, undo, zoom, and editable-ink/PNG export. Import editable ink
  restores an exported `.drawing` file as a new page, preserving its original
  bytes and all existing pages. Files without editable strokes (including blank
  drawings) and imports above 64 MB are rejected.
  **Save to Paper** explicitly queues an immutable original and PNG for the server;
  ordinary autosave remains local. Downloaded native pages can be opened for
  editing on another Apple device. Linux shows native pages as saved previews;
  existing web strokes remain in their original format.
  Each checkpoint publishes only after its ink and preview are written; the
  current and preceding versions are retained, with explicit recovery of a
  validated previous checkpoint after a load/save error. Library cleanup cannot remove
  drawings. Stale saves retain a conflict copy; they never overwrite newer ink.
  Cross-platform ink conversion and PDF annotation remain outstanding.

- **iPad notebooks** (Capture → **Notes** or **Newspaper**, top right). A
  full-window PaperKit canvas with the tab bar hidden: Pencil ink,
  pictures that can be moved and resized, text boxes and shapes from **All tools →
  Insert shape or text**. A slim 44-point favorites bar replaces the native palette:
  Undo/Redo, saved color/width presets, and All tools (all eight inks, object/pixel
  erasers, selection, ruler and insertion). Use the star beside a tool to add a
  favorite; hold a favorite to edit, reorder or remove it. Tap the selected tool
  for five size presets, a size slider and ink color; changes apply immediately
  and saved favorites retain them. The eraser offers Object/Pixel modes and pixel
  size. Pencil double-tap and squeeze follow the system action preference,
  including switching back to the exact previous tool. Drag the handle to any
  edge, or choose an edge in All tools. Favorites and position persist on this
  device; long lists scroll inside the bar. The initial favorite is applied on
  open, with light-page ink colors even when the app uses dark mode. PaperKit's
  child controller is pinned to light appearance so SwiftUI's dark environment
  cannot swap black and white ink on the white page.
  **Notes** are A4 pages, one at a time, each fitted whole to the window so
  nothing scrolls. **Nothing on a notes page moves sideways**: pages turn and are
  added only from the top bar (arrows, the page menu, **Add page**). One finger
  moves nothing — PaperKit's scroll views need two fingers on a notes page — so
  a palm that palm rejection misses can't slide the page from under the Pencil.
  Two fingers still pinch, and pan when zoomed in. The system's swipe-back is
  off while notes are open (the Back button stays), for the same stray palm.
  **Newspaper** opens today's archived issue (by the 4am day; the newest is offered if
  today's isn't in) as **one continuous scroll** of its PDF pages, each at its
  own shape and each **its own canvas and its own saved markup**, stacked in a
  scroll view of the app's that fits them to the width (and, with Zoom on, zooms
  them). Only the pages near the screen have canvases, plus any written on this
  session, which are kept until the notebook closes. An autosave encodes only the
  pages written on since the last one, and a page's own markup says whether it
  carries ink, with nothing drawn to find out; the single canvas this replaced
  re-encoded the whole issue's ink on every save, which heated the iPad. Issue
  pages can't be deleted (Add page puts a blank A4 sheet at the foot, which can).
  An issue from before columns (a markup per page) opens as the stack as it is;
  one saved as a column stays one, since ink can't be cut out of a PaperKit
  markup by region. Passed in simulator; Pencil writing at the stack's zoom
  needs checking on the iPad. It downloads the PDF once
  from `GET /api/newspapers/issues/<date>/pdf`, since mobile sync doesn't carry
  issue PDFs, and reopens that issue's notebook — filed or not — instead of making
  a second one, so a paper is written on through the day in one place.
  The web reader's own markup is untouched. Back autosaves (current + previous
  checkpoint, like drawings) and the notebook is listed under Draw → Notebooks to
  continue. **Each notes page has its own canvas** while the notebook is open: a
  turn or an added page hides the page's canvas instead of loading the next page
  into it, so ink PaperKit hands over late (seen on the iPad: a page written,
  another added, most of the first gone) still lands on its own page. Every
  page's canvas is read before each checkpoint, Save, lock or paste. A stroke no longer re-runs the editor's SwiftUI
  body. **Ink log** (the notebook's ⋯ menu) lists turns, added pages, where each
  page's ink came from (the canvas on screen, a turned-away page's canvas, or only
  the read before a save), save timings and what an entry filed; Copy puts it on
  the clipboard for a bug report. Passed in simulator, not yet verified with a
  Pencil. While writing, ink is checkpointed at most every 5 seconds,
  off the main thread; only touched pages are encoded and written, and untouched
  ones are hard-linked from the previous checkpoint. The cover preview and a
  newspaper's inked-page scan wait for Back, leaving the app, or Save, which save at
  once, with background time requested so a suspension can't cut the write short.
  Passed in simulator; the energy saving itself still needs checking on the iPad.
  **Notes belong to the entry draft**: Notes reopens the draft's notebook until the
  entry is saved, and the composer lists it under Attachments (tap to reopen,
  swipe to take it out of the entry; it stays in Draw). **Save** — in the
  composer, or **Save** inside the notes — files the typed text, links,
  clips, files and the notes' pages (as JPEGs, blank pages dropped) as one journal
  entry. Food leaves the notes in the draft.
  A **newspaper's Save** files its cover plus the pages written on (each page's
  own markup; for a column issue, each page under some ink drawn at half size: a
  whole-issue drawing at a tenth of its size lost fine pen and light pencil lines,
  and with them the page; passed in simulator) and the notebook's one YouTube link. Saving the same issue again
  (**Update entry**) files every page written on so far and **replaces** the
  earlier entry: the capture carries `replaces`, sync holds it until the entry it
  replaces has gone up, and `POST /api/journal` deletes that entry once the new one
  is in, so the day ends with one entry for the paper.
  **Add space below this page** (⋯ menu, newspapers only) puts a blank half page
  of notes under the page being read, full width, half that page's height, so
  the print stays its size. Several stack in the order added, and each can be
  deleted (asking first if written on). Save draws a page and its written half
  pages into one tall picture. Column issues don't offer it. Adding, writing on
  and deleting a half page (and the ask before a written one goes) is run in the
  iPad simulator by `testANewspaperPageTakesHalfPagesOfNotesBelowIt`; the tall
  picture and the restore are unit-tested. **Not yet tried on a device with a
  Pencil.**
  **Lock pictures on this page** (camera menu) pins a page's pictures under the
  ink so they can be written over but not selected or dragged; a lock badge
  shows beside the page number, and Unlock makes them movable again. PaperKit
  has no per-item lock, so the pictures move to a layer drawn beneath the canvas
  (`page-N.locked` beside the page's markup in each checkpoint).
  **Screenshots of the other app in Split View**: iPadOS lets no app capture
  another app's pixels, so the screenshot is the system's and Lunaschal cuts its
  own window out of it (the larger remaining strip with Stage Manager). With no
  setup: take a screenshot (Pencil corner swipe, or top + volume), choose **Copy
  and Delete**, then **Paste image**. Paste crops any image exactly the
  screen's pixel size (by points × scale or the panel's native pixels, so
  Display Zoom counts), so a copied photo goes in whole. A snapshot of
  Lunaschal's window can only veto the cut, when an older screenshot clearly
  shows Lunaschal on the other side; a snapshot that matches neither half does
  not. A note under the title says what Paste did and why. **Insert from
  library** adds pictures from Photos, whole. For one tap, a shortcut
  _Take Screenshot → Add Screenshot to Lunaschal Notes_ run from AssistiveTouch
  or a Full Keyboard Access command does the same in the app's process (Back Tap
  is iPhone-only); with no notebook open, its screenshot waits for the next one.

- The Capture tab has a **Daily | Entry | Workout** switch where its title was.
  Entry, in the middle (the default on launch and when returning from another
  tab), is the composer below. A sideways swipe moves to the page beside it, as
  it does between the Journal tab's **Calendar | Journal | Context**, where
  Journal is the middle default. The swipe stands aside for a row's swipe
  actions (so on Daily, a left swipe that starts on a log reveals Remove rather
  than turning to Entry) and for anything that scrolls sideways, and on the Calendar page it
  still turns the day, so the switch is the way off it (`SubtabSwipe`,
  `SubtabSwipeGesture`; passed in the iPhone simulator).
  Capture and Daily show the same remaining count: one each for fewer than
  2,000 calories, no selfie, and no body weight in the current 4am day.
  Saved offline logs count immediately. **Daily** logs the day's selfie (front camera,
  flash initially off),
  body weight, calorie entries and voluntary spending. Each is saved on the device
  first, keyed by the
  4am day it was logged on, and uploads to the Lifestyle routes on the next sync.
  A newer selfie or weight replaces an unsent one for the same day; calorie entries
  carry a device-minted id so a replay is not counted twice. Once reachable, the
  page shows the server's record of today with unsent logs marked waiting.
  Calories take one line, split as the desktop card does it (`CalorieLine`, a port
  of `parseCalorieEntry`): "chicken and rice, ~600" becomes the food and its count.
  Swipe a calorie row left to delete it, including entries already on the server.
  **Voluntary spending** takes one line with a free-text category followed by
  an amount in CAD (for example, `McDonald's 15` or `Groceries 30.25`), shows today's total,
  and supports the same swipe deletion. Purchases and deletes queue offline and
  survive relaunch. Amounts are stored as integer cents in `spending_logs`.
  The backend and portable Swift tests cover replay and deletion during an upload;
  single-line spending capture, relaunch and deletion passed in the iPhone simulator.
  A purchase can also be **captured like a meal**: the composer's **Spent** button
  (beside Food) files the draft's words, receipt photos and clips under
  `/api/spending`, where the server reads the merchant, category and amount out
  of the receipt and the transcript. Until it has, the purchase shows a dash in
  the Journal and Daily counts it as "being read" beside the total, never as $0.
  Purchases replicate as `spending_logs`/`spending_media` into the Journal feed,
  where merchant, category, amount and notes can be corrected offline. Videos are
  refused (the server keeps photos and voice only). Composer layout and an offline
  purchase reaching the feed passed in the iPhone simulator; camera capture of a real
  receipt and the server's reading of it have not been verified on device.
  **Save, the rightmost button, may file the draft as a meal or a purchase.**
  It is pressed for everything out of habit, so a draft that Food or Spent could
  also take (no links, no notes, no non-media files) is sent with `autoFile`.
  Once its photos are captioned and its clips transcribed, the server classifies
  it, and if it is clearly a meal or a purchase moves it there under the same id
  (`backend/journal/refile.py`); anything uncertain stays in the journal. Replayed
  uploads after the move are still acknowledged, and Transfers does not report
  the moved entry as removed. The flag, the request body and the tidy rule pass
  the portable Swift tests, and the composer passed in the iPhone simulator; the
  server's sorting of a real photo has not been verified on device.
- **Workout** (the third Capture page) is the desktop's workout log: one set or
  activity per line ("bicep curls 20, 10" in lb, "squats 10" bodyweight, bare
  "20, 10" for the selected pill, "walking 30" minutes), recent-exercise pills,
  and the last four workouts with Rate / location. Lines are checked on the phone
  with the server's rules (`WorkoutEntry`, a port of `quick_entry.parse_entry`),
  saved on the device, and uploaded in order with a device-minted id and the time
  they were logged, so a replay is a no-op and sets done offline still group into
  the workout they belong to. Rating and location need the server.
- **Sleep in Capture → Daily** shows seven nights of asleep/awake bars; tap a
  night for duration, recorded interruptions and sleep efficiency (continuity,
  not a subjective quality rating). Missing or in-bed-only readings remain
  unknown. The last response is cached offline and dates roll forward without
  treating missing nights as zero sleep. Health workouts automatically enter
  the workout log; bodyweight is backfilled in kg with the user's historical
  140 cutoff, preserving manual corrections. New weight inputs are labelled kg.
  Night selection and cached readings after relaunch passed in the iPhone
  simulator; real Health recording is not yet verified on device.
- **Apple Health sync** (Settings → Apple Health, off until turned on). Reads
  every Health type the app has a unit for -- sleep stages, workouts, exercise
  minutes, steps, heart rate, HRV, vitals, body, nutrition, symptoms -- through
  HealthKit anchored queries, and posts them to `/api/apple-health/sync`. The
  Watch needs no code for this: it syncs into the phone's Health store. Each
  type's anchor moves only after the server acknowledges the page, so an
  interrupted pass resends at most one page, and the server upserts by
  HealthKit UUID. Daily totals of cumulative types (steps, exercise minutes,
  energy) are computed by HealthKit's statistics query on the 4am day and sent
  separately, because summing raw samples double-counts phone + Watch; the last
  three days are recomputed every pass. Runs inside the normal sync pass and is
  due for a background pass every three hours. The catalog's units are checked
  on the simulator (`HealthKitSourceTests`); reading real data with permission,
  and the permission sheet itself, are not yet verified on device. Background
  delivery (being woken when the Watch syncs) is not implemented.
- **Location trail** (Settings → Location → Record where I go, off until turned
  on). Needs **Always**, which the app now declares
  (`NSLocationAlwaysAndWhenInUseUsageDescription`, `location` background mode)
  and asks for; the section says what is missing (While Using, denied, Precise
  Location off) and links to iOS Settings. Adaptive: visits and
  significant-change monitoring all day, live GPS only while Core Motion says
  walking, running or cycling, and cheaper live updates (~100 m accuracy, a
  point every 150 m) while it says automotive -- train, bus or car, which a
  significant-change wake alone left as one point every twenty minutes
  (`TrailPolicy`, `LocationTracker`). With Health
  sync on as well, a workout's recorded route -- the Watch's own GPS, phone or
  no phone -- joins the trail from the last 30 days on (`WorkoutRoute`,
  `HealthKitSource.routeStream`), thinned like the phone's GPS and keyed by
  route UUID so a resend upserts. Points queue
  in a JSON-lines outbox and post to `/api/location/points` in batches, on their
  own when enough piles up and inside every sync pass; the server draws a map of
  each day for the web Journal feed (`backend/location/`). Core logic tested in
  `LocationTrailTests`; the Settings flow passed in simulator
  (`testLocationTrailAsksForLocationAndExplainsTheAnswer`). Background wakes,
  the Always upgrade prompt and battery cost are not yet verified on device.
  Each fix also carries Core Motion's current activity, which is how the
  server tells a commute by bike from one by car.
- **Places, Home & Work** (More → Places, or Settings → Places, Home & Work;
  `PlacesScreen`). The server's saved places and the dated Home/Work periods
  over them (`backend/place_roles.py`): add or edit a place with "Use current
  location", set Home or a Work from a date, edit or remove a period in the
  Home/Work history, and see the last eight weeks: office days of recorded
  days, average commute each way and how it was made, and a bar per weekday.
  The snapshot is cached, so the screen and the geofences work offline; edits
  need the server. While the trail is on, the current Home and every current
  Work are watched with `CLMonitor` (`RegionPlan`, at most 20, radius at least
  100 m), and each stay inside one becomes a `region` trail point whose exit
  updates the same id (`RegionLedger`). The server moves that day's recurring
  work occurrence to the real arrival and departure, or creates an
  "At <place>" event, and stops touching a day once it is edited by hand
  (`backend/location/work_calendar.py`). The Journal feed shows a card per
  recorded day: the server's map, time at Home and Work, and each commute.
  Core logic tested in `PlacesTests`; the Places screen offline passed in
  simulator (`testPlacesOpensOfflineAndSaysEditsNeedTheServer`). Geofence
  events, relaunch on an exit and the day card against a real server are not
  yet verified on device.
- Weather. The Entry page shows the conditions now at its top left; tapping them
  shows feels-like (Open-Meteo's apparent temperature: wind chill and humidity),
  wind and gusts ("windy" from 30 km/h sustained or 50 km/h gusts), and whether
  the sun is up. Daily has the full card: now, sun times, hour by hour. The last
  forecast is cached so it shows offline. With location permission, the Capture
  tab takes a fix when shown and sends it to `POST /api/lifestyle/weather/location`,
  so the forecast is for where the phone is.
- Weather on entries. Save and Food attach the fix if it is under
  15 minutes old; Save never waits for GPS. The server's entry-weather sweep
  (`backend/weather/entry.py`, woken by each save) looks the weather up for the
  entry's own place and capture hour, so an entry saved offline still gets the
  weather from when it was written. The Journal list shows it on server entries
  (from the replica) and on meals (asked through `GET /api/food/<id>` for a day
  after saving, at most every ten minutes).
- Offline typed journal entries. On the phone, **Transcribe** and **Record**
  add clips to the Capture tab's draft; stopping keeps the clip there, and
  only **Save** turns the draft into one entry. Clips upload through the
  recordings route under that entry's id, in recorded order, so the server
  appends Transcribe clips' words after the typed text. Both modes retain the
  original mono AAC file. The draft (text, links, clips, photos, files)
  survives relaunch and is kept until saved or discarded: **Discard draft**
  (the trash icon, bottom left) asks first, then removes all of it, bytes
  included. A clip cut off by a kill is kept and marked interrupted.
  The Watch still saves each recording as its own entry. Clip uploads use the
  foreground session, not the background recording uploader.
- Photos (camera or library) and arbitrary files attached to an entry,
  staged into the same draft and uploaded after the entry is
  created, each under its own client-minted attachment ID. Passed in
  simulator for the library picker; the camera needs a device.
- **Live Photos and videos on a journal entry.** Choose photo offers Live
  Photos and videos as well as stills (`preferredItemEncoding: .current`, so
  the original file arrives rather than a re-encoded copy), and Take photo
  can record video. A Live Photo is one attachment: its still and its clip
  are exported from the picked object itself (`MediaImport.export`, no
  photo-library permission) and staged side by side (`CaptureStore.stageLivePhoto`).
  In the feed it carries a Live Photo mark and plays in a `PHLivePhotoView`
  once its clip has been fetched from `/api/journal/attachments/<id>/motion`;
  an uploaded video shows the poster and length the server read off it with
  ffmpeg, and streams rather than riding the bulk media sync.
- **Every photo and video keeps the date it was taken.** It is read on the
  device (EXIF with its offset; a movie's QuickTime creation date) and sent as
  the upload's `capturedAt`; the camera's photo is written with the metadata
  the camera produced instead of through `jpegData`, which stripped it. An
  entry with no words, clips or links — only pictures and videos — is dated by
  the earliest of them (`CaptureStore.entryDate`), so an old photo lands on
  the day it was taken; anything with words keeps the time it was written. The
  feed says "taken …" when that is a different day from the entry's.
- **Videos and Live Photos upload in the background.** Once everything else in
  the capture has landed they are handed to a background `URLSession`
  (`JournalBackgroundUploader`) that keeps sending after the app is closed;
  `BackgroundUploads` records what the server answered, and the outbox only
  marks the capture synced after validating that answer as it would an inline
  one. A force-quit cancels the system's uploads, which the next launch
  notices and hands off again. Core logic passed in `LiveVideoCaptureTests`;
  the feed's Live Photo mark, taken date, poster and length passed in
  simulator (`testJournalFeedShowsMediaInsideTheCalendarBorder`). Picking a
  real Live Photo or video, the camera's video, Live Photo playback and a
  background upload finishing with the app closed are not yet verified on
  device.
- **Take Photo from the Action Button** (iPhone): Settings → Action Button →
  Shortcut → Lunaschal → Take Photo. A press opens the app on the camera, even
  from a cold launch; the photo goes into the Capture draft exactly as the
  composer's Take photo would, and closing the camera leaves you on Capture →
  Entry to add words or press Save, Food or Spent. One photo per press. It is an
  App Shortcut (`App/QuickPhoto.swift`), so it is in Shortcuts and Siri too. The
  intent and the tab switch passed in simulator; the button itself and the
  camera have not been verified on device.
- **The iPhone is portrait only**; the iPad still turns every way. Passed in
  simulator (both). Full-screen video on the phone no longer rotates either.
- **Food** (bottom middle, between Discard and **Save**) files
  the same draft in the food log instead: text, photos/videos and clips, under
  client-minted meal and media IDs. A photo's original capture time dates the
  meal locally and on upload; without photo metadata it uses the save time.
  YouTube links stay in the composer for the next journal entry, and the
  button is disabled while a non-media file is attached. Clips go through the
  food recordings route, which transcribes each one into the meal's note.
  Passed in simulator offline; uploading to a real server is untested.
  The YouTube field's Paste button validates and adds the copied link in one tap.
  Pasting images into the entry text box stages them as photo attachments;
  existing words stay intact and the images survive closing the app.
- **Editing a server entry or a meal** (Journal → open it → Edit) offers the
  Capture tab's own buttons: Transcribe, Record, Take photo, Choose photo and
  Attach file, plus YouTube links for a journal entry. What they make waits in
  a draft of that entry's own (`draft-<entryID>.json`, beside the composer's,
  which is never touched) and survives a relaunch; Save turns it into an
  _addition_, a capture with `entryID` set that uploads under the existing
  entry through the same replay-safe routes, while changed words go through
  the replica's revision-checked outbox. Cancel discards what was staged. Meals
  are replicated (`food_entries`, `food_media`) and their dish, place and notes
  are editable; Attach file is limited to pictures, videos and audio there.
  Passed in simulator offline (library photo onto an entry); uploading an
  addition to a real server is untested.
- **Editing an entry still waiting to sync** (Journal → open it → Edit, top
  right, where Edit sits for server entries and meals too) changes its words
  on the device before they are sent. Only while the server certainly has none
  of it: creating an entry is replay-safe there, so a re-send after a create
  that landed is ignored and later words would be lost. Each send marks the
  capture `mayBeOnServer` first; only a create that failed before connecting
  (no network, host not found or refused, as `JournalAPI` marks it) puts it
  back. A timeout locks it, since the request may have arrived; that entry is
  edited like any other once it has synced. Typed journal entries only, not
  meals or recordings, and not their attachments. Passed in simulator offline;
  the offline-retry path is covered by `CaptureEditTests` only.
- Saved morning briefings show a Server oddities button when a report is present.
  It opens a large sheet with expandable explanations and selectable log text,
  using the cached message so past reports remain readable offline. iOS sheet
  verification requires the simulator; Linux tests cover report extraction.
- Chat works like the desktop's: today's one conversation, the streamed reply
  with its steps and reasoning, sources, Markdown, New chat / Clean slate, the
  delegate's editable confirm cards (calendar, calories, food, recipe, recipe
  link, flashcards, names for screenshot runs), "flashcard this" drafts, the day's to-do bar (tick, rename,
  dismiss, send to the permanent list), and photos. Typing and photos need the
  server; a voice message doesn't: stopping the recording queues the clip
  (with any typed words and staged photos) in the sync outbox, and the server
  transcribes and answers it when it lands. A reply that outlives its stream is
  picked up by polling, as on the desktop. Passed in simulator, offline and
  against a local test server with a stand-in model; not yet verified on device.
- Journal → Context (the speech-bubble page right of Calendar; the bubble
  fills while any are waiting, and the Journal tab is badged with the count)
  offers journal-context cards for today's and yesterday's image/audio-only
  entries, filled to three from older entries when needed. Today's also head
  Capture → Daily as "Needs context" and count in the Daily badge; a capture
  still on the device is judged there before it uploads (`JournalContextToday`
  in LunaschalCore; a Capture-tab Save, which may become a meal or a purchase,
  is not) and can be answered once the server lists it, about two minutes on. The server owns
  the daily batch and permanent dismissals, shared with the web. Each sheet
  previews photos and plays audio, accepts typed context, and stages transcribed
  recordings on the original entry. Typed saves and dismissals need a connection;
  recording clips persist locally and queue for upload on Save or Close.
  Failed saves retain the words and clips. Original entry dates are preserved.
  Three iPhone simulator tests cover save/dismiss, failed-save recovery, and
  recording/relaunch/offline queuing; physical-device behavior is unverified.
  The web shows the same cards in Chat.
- Chat has a Code page (the switch in its title bar) for the server's local
  coding agent: start a task, approve or revise its plan, answer its
  questions, review the diff file by file and the test run Lunaschal measured,
  then push the `agent/<id>` branch and open a PR. An interrupted or failed
  task can be continued or finished: Finish has the server commit and test
  what a build got done (ready to push), and closes anything else with its
  transcript kept. A question can end in a GitHub issue: ask the agent to
  file one and it does, from the server (at most three per task); each issue
  it filed is a link beside the PR, a line in the transcript and a push.
  The Chat tab's badge counts
  plans and questions waiting. A tapped notification opens the task. The app
  is signed for push; delivery needs the server's APNs key (docs/code-agent.md).
  Passed in simulator with the `-codeFixture` demo data; notifications and a
  real agent are not yet verified.
- Chat shows the coach's cards: yesterday's review under the morning briefing
  (stars, each habit / weigh-in / calorie log / goal as done, missed or
  excused, and Explain, which starts a message naming what was missed so the
  agent can record the reason), the evening check-in's "Tell me about today",
  and a goal period's close with a button to the Todo tab to set the next
  ones. A review's if-then plan for a recurring obstacle is an editable
  `habit_plan` card that sets the habit's cue. Parsing is unit tested
  (`CoachReviewTests`); the cards build in the simulator.
- Habits follow "never miss twice": one missed day is grace and two end the
  streak; a day excused in chat is a ring in the week dots and neither counts
  nor breaks the run; a streak whose grace day is spent shows a hollow red
  flame. Each habit can carry a cue (long-press → Add a cue), and the Habits
  header shows yesterday's rating. Core's `HabitStreaks` runs the backend's
  own fixture (`backend/tests/fixtures/habit_streaks.json`).
- Coach reminders (Settings → Coach, off by default): turning them on asks
  for notification permission and registers the phone with the server
  (`CoachReminders.swift`). Check-ins, goal rollovers and the learning
  reminders arrive as notifications with lock-screen buttons — Done ticks the
  habit for the day the reminder was about, Log weight / Log calories take a
  typed value, Reply sends a message the agent answers with the app closed,
  Later re-shows it in an hour from the phone itself. "Check-ins and
  reminders" holds the server's switches and what reminders have changed so
  far. Routing is unit tested (`CoachNotificationTests`) and the app builds;
  APNs cannot reach a simulator, so delivery is unverified until a TestFlight
  build after the signing steps in SIGNING.md. Payloads for `xcrun simctl
push` are in `tools/push-fixtures/`.
- Gaming lock (Settings → Coach → Gaming lock): the switch, the weekdays it
  covers, where today stands, and "Unlock without the review…", which takes a
  typed reason (ten characters at least) and can also pause GPU inference. A
  refusal is shown in the server's own words. The normal unlock is the
  `unlock_gaming` card in Chat, which shows the day's provisional rating and
  what is still open. Parsing and card labels are unit tested
  (`GamingLockTests`); the screen builds in the simulator, not verified on
  device.
- Todo opens with Goals: the overarching goal (a block of text) and
  collapsible This week / month / quarter / year sections, each listing its
  open goals (a goal with a daily rule shows its streak and prize) or "Not
  set". A goal opens in an editor; the overarching goal is replaced rather
  than edited, and every change — add, edit, end — queues in the same outbox
  as the to-dos and leaves a journal entry on the server, dated when it was
  made. Daily rules and prizes are set up in Chat. Core logic is unit tested
  (`GoalsTests`); the screen builds in the simulator but has no UI test yet,
  since the offline UI tests have no server to load goals from.
- Todo is the desktop Lifestyle tab's tasks card: up to ten daily habits (tick
  for today, add, rename, reorder and delete under Edit), each showing its
  last seven days as dots and its running streak (Core's `HabitStreaks`, the
  server's `backend/habit_streaks.py`, recomputed the moment a tick is queued;
  an unticked today doesn't break it), above the To-Do and
  Archive lists, ordered and filtered as on the desktop (soonest due first,
  then priority; a repeating to-do hides until it's near due). A to-do opens
  in a form for title, notes, due date, repeat, priority and list; swipe to
  archive or delete. The tab's red badge counts open To-Do items due today or
  overdue (4am day; archived ones and daily tasks don't count). Every change
  works offline: it shows at once and waits in a sync outbox, sent in order on
  the next pass. A daily-task tick carries the 4am day it was made on, so one
  sent after the rollover still counts for that day, and a daily task created
  offline carries its own id, so a resend can't add it twice. A change the
  server turns down (an eleventh habit, say) is dropped and said in the tab.
  Passed in simulator offline (including the badge, a relaunch with changes
  waiting, and a tick's streak); not yet run against a server or verified on
  device.
- Safari extension (`Safari/`, the `LunaschalSafari` web extension, the same
  `content.js` and `lib/` as the desktop's `extension/`): fills job applications
  on the job's own site, from a bar on the main boards' candidate pages
  (Greenhouse, Lever, Ashby, Workday, iCIMS `/jobs/`, SmartRecruiters, Workable,
  BambooHR `/careers/` and `/jobs/`) or anywhere from Safari's extension menu.
  Every request goes through the app (`ApplyBridge`, native messaging), which
  adds the sign-in from the `group.com.lunaschal.mobile` App Group; the token
  never reaches page scripts. It never submits a form. Unit-tested (Core's
  `ApplyBridgeTests`, the shared extension modules in Vitest) and checked in the
  device archive; **not verified on device**, and an unsigned simulator build
  has no App Group, so there it can only ask to sign in. Unverified until a
  device run: Safari's `chrome.*` namespace, native messaging, `DataTransfer`
  for the resume, and the content script's dynamic `import()` of `lib/`.
- Home Screen widgets (`Widgets/`, the `LunaschalWidgets` extension): **Habits**
  ticks today's habits from the Home Screen with their streaks and week, and
  **To-Do** completes open to-dos, due ones first, each in small, medium and
  large. They read a snapshot the app keeps in the `group.com.lunaschal.mobile`
  App Group and refresh it from the server with the app's shared sign-in; a tap
  is queued there, shown at once, sent by the widget if it can be, and moved
  into the app's own outbox on its next pass if not. Habits untick at 4am from
  the snapshot's history, without waiting for a refresh. The rules
  (`TodoWidget.swift`: merging the app's and widget's copies, folding a send in
  once, the shared queue's locks) are covered by Core tests; the extension
  builds in simulator, but an unsigned build has no App Group, so the widgets
  there only say to open the app. Not yet verified on device.
- More → Email (a tab on iPad) is the server's mirrored mailbox: filters,
  search, paging, and messages in a script-free, network-free web view whose
  images load only when asked, from the server's copies. The last page and the
  messages opened are kept for offline reading; the mailbox is not replicated.
  When a provider refuses the sign-in (Google's test apps do after 7 days) a
  banner and a badge appear, and Reconnect signs in again in a browser sheet.
  Settings → Email notifications is this phone's own switch.
- More → Jobs is the desktop Jobs tab's triage feed: the same postings in the
  same order, sortable Best match or Nearest. **On iPhone it is a deck**, one
  posting to the screen, "Worth a look" first: swipe right (or tap Queue) to
  build a tailored resume in the background, left (or Dismiss) to drop it. The
  card scrolls, and only a mostly-sideways drag past a third of its width, or
  a flick, decides — so reading a long card never throws it away. Each card
  shows the fit, salary, commute, keyword match, the model's summary, every
  flag with its detail and the matched and missing keywords, and then, below
  the summary, the whole posting formatted as the board wrote it: headings,
  lists, bold and links. The server rebuilds that as Markdown from the board's
  stored HTML (`descriptionMarkdown` on `GET /api/jobs/<id>`, see
  `backend/jobs/posting_text.py`), and the phone keeps each one it loads so it
  reads offline afterwards; until then the feed's 600-character excerpt shows. **Undo** brings the last
  card back by queuing the opposite decision (`unqueue`, or dismiss with
  `dismissed: false`), which replaces an unsent decision in the outbox or
  follows a sent one; the server refuses to unqueue an application that has
  already gone out. On iPad the feed stays a list grouped Worth a look / The
  rest, with Queue and Dismiss as buttons and row swipes. A decision takes the
  card away at once and waits in a sync outbox, sent in order on the next
  pass; one the server turns down is said on the screen. The last feed loaded
  is kept, so it still reads offline. Passed in simulator offline (iPhone deck
  and iPad list); not yet run against a server or verified on device.
- Jobs → Applications is what has come of a Queue: ready to send (newest
  first), still being built (or why the worker gave up), and sent. Archived and
  closed applications stay in the web's Archive. An application opens on its
  resume review: the summary, then every bullet on the resume, with a reworded
  one shown over your original wording and anything the rewrite says that the
  original never did — a number, a capitalised or symbol-bearing name (Kafka,
  C++), a verb like "led" — flagged. That check is Core's `NewClaims`, not a
  model, and it over-flags on purpose. Fix the wording edits the summary and
  bullet text (the server keeps company, role and original); Get the PDF
  downloads it under the server's filename for the share sheet, so it can be
  saved to Files and picked by a job site's upload button; the Answer Kit
  answers a pasted list of the form's questions with tap-to-copy answers, each
  saying whether it came from the profile, a saved answer, or was written for
  this job; Mark as sent locks the resume. Changes go straight to the server
  and are followed by a fresh read; the last list and each application read
  offline. Passed in simulator offline from the fixture; not yet run against a
  server or verified on device.
- Jobs → Profile edits the master profile every tailored resume is built
  from: contact and links, the standard answers forms ask for, roles and their
  accomplishments (add, reword, reorder, delete), skills, education and saved
  answers. Feed preferences stay on the web. Edits go straight to the server,
  with no outbox — the desktop edits the same document, and a replayed phone
  edit would undo it — and each is followed by a fresh read; the last copy is
  kept for reading offline. The feed shows how old the profile is once it
  passes 30 days, and a local notification (`ProfileReminder` in Core, asked
  for the first time Jobs opens) fires the morning 30 days after the last edit
  and weekly after that, rescheduled on every read including a full sync's, and
  never while the job search is paused. Its tap opens the profile as a sheet
  through `lunaschal://job-profile`. Passed in simulator offline from the
  fixture; editing against a server and the notification itself are not yet
  verified on device.
- More → Writing (its own tab on iPad) is the desktop Writing tab's chapters,
  notes and discussions, over `/api/writing` and the Chat tab's routes. Whole
  books are kept on the phone by `WritingStore`, one file per document, and
  not in the replica. Text reaches that file within 0.4 s of typing stopping and
  whenever the screen or the app goes away, so a failed save, an offline phone
  or a killed app costs nothing; the status reads "On this phone" until the
  server has it. Reading, editing, renaming and new chapters and notes work
  offline. New books, deleting, reordering, pins, goals and discussions need
  the server, and say so. Every save names the revision it was edited from: if
  another device moved on, or deleted it, the text is held and the author chooses
  between keeping theirs, a copy, or the server's. Chapters and notes both have
  history with Restore. The editor is a `UITextView` with find, undo, a keyboard
  bar and the cursor put back on reopening; the side panel (a column on a wide
  iPad, a sheet on iPhone) shows notes or the chapter's discussion. The mic
  records a clip kept with its place in the text, which moves as typing continues,
  and transcribes through `/api/transcribe`; a clip waits offline, and its audio
  goes only once the words are on disk. Chapters show words, and the book shows
  net words today across devices against an optional goal.
  A discussion is an ordinary chat conversation the server knows belongs to
  the book, so typed turns stream through `/api/chat/stream`, a spoken turn
  queues in the Chat tab's recording outbox and is answered by the server, and
  what the agent proposes arrives as editable confirm cards. One opened from a
  chapter knows which, and the agent can propose adding to it or replacing a
  quoted passage, never rewriting it. Selecting text in a chapter offers
  "Discuss rewrite" (in the edit menu and on the keyboard bar): it opens a
  discussion about that passage in a sheet, with the passage kept in view, and
  the rewrite arrives as a card that replaces exactly those words. Chapters,
  notes and discussions have Rename and Delete in their swipe menus (a book has
  Settings and Delete); renaming a chapter or note works offline, while
  discussions need the server. The book's Canon section links imported Fandom
  wikis to it, searches them and reads a page with its attribution, and can
  start an import from a wiki's address — online only, since a dump is far too
  big for the phone. Edit-menu offering passed as an app unit test; swipe
  rename/delete, the passage sheet and canon search passed in simulator against
  the fixture.
  Screens, offline editing, relaunch survival and the conflict choices passed in
  simulator against a fixture, and the app's decoding and sync passed against
  real responses from the Flask routes. Not yet run over a network against a
  server, or verified on device: dictation and a hardware keyboard in particular.
- Learning (More → Learning) is the desktop Learning tab's Review, Queue and
  Browse over the same `/api/learning` routes, filtered by folder and tag.
  Review runs the desktop's two passes: answer each due card (typed, or
  spoken with the mic button, which records and hands the clip to the server,
  which transcribes it, tidies the transcript and grades it) or Flip past it, then see each answer beside the
  card's with the server's claim-by-claim grade, polled in as it lands, and
  rate it with the suggestion highlighted. Each answer is saved as it's given,
  so leaving mid-session resumes it; ratings reuse the attempt id as the review
  id, so a resend can't advance the schedule twice. Queue approves (with the
  near-duplicate prompt: keep both, replace the old card, delete the new one),
  regenerates with a direction, or denies. Browse edits tags in place and
  wording as a revision, and deletes. The More row's badge counts cards due.
  It needs the server for everything; there is no offline queue. Card chat,
  verification, brain-dump creation and folder management remain desktop-only.
  Speech mode is a switch in More → Settings → Learning: answers given with it
  on carry a spoken summary of what was missed, read aloud once on the results
  through the server's `/api/tts`, with Replay. Opening it without a server passed in simulator; the
  server-backed flows, including the microphone, have not been run against a
  server or on device.
  Debug builds launched with `-learningFixture` swap the server for an
  in-memory stand-in with sample folders, tags, due and queued cards and a
  word-match grader, so the screen can be seen without one; a UI test runs a
  whole review against it.
- Review cards: on the iPad notebook, the menu beside the picture button holds
  the notebook's YouTube video and a **For review** switch, kept per notebook.
  Saving with it on files the entry as usual and sends `forReview`, and the
  server makes a learning card in the built-in For review folder, first due at
  the next 4am. It has no back side: in Review its pages are stacked down one
  scroll with Again/Hard/Good/Easy after the last, rated straight from there
  with no answer and no grade, in the same deck as every other card. Menu,
  switch and reading/rating against `-learningFixture -learningReviewCard`
  passed in simulator (iPad and iPhone); not yet run against a server or
  verified on device.
- Offline YouTube links attached to an entry (any number per entry), with
  optional commentary kept separate from the attachments. A link-only entry has
  an empty text body, just like the web composer. Drafts and stable entry and
  per-link attachment IDs are preserved. Entry creation
  precedes link import; retry validates every acknowledgement. The server keeps the original capture timestamp and
  reuses its existing YouTube import pipeline.
- Any other web link attaches the same way and is sent as a `webpage` attachment.
  The user's logged-in Chrome prints it to PDF through the browser extension, so
  the feed shows a waiting state, then the archived PDF, or a "Needs login" or
  failed card with Retry. Unit tests and the composer's UI test passed in
  simulator; the feed's UI test is not yet confirmed (its only run was on an
  overloaded simulator) and nothing here is verified on device.
- Native Capture / Journal / Chat / Todo / More tabs on iPhone. iPad has
  Capture, Journal, Chat, Todo, Study, Draw, Library, Jobs, Email, Learning and Settings
  as individual tabs when the window is wide. A compact window (Split View,
  Slide Over) gets the iPhone's five tabs, with Study and Draw at the top of More:
  left to iPadOS, the overflow nested every tab inside its own More list and
  Library showed two back buttons. Journal's toolbar has Sync on the left and a Journal/Calendar
  switch on the right. The Journal page is the desktop's feed: one newest-first timeline
  with inline photos, playable voice clips (desktop WebM clips arrive as an AAC copy),
  videos and YouTube posters, and calendar events' category-coloured borders around the
  entries written during them. Media not already downloaded is fetched and cached when
  online. Calendar is the web's 4am-to-4am day view over the synced events,
  with the web's create, edit and delete (including "This and future" / "All events" on a
  repeating event; Delete is inside Edit), the six category checkboxes on the event's page and
  their colours, overlapping events side by side,
  optional drag editing (the bottom-left button cycles **Off → Move → Resize → Off**,
  starting Off each visit; taps still open events), and shaded
  wake/sleep bands with an editor, plus a reading rail on the right edge showing the
  day's in-app reading (fetched from `/api/calendar/reading/<date>`, cached for offline;
  a fic's chapters read back to back — breaks of 30 minutes or less — share one label, titles wrap to two lines
  and are fitted around event labels so neither overlaps, a tapped title opens in full with each chapter's
  times, and tapping the rail hides them — passed in simulator); changes are saved on the device and replayed in order on the next sync. More
  holds Library, Learning and Settings; the workout log is Capture → Workout. Library opens directly to books and has a
  Library/Folders switch. Library mode sorts from a row of pills: Latest, the site's latest
  chapter date (`latest_activity`, not the download time), then Recent, Added, Title and
  Rating. A pill isn't a filter: it doesn't fill the filter icon and Reset leaves it. Source
  moved to the filter menu. Folders mode lists folders and Unsorted, and each pushes its
  books with a Back button; Sort is in the filter menu there. Both have title/tag search and
  Favorite/Continue-reading filters; there is no tag filter, since
  fics carry hundreds of user tags. The toolbar's refresh calls `POST /api/fanfic/refresh-alerts`,
  which only starts the forums' alerts read and answers at once; the phone polls
  `GET …/refresh-alerts/status` for the summary, so leaving the screen or the app no longer times
  it out (`FicAlertRefresh.wait`). Long-pressing a site's fic calls
  `POST /api/fanfic/<id>/check-updates` (shallow, deep or forced). Both only queue work for the server,
  and new chapters arrive by sync; pull to refresh runs one (`CaptureModel.syncNow`). Opening a
  book that is short of chapters fetches only those after the last one on the device
  (`FicResume.key`), once more from the start if that still leaves it short, and the reader
  picks chapters up as they land, so Next appears in what was the last chapter. A book's rating, review,
  shelf (`fics.shelf`; finished/dropped are the archive, hidden by default) and folders are
  edited through the outbox as `fics` operations, and chapter read marks as
  `fic_chapter_reads` create/delete. Both are last-write-wins
  (`backend/mobile_sync/fic_edits.py`), and a book has at most one waiting edit
  (`ReplicaStore.queueFicEdit` merges). `fic_chapter_reads` and `fic_chapter_reactions` sync
  as their own scope, keyed by chapter id, only when the server advertises them. A like is a
  `fic_chapter_reactions` update (`{ficId, liked, assumed}`); the server pushes it to the forum,
  except an `assumed` one (Open on site). The bottom Next on a forum chapter with no like asks first
  (Like and continue / Continue without liking / Cancel); the top Next, which skips ahead, never does. Re-get chapter calls
  `POST /api/fanfic/chapters/<id>/refetch`, and the Backlog folder reads each book's `backlog` flag. Importing goes through
  `POST /api/fanfic/import` from two places: the share extension (`Share/`, a link shared from
  any app) and Settings → Library downloads → Import a fic. A link sent while the server is
  unreachable waits in `FicImportOutbox`, in the App Group container the two share, and the
  app's sync pass sends it. A **YouTube** link shared the same way goes into the
  Capture composer's draft instead, with no server involved: the extension
  appends it to `SharedLinkInbox` in the same App Group, and the app moves it
  into the draft's links whenever it comes to the foreground. Passed in core
  tests only; the hand-off needs a signed build (an unsigned one has no App
  Group, and the extension says so). Sharing up to 20 images on iPhone or iPad
  sends them as journal screenshots. Original files first enter a durable App Group
  outbox, then upload immediately. An unreachable server (a VPN or MagicDNS
  name not answering yet as the phone wakes) is retried for a few seconds, then
  the images go to a background `URLSession` in the App Group
  (`Shared/ScreenshotBackgroundUpload.swift`) that sends them once the server is
  reachable, without the app being opened; the app's next sync still reconciles
  the outbox, and the server de-duplicates by attachment id. The existing
  desktop screenshot endpoint groups consecutive uploads into one entry until
  other journal activity intervenes; screenshots do not become entry text.
  Grouping follows server arrival order, including offline retries. Timestamps
  record when each image was shared. Core and backend tests cover persistence,
  retries and grouping. Image intake tries alternate representations if a
  source cannot supply its first image format, with data and UIKit-image
  fallbacks; these paths pass simulator unit tests. Sharing from the system
  screenshot preview on a signed device, and the background handoff, remain
  unverified on device (retry and request shape pass core tests).
  Other saved material is grouped
  under Study. Download controls remain in More → Settings → Library downloads.
  Tapping a book opens the reader at its resume point (`ReplicaStore.resumePoint`:
  continue bookmark, then this device's last read, then the server's, then chapter 1),
  or, for a book with no chapters on the device, its page, which downloads it ahead of
  everything else and shows the progress. That page used to stay blank: the opening view
  had nothing in it before it loaded, so its load never ran (fixed; covered by a UI test).
  Debug builds launched with `-libraryFixture` fill the Library with made-up books in every
  download state (on the device, half on it, not on it, a PDF book, one the server can't
  send) and download from an in-app stand-in server slowly enough to watch, so the Library
  and its download states can be seen without a server. Each launch resets them,
  and the reader moves between chapters with Previous/Next, shown above and below the
  text and kept within the chapter's threadmark category. A book with more than one
  category (Threadmarks, Sidestory, Informational…) lists each under its own tab, opening
  on the continue point's tab, and a forum/FFN/AO3/Patreon fic can be asked for its
  latest chapters from its book page and the reader's menu, not only by long-pressing it
  in the library. A chapter shows its pictures — the server's copies, saved with the fic
  (`fic-images/`, cleared by "Remove downloaded media") or fetched on first view — and
  the post's colours, fonts, sizes and centring, with colours lightened as needed to stay
  legible in dark mode (passed in simulator). A post's [SPOILER]s are closed until their
  title is tapped (nested ones open one level at a time), its [ISPOILER]s are blacked out
  until their line is tapped, and a quote keeps its "Name said:" (`ChapterText.swift`;
  passed in simulator). "Re-download all chapters" on the book page, the reader's menu and
  the library's long press asks the server to re-fetch every chapter in place
  (`check-updates` with `force`), which is how chapters saved before the server kept
  spoilers and colours get them. A forum fic whose every chapter has its original post on
  the server carries a "Forum HTML" checkmark on its book page (all
  or nothing: one chapter without it means no checkmark), and until then each chapter that has
  it carries its own; the filter menu has "Forum HTML missing"
  (passed in simulator). The reader's bottom-left menu (no fic-wide updates; those are on the book page) has Text and
  Transcribe commentary (a journal capture carrying `ficID`/`chapterID`: typed text
  is posted as `raw_content` and then linked, a recording links in its upload),
  and Continue and Bookmark. User scrolling is logged as reading spans
  (`ReadingSpans.swift`, a port of `src/lib/readingSpans.ts`), and opening a
  chapter queues it as last read. Both go through `FicActivityStore`. Chapter
  readers create Favorite or Continue-reading bookmarks offline, and
  saved bookmarks can be reopened or removed from a book. Bookmark changes sync
  with the desktop, using replay receipts and conflict checks. A book keeps one
  unsent Continue change: moving the continue point again replaces it (one held
  as a conflict too) instead of waiting for a sync, and still names the server's
  continue point as the one it replaces. If the replaced change was already on its
  way, the newer one is re-pointed at what the server kept when that lands, or at
  nothing if the server has none left. A Continue bookmark removes itself when Next is
  tapped, or at the end of its chapter once the reader has scrolled at least a screen
  there (`ReaderTravel`), since a resume can land near the end without any reading.
  One saved in the last 5% waits for Next. This works before the bookmark has synced;
  an unsent point is dropped along with the server's older one. A removal the server
  refuses is dropped rather than held for review, so the newer point stands. A pending
  create that was already being sent when it was cleared can come back on the next sync.
  A fast flick up shows a button that jumps to the top of the chapter (`ReaderTopJump`).
  Next and end-of-chapter clearing and the jump button passed in simulator; the flick
  speed is not yet judged on a device.
  Native drawing editing is iPad-only.
- Study (iPad-only) contains Documents, Paper previews, newspapers, and Knowledge.
  The iPhone has no Study tab, so none of these are reachable there.
  On iPad, downloaded PDFs and images
  open with Pencil-only annotation, finger pan/zoom, undo, page navigation, and
  per-page ink autosave. There is no Notebook/text editor. Originals remain
  unchanged; ink lives outside download cleanup and is isolated by source ID,
  file version, and page. Export an annotated page as PNG or its editable ink.
  Study annotations currently stay on the iPad and do not sync to the server.
  Replacing a source file preserves the old ink on disk but does not apply it
  to the new document; browsing old-version ink is not yet exposed. Archived
  HTML and video sources retain their readers without annotation.
- Durable per-capture manifests in Application Support, replaced atomically;
  audio lives beside them. A separate SQLite replica stores server records,
  full-text search, sync cursors, and revision-checked journal edits.
- Stable client ULIDs, original capture timestamps, sequential retry-safe
  uploads and server acknowledgement validation. A synced capture's title and
  transcripts come from the replica's copy of its entry, not a request per
  capture; once that entry has been in the replica for a week the capture file
  is removed (meals and unconfirmed Watch recordings are kept). An entry deleted
  on another device marks its capture instead, which is never sent again.
- Persistent recording upload bodies with destination/identity checks and
  SHA-256 verification. Retries reuse the same multipart file and boundary;
  missing or damaged staging is rebuilt from retained audio before sending.
  Staging is removed only after the synced capture state is saved, including
  cleanup recovery after relaunch. Original audio is never removed by this path.
- Authentication through the existing password + display-code login. Only the
  resulting session token is saved, in this device's Keychain. Expired sessions
  pause uploads; offline capture remains usable. The password is not persisted.
- HTTPS only, normally using the existing Tailscale hostname. Redirects are
  refused. Once authenticated, the capture store is bound to that server so a
  settings edit cannot send a backlog to another host. Sign-out removes the
  local session token and retains captures and that binding.
- Cellular text/audio sync enabled by default with a per-device switch. Turning
  it off cancels an in-flight sync; subsequent requests prohibit cellular and
  expensive-network access. Coming to the foreground (and Sync, and a
  background task) runs a full pass. While active, a local change syncs a
  second after the last tap, and every 30 seconds one `POST
/api/mobile/sync/status` asks whether any replica scope has news; only the
  scopes it names are pulled, and outboxes with nothing waiting make no
  request. Screens fetched rather than replicated (To-do, Daily, Workout
  history, sleep) refresh when shown or after their own changes upload. One
  long-lived connection per network setting is reused across passes. Capture upload failures use persisted exponential backoff from 30
  seconds to 30 minutes; Sync retries waiting uploads immediately. Authentication
  failures pause uploads until login, and a capture-specific 4xx rejection
  requires Retry upload. Interrupted foreground attempts recover at the next
  sync with new attempt identities; obsolete completions cannot acknowledge them.
  Cancellation keeps captures pending without increasing failure backoff.
- Local audio playback and export. No automatic deletion of original captures,
  even after successful upload. A 404 on a previously synced entry preserves
  the local original and never recreates the server entry.
- Historical journal download, offline text editing/deletion, and explicit
  conflict resolution. Pending text survives server changes and rebootstrap;
  deleted entries can be saved as a separate new capture.
- Library metadata and explicit Wi-Fi-only text/media downloads. Downloaded
  fics can be searched and read without a server connection. PDF books, journal attachments,
  Study documents, Paper previews/pictures, and newspaper covers have selectable
  media downloads, a 20 GB default media budget, and resumable 1 MB range reads.
  SHA-256 verification precedes availability; original captures live separately.
  PDF books open in PDFKit. The client checks server media capabilities before
  downloading; older servers continue serving their supported collections and
  display an update notice for PDF-book support.
  Bulk database and file work runs on a separate actor and SQLite connection;
  you can browse and capture while downloads run, including after switching tabs.
  After a completed Wi-Fi text download, ordinary sync also fetches incremental
  chapter and reading-content changes using the cellular preference. These passes
  are bounded to five pages and never fetch binary media or start a bootstrap.
  Expired cursors and incomplete first downloads wait for the next Wi-Fi download.
  Existing installations need one Wi-Fi download pass to establish this checkpoint.
- Local PDF, image, audio/video, and archived-article views. Articles use a
  script-disabled WebKit view with remote resources blocked. Knowledge article
  text is opt-in. Archive videos and ZIM packages are not bulk-downloaded.
- Downloaded Knowledge articles are browsable and searchable in Library, with
  infinite scrolling and a selectable plain-text reader. Turning off future
  Knowledge downloads keeps existing articles readable. Markdown source is
  shown as text; remote images and embedded pages are not loaded. This reads
  replicated Knowledge articles, not Wikipedia ZIM packages.
- Paper documents and newspaper covers have searchable Library sections. Paper
  previews open in page order without modifying server ink. Text chapters and PDF
  documents keep device-local reading positions tied to their content version.
- Capture details keep typed originals, server raw text, the matching recording
  transcript, and the current journal entry distinct. Historical entries expose
  their original text and individual attachment transcripts.

The backend accepts optional offset-bearing ISO `capturedAt` on both
`POST /api/journal` and `POST /api/journal/recordings`. On recording uploads it
dates the entry and the attachment. Missing values preserve existing browser
behavior; invalid values are rejected before creating an entry. Retry does not
change the original capture time. Install the accompanying backend change
before using the native client, or an older server will date late uploads by
arrival time.

## Build and verification

Pure persistence, request-format and retry tests run on Swift 6.2 on Linux or Mac:

```sh
swift test --package-path apple/LunaschalCore
```

On a Mac with Xcode 26 or newer and XcodeGen:

```sh
swift apple/tools/make_icons.swift
xcodegen generate --spec apple/project.yml
xcodebuild -project apple/Lunaschal.xcodeproj -scheme Lunaschal \
  -sdk iphonesimulator -destination 'generic/platform=iOS Simulator' \
  CODE_SIGNING_ALLOWED=NO build
```

The `Lunaschal` scheme includes XCUITests for journal capture/search and drawing-page
creation without signing in, terminating the app, and reopening the saved work.
It also includes four native drawing-import tests and two PDF download/reading-position
tests. [Verification at `87c7924`](https://github.com/volodymyrkhrystynych/Lunaschal/actions/runs/37136162108)
passed all eight native tests, 93 Linux / 94 macOS core tests, four signing-helper
tests, Watch compilation, and unsigned device archive inspection in Xcode 26.6.
Run the scheme's tests on an iPhone simulator. Files-provider interaction and
Pencil hardware behavior still need device verification.

`.github/workflows/apple.yml` runs the core tests on Linux and a hosted Mac,
then generates the Xcode project and runs the iPhone simulator test. It requires
no Apple credentials and does not publish anything. It only runs once the
branch is pushed or the workflow is otherwise available on GitHub; creating
the file locally does not run CI.

The bundle ID `com.lunaschal.mobile` is a starting value. Before a signed build,
choose/register the actual bundle ID in the user's Apple team, supply the team
ID, review the generated app icons, and configure distribution signing and App
Store Connect credentials in the release environment. The manual release
workflow exports by default and uploads only when explicitly selected; see
[signing and first installation](SIGNING.md). No signing credentials belong in project files. The 2015 Monterey
MacBook is not required by this build route.

For development login, the server must run with network-mode authentication
enabled and be reached over its Tailscale HTTPS address. This client requires
an actual session cookie from login; a localhost/auth-bypassed response is not
treated as a successful authenticated connection. Do not expose the server
publicly to make CI work: simulator capture tests never contact it.

## Current limits and next stages

- Uploads use an ephemeral URLSession while active or during an iOS-granted
  `BGProcessingTask` window. Background sync can be disabled in Settings;
  iOS chooses when to run it. Expiration cancels work and preserves pending
  captures for retry. Ordinary foreground work stops when leaving the app.
  Applying the server's pages and sending the outbox runs on its own actor and
  database connection (`ReplicaSync`), not the UI's: it used to run on the main
  actor, and with the library worker's long write transactions in between, the app
  froze while it synced. Library pages are fetched 25 records at a time so no write
  transaction is long; children are found through JSON expression indexes; chapter
  lists read an outline rather than every chapter's text; and the reader saves its
  position at most once a second. Settings → Transfers shows the last pass's step
  times and the longest the UI thread was held (`SyncTimings`, `StallWatch`).
  Passed in simulator; not yet verified on device with a full library.
  This is not autonomous background URLSession transfer: bytes do not continue
  after process termination. The existing redirect and cellular checks apply;
  bulk media downloads remain a separate Wi-Fi-only action. Persistent request
  staging currently covers recordings; text and YouTube request bodies are
  rebuilt from capture manifests. Staged recordings use additional device space
  outside the downloaded-library media budget.
- Audio background mode is declared for an active recording, but lock-screen,
  calls, Bluetooth, interruptions, and Tailscale/cellular transitions still
  require device validation. Normal stops finalize the AAC file. After process
  termination, the manifest is marked interrupted; the audio is retained for
  playback/export and explicit recovery. An AAC container killed before
  finalization may not be playable. We do not claim crash-proof in-flight audio.
- Journal initially shows 200 records, with a Load more control; each Library list
  (books and every category) starts with 50 and loads 50 more of the records already
  stored on the device each time it is scrolled to the end. Library search
  filters the selected category and can expand beyond 50 matches. Counts and
  results share the same filter and stable revision/ID ordering. Loading more
  does not contact the server. Attachment imports remain outstanding.
- Downloads continue across tabs while the app is active; leaving the app pauses
  them. Partial files resume
  on the next download request. Selection changes retain existing copies;
  “Remove downloaded media” explicitly clears media copies and partials, while
  retaining capture originals and server records. Individual downloaded files
  can also be removed from their reader. Shared bytes remain until no other
  downloaded record references them; unreadable manifests block removal safely.
  Partial downloads and old content versions remain until whole-media cleanup.
  Future bulk downloads can restore a removed item. Pinning is not implemented.
  Settings → Library downloads shows what the library takes on the device: the
  text of books, chapters and the other library collections as stored in the
  replica, plus media-directory usage including partial downloads. The media
  budget still covers media only. In the book list, a green download badge marks
  a fic whose chapters (or PDF) are all on the device. Passed in simulator.
  File readers distinguish metadata-only, pending, partial, downloaded, and
  server-unavailable states. Server observations persist across relaunch and are
  labelled as the last check; they never hide an existing verified local copy.
  Complete but unverified partial files remain pending verification. These states
  refresh when a library download starts or finishes, including pause/failure.
- Inline chapter images, full newspaper PDFs,
  share extensions, and Paper drawing sync remain outstanding. Bulk requests prohibit
  cellular and expensive connections; actual Tailscale/hotspot policy needs
  device validation. The budget currently covers media, not SQLite text.
- The Watch target now has Record / Transcribe / Stop, persistent recordings,
  interrupted-file recovery, and queued WatchConnectivity handoff. The phone
  copies incoming temporary files synchronously, verifies their hashes, and
  imports them without changing their IDs, times, modes, or prior upload state.
  “Saved on phone” is a separate durable receipt, not a server-upload claim.
  A separate durable server-upload receipt enables confirmed removal of the Watch
  copy. The phone's original is retained. Upload receipt does not mean transcription
  finished or a backup exists. No automatic cleanup occurs. Both receipt stages
  survive restarts, and older imports can request server status without resending audio.
  Watch and iPhone simulator compilation passed in the hosted Xcode 26.6 run.
  Recording lifecycle and paired-device transfers remain unverified.
  A clip that ends under 5 seconds is deleted, whether Stop, a call or a recorder
  failure ended it, with a haptic, a banner and a line on the Log page, and a
  notification if the app is out of sight. A clip the OS killed outright is still
  kept as interrupted, since nothing was running to measure it. The discard on
  Stop, a kept clip and the banner passed in the watchOS simulator; the haptic,
  the notification and a real call interruption need a device.
  WatchConnectivity transfer validation requires paired devices
  ([Apple's transferFile documentation](<https://developer.apple.com/documentation/watchconnectivity/wcsession/transferfile(_:metadata:)>)).
- The Watch has no timers. The pomodoro (Focus 25 / Timeout 10) and the
  Workout 90-second rest timer were removed, along with their alarm
  (`WKBackgroundModes: alarm`), their complications and their Controls. Past
  pomodoro runs stay on the server and on the web Lifestyle Focus card as
  history; nothing new arrives, and the phone no longer relays any.
- The Watch opens on one grid of six tiles: **Work, Leisure, Mix** over
  **Record, Transcribe, To-do**, then the status page. The state that is on is
  filled; tapping another switches to it (tapping the one already on does
  nothing). A switch is written to the App Group for the complications at once,
  then sent to the phone by `transferUserInfo` and deleted from the Watch only
  after the phone replies `activityStored`. The phone's `activity-outbox`
  uploads it to `POST /api/activity-state/switches` under the Watch's ULID, so a
  replay is a no-op. The phone's Capture tab has the same switch, a glyph to the
  right of Daily / Entry / Workout that opens a menu (a menu, not a tap that
  cycles, so brushing it changes nothing). Glyphs (`App/ActivityGlyph.swift`,
  compiled into the app, the Watch and the complications): a briefcase for
  work, a cup for leisure, and for mix a briefcase filled half in each colour on
  a half-and-half disc. The state lasts until the next switch; whichever switch
  was _made_ last wins, wherever it was made, because the Watch's queue can
  deliver an older one late. The Capture menu, and its state surviving a
  relaunch with no server, passed in the iPhone simulator; the grid builds in
  the watchOS simulator; the Watch-to-phone transfer needs paired devices.
- The phone sends the Watch a **glance** (`WatchGlance` in LunaschalCore) as
  WatchConnectivity application context: the current state and how many habits
  are left today, from the same rows the Home Screen habits widget shows. The
  Watch keeps it in the App Group for the complications, and past the 4am
  rollover counts every habit as open again without waiting for the phone.
  Ticks made in the Home Screen widget reach the Watch only when the phone app
  next runs. The application context itself needs paired devices.
- Complications: **State** and **Habits left** (circular, corner, inline) open
  the app on its grid and change nothing. Record, Transcribe and To-do are
  unchanged. The rectangular **launcher** row is To-do · Habits · Record · State ·
  Transcribe, so the three microphones never touch and a tap that lands a button
  off opens something harmless. On a tinted face mix keeps a half-filled disc
  behind its briefcase so it doesn't read as work. Controls are Record,
  Transcribe and To-do. A recording turns its launcher button and Control red,
  and its complication into the elapsed time. Every change reloads all
  complications and Controls. Builds in the watchOS simulator; how it looks on
  the face needs the device.
- Settings checks the actual Foundation Models text-model and locale availability,
  including disabled/ineligible/not-ready states. Generation and local speech
  recognition remain optional later layers. Server transcription is the only
  implemented transcription path.
- Practice and Notebook are intentionally absent from this app's navigation.

Device baseline supplied by the user: iPhone 16 and 2021 12.9-inch M1 iPad Pro
with Pencil 2, both on 26.6.2; Watch Series 7 on 26.6. The app uses APIs available
from iOS 26 and can be built by the hosted toolchain without needing the exact
same patch-level SDK as those devices.

Media-store Linux tests inject a verifier to exercise publication/recovery;
production hashing uses Apple CryptoKit. A known SHA-256 fixture runs on the
hosted Mac. Linux verification does not establish Apple framework correctness.

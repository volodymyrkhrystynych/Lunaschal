# Supported experience and recovery

Capture returns to Entry when selected from another tab. Capture and its Daily
segment show the number of unmet daily requirements: 2,000 calories, a selfie,
and a body weight. Local queued logs count immediately, using the 4am day.
Chat opens its to-do bar when new items arrive and reports a failed list refresh. A bar row linked to a to-do or habit shows where it came from and why, ticks the real one on the server, and has no → Permanent; the briefing's "you keep skipping this" card offers let it go, snooze or break it down (passed in simulator build; not verified on device).

Chat's saved Server oddities reports open in a large sheet with expandable
explanations and selectable log text, including from the offline message cache.
The iOS sheet still needs simulator verification.

Text is coloured by who produced it: typed is blue, speech-to-text of a
recording is teal, and AI-written text (polish, generated titles, structured
notes, chat replies, accepted Writing proposals) keeps the normal colour. Editing
turns only the edited words blue once the server has merged the edit. Covered:
Journal, food, spending, chat, to-dos and the chat bar, Writing (the chapter and
note editor is painted per span), calendar and learning cards. The colours come
from the replica or the API rows, so they work offline. Passed in simulator build
and app unit tests; not verified on device.

The Capture entry text box accepts pasted images as persistent draft photo
attachments, alongside typed text. Standard text paste remains available.

iPad Notes and Newspaper canvases have a 44-point favorites toolbar with Undo/Redo,
all eight native inks, both erasers, selection, ruler and shape/text insertion.
Favorites store color and width and can be added, edited, reordered or removed.
Tap the selected tool to change size/color immediately, with five size buttons
and a slider; the eraser also offers Object/Pixel modes and pixel size.
Pencil double-tap and squeeze use the system preference for eraser/previous-tool
switching or opening tool controls. Physical Pencil gesture delivery remains
unverified on device.
The white drawing page keeps literal black/white ink in dark mode, including
after a system appearance change.
Drag its handle to dock at any edge, or choose an edge in All tools; favorites and
position are remembered locally. This replaces the notebook palette; the older
standalone PencilKit workspace and Study annotation palette are unchanged.

This describes the current development branch. There is no signed
device release yet. Hosted builds verify compilation, persistence, device archive
structure, and selected simulator behaviors; none of the user's physical devices
has been validated. Exact commits and CI results are recorded in the
[implementation tracker](../docs/apple-offline-implementation.md).

| Feature                          | iPhone and iPad                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | Watch Series 7                                                                                                                                                                           | Connection needed                                                                                                                                                  |
| -------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| Typed journal capture            | Saved locally with unfinished draft                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          | Not exposed                                                                                                                                                                              | Upload later                                                                                                                                                       |
| Weather                          | Current conditions on Entry and Daily; each entry's weather in Journal; location fix attached on Save                                                                                                                                                                                                                                                                                                                                                                                                                                        | Not exposed                                                                                                                                                                              | Server for the forecast and the per-entry lookup                                                                                                                   |
| Places, Home & Work              | Saved places, dated Home/Work periods and their history, weekly office days and commutes; Home and Works watched as geofences; a day map card in Journal                                                                                                                                                                                                                                                                                                                                                                                     | Not exposed                                                                                                                                                                              | Cached to view; edits need the server                                                                                                                              |
| Workout log                      | Capture → Workout; sets saved locally and grouped by when they were logged; Rate / location online                                                                                                                                                                                                                                                                                                                                                                                                                                           | Not exposed                                                                                                                                                                              | Upload later; rating needs the server                                                                                                                              |
| Daily health and spending        | Capture → Daily; selfie (flash initially off), weight, calories and CAD spending (one line: category then amount, or a receipt photo/clip saved with Spent in the composer and read by the server); daily totals; swipe to delete calories or spending (a left swipe that starts on a row is the row's, so from Daily the swipe to Entry must start between or outside the rows, or use the switch); saves and deletes queue offline under the 4am day                                                                                       | Not exposed                                                                                                                                                                              | Upload later                                                                                                                                                       |
| Record / Transcribe              | Clips staged in the entry draft until Save; original audio retained; server transcribes                                                                                                                                                                                                                                                                                                                                                                                                                                                      | Durable recording and queued phone handoff; a clip under 5 seconds is discarded with a warning                                                                                           | Phone for handoff; server for upload/transcription                                                                                                                 |
| Food log entry                   | Food: text, photos/videos, clips; staged offline, uploaded later                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | Not exposed                                                                                                                                                                              | Server for structuring/transcription                                                                                                                               |
| Photos and files on an entry     | Camera (photo or video), photo library (stills, Live Photos, videos), Files; staged offline and uploaded after the entry, videos and Live Photos in the background; each keeps the date it was taken, and a pictures-only entry is dated by them; the Action Button's Take Photo shortcut opens straight to the camera                                                                                                                                                                                                                       | Not exposed                                                                                                                                                                              | Server for captions/import                                                                                                                                         |
| Links on an entry                | Offline capture; YouTube and web page links as separate attachments with optional commentary; web pages show as archived PDFs, or a Needs login card with Retry; link-only entries keep an empty body; metadata/import queued                                                                                                                                                                                                                                                                                                                | Not exposed                                                                                                                                                                              | Server for import; archived video is not downloaded                                                                                                                |
| Historical Journal               | Download, search, text edits/deletion, explicit conflicts; a waiting entry's words editable until a send may have reached the server; Edit offers the Capture tab's buttons (Transcribe, Record, photo, library, file, YouTube), queued offline under the entry; desktop-style feed with inline photos, audio, video/YouTube and calendar-event borders; Copy and Share for an entry (text plus its photos) and for any photo, from a press of the card or thumbnail, the photo viewer and the entry screen (passed in simulator)            | Not exposed                                                                                                                                                                              | Sync; downloaded entries read offline                                                                                                                              |
| Books and Study documents        | Text chapters, PDFs, stored articles, image/audio/video readers                                                                                                                                                                                                                                                                                                                                                                                                                                                                              | Not exposed                                                                                                                                                                              | Explicit Wi-Fi download before offline reading                                                                                                                     |
| Reading position                 | Device-local paragraph/PDF page, Continue chapter                                                                                                                                                                                                                                                                                                                                                                                                                                                                                            | Not exposed                                                                                                                                                                              | None after download; no cross-device position sync                                                                                                                 |
| Paper documents                  | Searchable ordered previews; downloaded native pages reopen for editing                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | Not exposed                                                                                                                                                                              | Wi-Fi download of original and preview                                                                                                                             |
| Native drawing                   | A4 PencilKit, local checkpoints, explicit Save to Paper, conflict copies, ink import/export                                                                                                                                                                                                                                                                                                                                                                                                                                                  | Not exposed                                                                                                                                                                              | Local work offline; queued saves need server                                                                                                                       |
| Newspapers                       | Searchable downloaded front-page images                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      | Not exposed                                                                                                                                                                              | Wi-Fi download; full PDFs/annotations remain outstanding                                                                                                           |
| Knowledge                        | Optional downloaded article text and search                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                  | Not exposed                                                                                                                                                                              | Wi-Fi download; no ZIM reader                                                                                                                                      |
| Background uploads               | Opportunistic processing windows with durable retry state                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    | WatchConnectivity transfer queue                                                                                                                                                         | OS scheduling, reachable phone/server                                                                                                                              |
| Storage cleanup                  | Confirmed removal of downloaded copies; originals retained                                                                                                                                                                                                                                                                                                                                                                                                                                                                                   | Confirmed Watch-copy removal after server receipt                                                                                                                                        | Receipt must arrive before Watch removal                                                                                                                           |
| Work / leisure / mix             | Capture: a glyph right of Daily/Entry/Workout opens a menu to switch; queued offline; Watch switches relayed to the server; drawn on the calendar day view as a rail right of reading (work during reading shows as mix)                                                                                                                                                                                                                                                                                                                     | Grid of six tiles: Work, Leisure, Mix over Record, Transcribe, To-do; a switch queues for the phone                                                                                      | Paired phone to log; the switch itself works offline                                                                                                               |
| Watch complications and Controls | Sends the Watch its state and habit counts (application context)                                                                                                                                                                                                                                                                                                                                                                                                                                                                             | Face: State, Habits left, Record, Transcribe, To-do; launcher row To-do · Habits · Record · State · Transcribe (State and Habits only open the app); Controls: Record, Transcribe, To-do | Habits and state from the phone; the face needs the App Group in the profile                                                                                       |
| Apple Intelligence               | Runtime text-model/locale availability check                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 | Not exposed                                                                                                                                                                              | No generation or local transcription implemented                                                                                                                   |
| Share extension                  | Fic imports, draft links (YouTube or any web page), and grouped journal screenshots with an offline image outbox                                                                                                                                                                                                                                                                                                                                                                                                                             | Not applicable                                                                                                                                                                           | Signed App Group; server for uploads; new image flow awaits native verification                                                                                    |
| Chat                             | Today's conversation, streamed replies, confirm cards, to-do bar, photos, voice messages                                                                                                                                                                                                                                                                                                                                                                                                                                                     | Not exposed                                                                                                                                                                              | Server for typing/photos/cards; voice messages queue offline                                                                                                       |
| Chat → Code                      | Chat's Code page: start a coding task for the server's agent, approve or revise its plan, answer its questions, follow its activity, review the diff file by file and the test run, push the agent branch and open a PR; continue or finish an interrupted or failed task; push notifications when it needs you (once the server has its APNs key — see docs/code-agent.md)                                                                                                                                                                  | Not exposed                                                                                                                                                                              | Server for everything; no offline queue                                                                                                                            |
| Todo                             | Overarching + week/month/quarter/year goals; habits with streaks, cues and excused days, To-Do/Archive lists; a dictated to-do (mic beside Add to-do, no confirm step; the server transcribes it in the background); the Watch's To-do tile, which also keeps the clip as a journal entry (passed in simulator, not verified on device); due badge; Home Screen widgets; coach reminders by push; gaming lock settings, override and the end-of-work unlock card in Chat (passed in simulator build only)                                    | Not exposed                                                                                                                                                                              | None; changes and dictated clips queue offline and sync in order                                                                                                   |
| Jobs                             | More → Jobs: the desktop's triage feed (Best match or Nearest); a swipe deck on iPhone (right queues, left dismisses, Undo, the formatted posting under the summary), a list on iPad; Profile edits the master profile (contact, standard answers, roles and accomplishments, skills, education, saved answers), and a local notification reminds you 30 days after the last edit, then weekly. Feed preferences stay on the web                                                                                                             | Not exposed                                                                                                                                                                              | Server to load new postings and to edit the profile; last feed and profile shown offline, decisions queue offline                                                  |
| Email                            | More → Email: inbox filters and search, messages, connection status and Reconnect, its own notification switch; cards in Chat                                                                                                                                                                                                                                                                                                                                                                                                                | Not exposed                                                                                                                                                                              | Server to load mail; last page and opened messages shown offline                                                                                                   |
| Writing                          | More → Writing (iPad: its own tab): a book's chapters and notes kept on the phone (edit, swipe to rename or delete, history with Restore, find, dictation at the cursor, word count and daily goal, conflict choices); its discussions, typed or spoken, with the agent's proposals as confirm cards; select a passage → Discuss rewrite, answered by a card that replaces just that passage; Canon: link, search and read Fandom wikis (crawled by the desktop extension); Chaos Gacha (ticket + category per roll) and Celestial Grimoire (points per 1000 words, rolls from your own list or the imported compendium, which is searchable), each switched on in Book details, with reroll history — passed in simulator                                                                                             | Not exposed                                                                                                                                                                              | None to read, edit or create chapters and notes; server for new books, delete, reorder, pins, goals, discussions, canon and rolls; clips and voice messages queue offline |
| Calendar                         | Journal → Calendar switch: the web's phone day view (4am–4am timeline); view, create, edit, delete and drag events offline (bottom-left button: Off → Move → Resize → Off; starts Off each visit); a new event on today ends now; Transcribe on the description (clips queue offline, and an event with a clip can be saved untitled, its title written by the server); category checkboxes and colours; wake/sleep bands; reading rail (in-app reading; one label per fic session, tap a title for it in full, tap the rail to hide titles) | Not exposed                                                                                                                                                                              | Sync; changes queue offline and replay in order                                                                                                                    |
| Learning                         | More → Learning: Review (typed answers, or spoken ones that move to the next card on Stop while the server transcribes and grades the clip; Again/Hard/Good/Easy; retire a card; resumes where left), Queue (approve, regenerate, deny), Browse (edit wording/tags, delete); review cards from a notebook saved For review (pages stacked, then rated); folder and tag filter; More badge for due cards; speech mode in Settings                                                                                                             | Not exposed                                                                                                                                                                              | Server for everything; no offline queue. No card chat, verification, brain-dump or folders management                                                              |
| Food, Lifestyle                  | Use the existing web app; native Food is Food, plus meals in the Journal feed whose dish/place/notes can be edited and media added offline; native Lifestyle is Capture → Daily only                                                                                                                                                                                                                                                                                                                                                         | Not exposed                                                                                                                                                                              | Existing web app requirements apply                                                                                                                                |
| Practice and Notebook            | Intentionally omitted from native navigation                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 | Not exposed                                                                                                                                                                              | Existing Linux/web app remains available                                                                                                                           |

Journal → Context (right of Calendar) is an endless feed of every entry still
waiting for words, answered in place card after card (the server's
`/context-prompts/backlog`, paged as the end scrolls into view), so the whole
backlog can be cleared in one sitting; the web keeps its server-selected daily
batch, and dismissals are shared. iPhone and iPad can preview the original
photos/audio, type context, or attach a recording that the server transcribes
into the original entry without changing its date. A screenshot run's card also
offers its calendar event's categories: Suggest (or leaving the text box) asks
the model from the words and the screenshots' captions, the chips are
pre-ticked for confirming, and a hand tick is never overridden; none ticked
leaves the run to the server's classifier. Loading, typed saves, suggestions
and dismissal need the server; staged recordings survive relaunch and queue
offline on Save or Close, and tags for a recording-only answer go through the
calendar's offline queue.
Today's wordless photos and recordings also head Capture → Daily as "Needs
context", counted in the Daily and Capture-tab badge (the Journal tab is badged
with everything on the Context page); one still on the device counts before it
uploads and can be answered once it has, in a sheet holding the same card.
Four iPhone simulator tests cover the feed with suggested tags, failure
recovery, recording persistence across relaunch and the Daily to-do, all
passed in simulator.
Physical-device microphone and background-upload behavior remain unverified.

Capture → Daily includes a seven-night sleep graph with selectable nights,
recorded interruptions and sleep efficiency, using cached readings offline.
Health sync automatically logs workouts, rated from their heart rate (or
energy when there is none) and marked "from Health" until rated by hand, and backfills bodyweight in kg;
manual weight corrections take priority. Real Health recording and background
delivery still require device verification.

The iPhone tabs are Capture, Journal, Chat, Todo, and More. More holds Library,
Jobs, Email, Writing, Learning and Settings; the workout log is Capture → Workout. Chat is the desktop's Chat
tab, and Todo is the tasks card from the desktop's Lifestyle tab (see README.md).
iPad exposes Library, Jobs, Email, Writing, Learning and Settings as individual tabs alongside
Capture, Journal, Chat, Todo, Study and Draw in a wide window. A compact window (Split View,
Slide Over) gets the iPhone's five tabs with Study and Draw at the top of More, because
iPadOS's own More overflow nested each tab's navigation and showed two back buttons
(passed in simulator with a forced compact width). It hides the tab bar while a drawing,
a notebook (Capture → Notes / Newspaper) or a Study annotation is open, so its toolbar doesn't overflow;
native drawing creation/editing is iPad-only, and so are Paper previews, since they live under Study.
A notes notebook never moves sideways — pages turn and are added only from the toolbar — and a
newspaper notebook is one continuous scroll fitted to the width; both passed in simulator
(`testNotesPagesDoNotTurnWithASwipe`, `testNewspaperScrollsAsOneColumn`, portrait and landscape), and neither
has been verified on device — in particular how a finger and a Pencil share the page.
Pinch-to-zoom on a notebook is off until Zoom is switched on in the editor's More menu
(beside For review), so a stray palm cannot zoom the page; it resets to off each time a
notebook opens, and switching it off returns to the fit. Passed in simulator
(`testNotebookZoomIsOffUntilSwitchedOn`); not verified on device with a real palm.
Ink not yet reported by PaperKit survives an added page, a page turn and Save (AppTests
`…KeepsInkTheCanvasHadNotReported`); Notes reopening from the entry draft and saving with
it passed in simulator (`testNotesComeBackFromTheEntryDraftAndSaveWithIt`). A newspaper
re-save replacing its earlier entry is covered by core and server tests only; real Pencil
timing and the replacement against a live server are unverified on device.
Library is books-only and switches between two views. Library sorts from a row
of pills (Latest, the site's latest chapter date, then Recent, Added, Title and
Rating), and picks a provider (site or file type) from the filter menu. Folders
lists the desktop's folders plus Unsorted, each opens with a Back button, and
Sort is in the filter menu there. Both have title/tag search and bookmark filters
(no tag filter: fics carry hundreds of user tags). The toolbar's refresh asks the server to read the
forums' alerts and queue those fics; long-pressing a fic from a site queues it
for an update, or a deep re-read of edited chapters. Both need the server, and
the new chapters arrive with the next sync. A fic is imported by sharing its
link to Lunaschal from Safari or any app, or by pasting it into More → Settings
→ Library downloads → Import a fic; either way the server imports it (the three
forums, FanFiction.net, AO3, Patreon), and a link shared while the server is
out of reach waits and goes with the next sync. Sharing any other link (a YouTube video or a web page) instead
adds it to the Capture composer's draft, without the server. Sharing images on
iPhone or iPad now queues original screenshots and uploads them to the desktop's
grouped screenshot journal endpoint. Consecutive server arrivals share one entry;
other journal activity separates them. An unreachable server is retried briefly,
then the images go to a background upload that sends them once the server answers;
the app's next sync reconciles whatever is left.
This image path has core/backend test coverage; native share-sheet verification is pending.
The earlier link share extension passed its
build and archive checks only: it needs a signed build to reach the shared
sign-in, so it is not yet verified on a device. Opening a book
resumes it the way the desktop does (continue bookmark, then last read, then the
first chapter), with the chapter list one Back away; the reader's Chapters
button returns to that list rather than pushing another, so Back is always
chapter → chapter list → Library however many chapters are picked (passed in
simulator). The reader's bottom-left menu takes typed or spoken commentary
(a journal entry linked to the chapter) and Continue/Favorite bookmarks. A
Continue bookmark removes itself when Next is tapped, or at the end of its
chapter once the reader has scrolled at least a screen there, unless it was saved
at the very end. Only Next clears a point saved there or reopened near the end.
It says so when it does, and it works before the bookmark has synced. A removal
the server refuses is dropped, so a point moved on another device stands. A fast flick up
shows a button at the bottom right that jumps to the top of the chapter. Both
passed in simulator; the flick speed is not yet judged on a device. Scrolling
is logged as reading spans, and the chapter is reported as last read; both are
queued offline.
Organizing works offline and syncs last-write-wins. A left swipe on a book offers
Folders (a checklist), Review (1–5 stars and text) and Drop (a review, then the
Dropped shelf). A right swipe moves the book to a shelf: To read, Reading, Paused,
Finished or Dropped. Finished and dropped books are the archive, left out of the
default list and shown by the filter menu's Shelf → Archived. That menu also
filters by minimum rating and by unread chapters, and sorts by rating. Select
files or shelves several books at once. Rows show the shelf, the rating, an
unread count (main-story chapters only) and reaction proof (reacted/checked).
The chapter list carries every site tag and a read checkmark on each chapter.
It also shows the reaction the forum showed you on that chapter's post, read
from pages the server fetched while logged in. A swipe toggles read; long press
offers "Mark all up to here read" and Open on site. Scrolling to the end of a
chapter marks it read. Swipe, drop, filters, read marks, reactions and tags
passed in simulator against the fixture; the reaction markup itself is
unverified against a live forum (`python -m backend.fanfic.reaction_probe <reader url>`).
A forum chapter can be liked from the reader's heart button or the chapter row's
long press; it shows liked at once, queues offline, and the server makes the like
on the forum (reading the post first, so a retry never toggles it back off).
Open on site marks the chapter liked without sending anything, since you press
Like there yourself. Long press and the reader menu also offer Re-get this
chapter (the server rewrites it from its post, for an author's edit). Rechecking
which chapters are liked is a server job, started from the web app's Settings →
Fanfic site cookies. Folders mode lists a **Backlog**: books you don't follow
on their site (not watched, followed, favorited, subscribed or AO3-bookmarked; a
forum bookmark doesn't count, since its labels are folders), shown once the server
has walked one of that site's lists that does count. It opens newest-added first,
and the Library view's filter menu has a "Backlog only" toggle that does the same.
Liking from the reader and the Backlog folder passed in simulator against the
fixture; the like POST itself is unverified against a live forum. The Backlog
sort and filter are covered by `LunaschalCore` tests and an app build, not yet a
simulator UI test.
Study owns Documents and other saved reference material, and is iPad-only.
On iPad it provides Pencil annotations for downloaded PDFs
and images without a Notebook editor. Ink autosaves locally and can be exported
per page as editable ink or a flattened PNG. It does not yet sync to the server;
source versions have separate ink, and old-version browsing is not exposed.
HTML/video sources remain read-only.
Library download controls live under More → Settings → Library downloads. Bulk downloads
stay on Wi-Fi and continue while switching tabs. Subsequent chapter/text updates
follow the cellular preference; full resyncs and binary media remain Wi-Fi-only.

Opening a fic that isn't on the device downloads it on its own, at the front of a
queue and over any connection (opening a book is asking for it): its chapters through
`GET /api/mobile/fics/<id>/download`, or its PDF in 1 MB ranges. A running bulk download
pauses for it and resumes once the queue is empty. The library list and the book page
show the fic downloading now, its progress, and the time left estimated from this
session's transfer rate. A restarted bulk bootstrap no longer empties already-downloaded
chapters; records the server no longer has are swept when the bootstrap finishes.
Passed in simulator and in `swift test`; not yet verified on device.
There is
no dedicated iPad split-view navigation yet. The same app serves phone and iPad;
Pencil drawing is intended for the iPad and still needs Pencil 2 hardware testing.
The Watch only depends on the paired phone for handoff, not direct Tailscale access.

## Before replacing or removing the app

- Keep the same bundle identifiers and Apple team for upgrades. Installation
  and data preservation across real signed upgrades have not yet been tested.
- Upload pending captures when possible and check the resulting server entries.
  Watch “Saved on phone” is not a server receipt. “Uploaded to server” does not
  mean transcription is finished or a server backup exists.
- Export device-only recordings from their capture details. Export each native
  drawing's editable ink as well as its PNG if a portable preview is useful.
  Editable ink can be imported as a new page; PNG does not restore editable strokes.
- Typed originals are selectable in capture details. Bulk capture backup and
  restore are not implemented. Downloaded library copies can be fetched again,
  but unsynced captures, local drawings, and pending edits cannot be reconstructed
  from the server. Do not treat reinstalling the app as a troubleshooting step
  while it holds the only copy of work.

## Recovering common failures

| Failure                                         | Existing recovery path                                                              | Limit                                                                       |
| ----------------------------------------------- | ----------------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| Server/Tailscale unavailable                    | Capture locally; reconnect and retry sync                                           | Bulk download cannot finish without the server                              |
| Expired login                                   | Sign in again to the same server; pending captures remain                           | Changing server binding/reset is not implemented                            |
| Upload interrupted or response lost             | Durable retry identities and server idempotency                                     | Foreground transfer bytes do not continue after process termination         |
| Recording interrupted                           | Play/export retained audio; explicitly keep it if playable                          | An unfinalized AAC container may be unplayable                              |
| Drawing checkpoint fails                        | Keep current/previous generations; restore previous saved version                   | Checkpoints are local and are not a server backup                           |
| Notebook checkpoint or newspaper download fails | Previous checkpoint kept and restorable; a failed PDF download creates no notebook  | Notebooks are local until Save files them as a journal entry                |
| Download fails or storage fills                 | Pause/retry; verified range downloads resume; remove downloaded copies              | No automatic eviction; text and staged uploads are outside the media budget |
| Concurrent Journal edits                        | Review conflict; apply against latest revision or save text separately              | Do not discard a pending change unless it is no longer needed               |
| Concurrent drawing edits                        | Keep the queued original; create a new local copy and explicitly Save it to Paper   | Native ink never merges automatically; web ink is preview-only on Apple     |
| Watch receipt replay                            | Durable receipt and matching identities prevent duplicate capture/removal           | Physical pairing/background delivery still needs validation                 |
| Server restored from backup                     | Authorized operator rotates sync epoch, then devices bootstrap and review conflicts | No automatic server-restore detector                                        |
| Older app cannot open replica                   | Install a compatible fixed build that understands its schema                        | Do not delete the replica: it contains pending edits and reading positions  |

Current replica schema is version 3. Its migrations update existing newspaper
search titles and journal original-text indexes without redownloading records or
losing cursors/pending edits. Rolling back to a
binary that accepts only version 1 or 2 fails closed; a compatible replacement build
is the recovery path. Capture manifests remain separate from the SQLite replica.

Drawing Save requires a configured server and one successful initial sync. New
drawings create one-page Paper documents; later saves update ink and preview,
preserving the server's title and Journal filing flag. Local rename currently
does not rename an already published Paper. Downloads never replace a local
draft or queued save. Opening a newer downloaded version refreshes only a clean,
acknowledged native copy. Drawing conflicts and old server epochs require keeping
a separate copy; there is no automatic merge or force-overwrite action.

## Release boundary

Use [SIGNING.md](SIGNING.md) for Team ID, profiles, secrets, the exact-tested-commit
release gate, and explicit upload selection. No release workflow has been run
with real credentials. A hosted unsigned archive is not installable on a device.
The outstanding release checks include microphone/Pencil behavior, paired Watch
delivery, long recordings, disk pressure, cellular/Tailscale transitions,
accessibility, App Store metadata, and actual signed upgrade/recovery behavior.

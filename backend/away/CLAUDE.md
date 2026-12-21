# Away profile (`backend/away/`)

While the phone is away from Home, the desktop frees VRAM and the chat model gets a bigger prefill batch; coming home puts both back. Off until switched on in Settings → Away profile, because it closes windows.

## What it does

- **Away** (phone outside Home for `away_after_minutes`, default 20): close Discord, Steam and this app's own PyWebView window, remembering each one's workspace and launch command; then switch `llama_model` from `qwen4` to `qwen4-away` (`away_model`), unload the old alias from the router and load the new one. The model moves only if the windows were really closed, inference isn't paused, the router lists the alias, and the current model is the one it is the away version of; if it does not load, the old one is put back.
- **Home**: restore the model, reopen each app **on its remembered workspace**. Nothing is reopened that is already open.
- **Manual**: `mode` is `auto` (follow the phone), `home` or `away` (held by hand, acts at once, ignores the phone and the quiet check). Switching the feature off puts the machine home.

## Files

|                          |                                                                                                   |
| ------------------------ | ------------------------------------------------------------------------------------------------- |
| `presence.py`            | pure: is the phone at Home? `home`/`away`/`unknown` from `location_points`                        |
| `controller.py`          | the state machine; every effect injected (`desktop`, `switch_model`, `read_presence`, `is_quiet`) |
| `desktop.py`             | Hyprland adapter (`hyprctl`, `/proc`); `NoDesktop` for a machine without it                       |
| `profile.py`             | settings columns on `settings`, the one `away_profile_state` row                                  |
| `scheduler.py`           | one tick a minute, desktop-only (`backend/host.py`), no model call                                |
| `backend/routes/away.py` | `GET /api/away`, `PATCH /api/away/settings`                                                       |

## Rules that are easy to break (each has a test that fails without it)

- **`unknown` presence holds; it never flips anything.** A phone with no signal is not a phone that left. `None` from `_want` means "hold", which is _not_ the same as wanting home: a leftover snapshot means "finish reopening" only for the latter, and "carry on closing" after a crash mid-departure. Confusing them reopened Discord at the first tick.
- **Presence reads the trail's stays, not just the newest fix.** A stay is one row at arrival, so ten hours at home is a ten-hour-old row; a freshness window on the newest fix would call it `unknown`. An open stay is believed for 24 h (`lookup.OPEN_STAY_S`); a closed one says "left" for three hours.
- **`applied='away'` is written only on success.** If closing the apps or entering the model fails (a game running under Steam, the lane busy, a missing preset, a model that will not load) the error goes in `last_error`, `applied` stays `home`, and the next try waits `RETRY_BACKOFF_S` (5 min, kept in its own `retry_after` column, because `updated_at` moves on every unrelated save, so a model that will not load is not loaded every minute). A manual `mode='away'` hold ignores the backoff: it acts at once. Nothing is ever filed as done that was not.
- **Entering the model has explicit outcomes** (`_enter_model`). No away model configured, or already on it: fine, `applied='away'`. Apps not closed (`closeApps` off, or a desktop that cannot be seen) or a current model that is not the home preset of the away one: `ModelNotSwitched`, recorded in `last_error`, `applied` stays `home`, the next try waits the backoff. We chose not to swap without closing the apps because Settings promises "the model changes only if they were closed" and the bigger batch fails to load beside them; the cost is that `closeApps` off with the away profile on never reaches `away`, and says why.
- **A game is not ours to close.** Steam is left open (and reported) while any process under it is not Steam's own plumbing (`AppSpec.plumbing` and `plumbing_prefixes`: Steam's runtime helpers such as `bwrap`, `pv-*`, `pressure-vessel-*`, `reaper`, `steam-runtime-supervisor`, `gameoverlayui`; a game under them is not plumbing, and the program that blocked is logged at INFO), since both `steam -shutdown` and the signals end the game, and nothing checks the user is at the desk. Steam is also never SIGKILLed (`graceful_only`): a SIGTERM that did not work is reported.
- **A pause that lands during a swap wins.** The pause flag is re-checked after the lane is held and before the load (`controller._enter_model`, `load_chat_model`); a load finishing after a pause is unloaded again; and a call queued behind the hold re-checks the pause when admitted (`service.slot`), since the check before queueing is stale by then. The order stays: flag first, then unload.
- **`applied` moves last.** The window snapshot and the alias to return to are written _before_ anything is closed or switched. A snapshot is **merged** into the stored one, never replaced.
- **Reading state must not write.** `profile.state()` runs every minute with the feature off. It once did an `INSERT OR IGNORE`, which opens a transaction even when it inserts nothing and held SQLite's write lock until some other thread committed, so phone edits (which write through their own connection) failed with `database is locked`.
- **A fix's accuracy counts, and an open Home geofence stay wins** until a newer fix is outside Home by more than its own error. iOS ends visits and takes kilometre-wide fixes while the phone lies on a desk at home.
- **The model is restored only if it is still the one this module put there** (`applied_model`, not the setting, which may have been edited since). An alias the user chose while away is theirs. `home_model` is cleared only after the restore worked, and retried until it does.
- **Every model swap holds the GPU lane** (`service.exclusive()`): admission stops, preemptible background calls are handed back (their jobs stay `pending`), and a reply being streamed is waited for, up to `HOLD_TIMEOUT_S`, before the unload. A quiet check alone could not promise that, since a chat could start between the check and the unload. A call that queued behind the swap reads the alias again once admitted (`backend/ai/llm.py`), so it never asks the router for the old one. If the lane stays busy, the swap is skipped this tick and the error recorded; on the way home it is retried every tick.
- **Going away also waits for the GPU lane to go quiet** first (`service.quiet_seconds()` ≥ 120 s, background calls included), as a courtesy, **for at most `COURTESY_CAP_S` (30 min, counted from when the phone had been away long enough)**: P2 work (llm_jobs, email, research) can keep the lane from ever being quiet that long, and the swap hands it back anyway (jobs stay `pending`). Past the cap only an interactive call (`service.idle_seconds()`) still defers it: nobody is waiting for the card, and a briefing cancelled call by call makes little progress. **Coming home does not wait**: somebody is back and wants their apps, and the swap is safe regardless. A manual override never waits.
- **Signals go only to the window's own process tree**, never to this process, its ancestors, pid 0/1, or another user's process. The terminal the session lives in is not on the list and is never touched.
- **Steam's family is matched by program name** (`program_of`: the executable's file name, or the script's under a shell), never by a word in the command line. The climb from `steamwebhelper` to the Steam client once matched "steam" anywhere, so `kitty -e steam`, or a tmux session named `steam`, was signalled with every shell in it.
- **`ok` from `hyprctl dispatch` proves nothing**: moving a window that does not exist answers `ok`. Success is judged by listing `clients` afterwards.

## Measured, on this machine (Hyprland 0.57.2, RTX 3070 8 GiB)

- **Hyprland dispatches Lua** here: `hl.dsp.exec_cmd("cmd", {workspace="8 silent"})`, `hl.dsp.window.move({workspace="8", follow=false, window="address:0x…"})`. The legacy `exec [workspace 8 silent] cmd` is a syntax error (exit 7), kept only as the fallback for an older compositor. Errors are `error:` on stdout with a non-zero exit.
- **A single move after the window appears is not enough.** Discord and Steam hand off to another process that maps its real window later; both came back on workspace 2. `_settle` keeps moving misplaced windows until the placement has held for three polls. Found only by running it for real; the fakes had passed.
- **Closing the three apps frees 180–480 MiB** (it varies with what each had allocated) — about 4.8 s. It is not much: it is the difference between `ubatch` 768 and 1536, not a bigger context.
- **Discord's binary path changes on every auto-update** (`app-1.0.172` → `app-1.0.173` in one day), so the launch command is read from `/proc` at snapshot time and never hard-coded.

## The two presets (`llama/presets.ini`)

|                                    | `[qwen4]` (home) | `[qwen4-away]`        |
| ---------------------------------- | ---------------- | --------------------- |
| batch = ubatch                     | 512              | 1536                  |
| prefill, 4.2k-token prompt         | ~450–530 tok/s   | ~805 tok/s            |
| VRAM used (of 8192, incl. desktop) | ~7.3 GB          | ~7.75 GB, apps closed |

`ubatch` 2048 fails with `cudaMalloc … out of memory` on a 2.2 GiB compute buffer **even with the apps closed** (so the `[qwen4]` preset as first committed, at 2048, never loaded); 1792 fails the same way; 1024 fails with the apps open. Thinking mode and tool calls were checked at 768 and 1536. **Generation did not get faster, and may be slower while the card is nearly full** (14–20 tok/s at 1536 against 19–30 at 512, with large run-to-run noise): the gain is _reading_ long prompts — the briefing, journal digests, a long chat — not answering them. The context stays 190k. `test_llama_presets.py` pins these limits so nobody raises them back.

The two presets share one projector path because they are two settings of one model and are never loaded together; the shared-projector test allows that and nothing else.

## Not done / not known

- The phone (Settings → Away profile, `apple/App/AwayProfileScreen.swift`) shows the status and can switch it on or off and hold it home or away; the minutes, the model and the windows are set on the web.
- Reopening Steam on a day the gaming lock is on makes the lock close it again and say so.
- The away preset leaves ~0.4 GiB of VRAM spare. Anything that wants the GPU _after_ it loads (a game, a second llama-server) is what fails, not the model.
- Generation speed under `qwen4-away` was measured with large noise; re-measure before trusting a number.
- A Hyprland that is not running makes `hyprctl` fail: the window step records an error in `last_error` and the model stays.

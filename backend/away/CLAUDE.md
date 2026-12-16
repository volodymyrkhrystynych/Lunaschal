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
- **`applied` moves last.** The window snapshot and the alias to return to are written _before_ anything is closed or switched. A snapshot is **merged** into the stored one, never replaced.
- **Reading state must not write.** `profile.state()` runs every minute with the feature off. It once did an `INSERT OR IGNORE`, which opens a transaction even when it inserts nothing and held SQLite's write lock until some other thread committed, so phone edits (which write through their own connection) failed with `database is locked`.
- **A fix's accuracy counts, and an open Home geofence stay wins** until a newer fix is outside Home by more than its own error. iOS ends visits and takes kilometre-wide fixes while the phone lies on a desk at home.
- **The model is restored only if it is still the one this module put there** (`applied_model`, not the setting, which may have been edited since). An alias the user chose while away is theirs. `home_model` is cleared only after the restore worked, and retried until it does.
- **Automatic changes wait for the GPU lane to go quiet** (`service.quiet_seconds()` ≥ 120 s, background calls included: an unload ends a briefing mid-generation as an `error` with no retry), checked again after the windows have closed. "Away" is exactly when the phone is the one talking to this server, and a swap takes about a minute. A manual override does not wait.
- **Signals go only to the window's own process tree**, never to this process, its ancestors, pid 0/1, or another user's process. The terminal the session lives in is not on the list and is never touched.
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

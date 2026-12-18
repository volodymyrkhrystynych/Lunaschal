# Home server move

Moving Lunaschal off Tailscale and off the desktop, with a media server for other people later.

_Written 2026-11-25 against `main` at `d9973f7`. A plan, not a record of built work: nothing here exists yet except the dashboard mockup, which uses sample data._

## Plan at a glance

```
Internet ──443──▶ Pi: gateway (Caddy)
                    ├─ luna.<domain>   client certificate required ─▶ Surface: Luna
                    └─ media.<domain>  only if guests need TVs ─────▶ Surface: Jellyfin
                  Pi: WireGuard (default for guests) ───────────────▶ Jellyfin only

Surface (always on) ──Wake-on-LAN + model calls──▶ Desktop (asleep by default)
```

| Machine                             | Role                                                                                                    |
| ----------------------------------- | ------------------------------------------------------------------------------------------------------- |
| **Raspberry Pi** (old, about 1 GB)  | Public gateway only, if its OS still gets security updates                                              |
| **Surface Pro** (4 GB, always home) | Arch Linux, screen always on: Luna (Flask, SQLite, media, schedulers, job queue), later Jellyfin. No AI |
| **Desktop**                         | llama-server, transcription, Code agent containers; suspends when idle                                  |
| **iPhone, iPad, laptop**            | Clients, each with its own certificate. The Watch needs one passed to it                                |

How the data is copied across these machines and to the cloud, and what to do when one is lost: [storage-redundancy.md](storage-redundancy.md).

## Decisions

**You decided:**

- Get off Tailscale and self-host, with strong protection for outside access.
- Use Wake-on-LAN, so you never have to remember to turn the desktop on.
- Let other people use the media server eventually, with at most 5 streams.
- Use the USB Ethernet adapter. The plan puts it on the Surface.

**Working assumption from you:** no AI on the Surface.

**Recommended, not yet confirmed by you:**

- Run Luna on the Surface, with the Pi as a separate gateway.
- Use client certificates (mTLS) for Luna. The alternative is WireGuard, which needs no Swift changes but is still a VPN to connect.
- Harden login before anything is reachable from the internet (see Security).
- Keep guests off Luna; they use Jellyfin, over WireGuard unless they need TVs.
- Store media as 1080p H.264/AAC at 5–6 Mbps and leave transcoding off.

## 1. Security

### Fix first: how a request counts as local

Network mode exempts local requests from login. **Fixed:** locality used to come from the Host header, which any client sets. It now comes from the socket peer, a request relayed by a proxy on this machine must name this machine as its client, the Host header must be a name this machine goes by (it can only refuse, never admit), and `LUNASCHAL_LOCAL_BYPASS=0` switches the exemption off for when the gateway is in front.

Known consequences to handle:

- The desktop window may have to log in like any other device.
- `stt/listener.py` authenticates with a shared password header and would be calling another machine after the move. It needs a replacement, such as a per-device token.
- Local health checks, smoke tests and scripts may rely on the exemption. Check each one.

### Other login work

- Rate limits and lockout; constant-time comparison.
- The 6-digit display code is static, and today it can only be read in Settings, which needs a session. Once nothing is local, a device with no session could never read it. **Decided:** show it at the bottom of the wall dashboard, so reading it proves you are home. Rotate it after each successful login and at least daily, since anyone who glances at the wall sees it. A new device can then only be signed in at home; existing sessions keep working away. Real TOTP remains an option for signing in away from home.
- Server-side sessions that can be revoked. Tokens last 30 days today.
- `Secure` cookies (currently `secure=False`) and HSTS.
- Refuse to start in network mode with the default `JWT_SECRET`.

### Gateway

- One certificate per device, so a lost device is revoked alone. Keep `strict_sni_host` on.
- The Surface's firewall accepts Luna traffic only from the Pi. LAN clients should use the gateway too, so they get the same checks.
- Return 404 to outside requests for backup, logs, repos and Code-agent routes. **Trade-off:** you lose those on the phone away from home.
- The native app must import a `.p12` into its own Keychain and answer the certificate request, including in background uploads.

### Dropping Tailscale breaks more than access

`ops/run-prod.sh` uses Tailscale certificates and refuses to start without one. `main.py`, `vite.config.ts`, start scripts, the browser extension and Apple files also mention Tailscale. Review them before turning it off.

`docs/external-access.md` is out of date: it puts Caddy on the same machine as Flask, which this plan avoids.

## 2. Surface: Luna server

### Works with the desktop asleep

Journal, calendar, tasks, food and spending logging, photos, saved recordings, reading, sync, location, Health data and text search. Also non-AI night jobs: newspapers, email and backups.

### Waits for the desktop

Chat, transcription, captions, polish, tags, embeddings, AI grading and the overnight briefing.

### Needs work

- **Transcription** runs inside Flask. Move it to a service on the desktop under the same queue rules. **Built on `feat/surface-server`:** `backend/stt_host.py` on the desktop, `backend/stt_remote.py` on the server.
- **Desktop-only features** need a small helper there: gaming lock, VRAM view, llama logs, meeting recording, and probably the Code agent. Otherwise the gaming lock would watch the Surface. For the first move they are switched off instead (`LUNASCHAL_DESKTOP_FEATURES=0`, `backend/host.py`).
- **Storage:** database on the Surface's internal disk, never a network share. **Decided:** the Expansion drive moves to the Surface, mounted at the same path (exFAT, kept as is), and the Surface also serves it as a NAS. Backups, archive collections and torrents go with it. See [surface-setup.md](surface-setup.md#3a-the-external-drive-and-the-surface-as-a-nas).
- **Backups** move too. Secrets (`.env`, APNs key) must be copied over safely.
- **Nothing is local any more** (`LUNASCHAL_LOCAL_BYPASS=0`): the desktop window becomes an ordinary client that logs in; the browser extension's default `http://localhost:5000` needs the Surface's address and a password; scripts that curl `localhost` need a token.
- **Settings → Logs and Backup** read `systemd --user` units, so after the move they show the Surface's services, not the desktop's.

### Hardware notes

- Wired through the USB adapter, with its IP reserved by the adapter's MAC address.
- With one USB port, use a powered USB 3 hub for the adapter and drive.
- Cap the battery charge if the firmware allows, since it is always plugged in.

## 3. Desktop: sleep and Wake-on-LAN

| What happens                                          | Desktop                         |
| ----------------------------------------------------- | ------------------------------- |
| Chat opened, message sent, chat dictation, AI grading | Wakes                           |
| Briefing due (about 04:50)                            | Surface wakes it                |
| Recording, photo or journal entry saved               | Queues; no wake                 |
| Queued work waiting about 2 hours, daytime only       | Wakes once and clears the queue |
| Idle about 20 minutes                                 | Suspends                        |

The times are starting guesses.

- **Waking needs an explicit trigger.** Calls count as "someone is waiting" unless marked as background, so waking on every such call is too broad.
- **Pause wins:** if inference is paused, nothing wakes the desktop.
- Keep it awake during use, games, model calls, Code-agent tasks, SSH, or with a "keep awake" switch.
- **Torrents:** constant seeding would stop it sleeping. Ignore seeding or move torrents to the Surface.
- **Night jobs** have fixed windows (titles 02:00–03:00, repo work 03:00–05:00, briefing 05:00–07:00) and do not use `llm_jobs`. Run titles, then the briefing, then repo work if time allows. A missed briefing should be reported.

### Required either way: an "unreachable" state

Today a job is deferred only when inference is paused or preempted. Any other exception, including a failed connection, is recorded as an error and not retried (`backend/ai/jobs.py`, lines 201–205). A handler that swallows the exception can be marked done without doing the work. Extend the deferral mark in `backend/ai/service.py`.

### Network and setup

- llama-server binds to 127.0.0.1 and has no real API key. Give it a key and a firewall rule for the Surface only.
- Wired Ethernet; BIOS Wake-on-LAN on, ErP off, restore on AC power loss.
- Make `ethtool -s <iface> wol g` permanent.
- Suspend rather than shut down. Check that the model survives resume.

## 4. Jellyfin for guests (last)

- Never give guests Luna access or a Luna certificate.
- Container, own user, read-only media, no access to Luna's data. Firewalled from Luna, the desktop and the LAN.
- Separate library folder holding only what you mean to share.
- One non-admin account per person, one stream each; no delete, transcoding or public signup.
- Keep admin LAN-only. If public, add login limits and fail2ban and update promptly.
- Share only media you have the right to share, and check that the ISP allows hosting.

### Capacity for 5 remote streams (estimates)

| Quality             | Total      | Upload plan to have |
| ------------------- | ---------- | ------------------- |
| 720p, 3–4 Mbps      | 15–20 Mbps | 30 Mbps             |
| **1080p, 5–6 Mbps** | 25–30 Mbps | **40 Mbps**         |
| 1080p, 8 Mbps       | 40 Mbps    | 60 Mbps             |

- Upload is the likely limit. Surface, drive and adapter should cope; test the Pi with five streams.
- Encode files to the target bitrate in advance. **Do not set a Jellyfin bitrate cap with transcoding off:** files over it may not play.
- Prioritize Luna at the router.
- Consider a used Intel mini PC if guests are regular or on TVs with mixed formats.

## 5. Wall dashboard

Mockup: [dashboard-mockup.html](dashboard-mockup.html), sample data only. Open it in a browser; `+`/`-` change the text size, `m` cycles the modes. It is running on the Surface as a Chromium kiosk.

**You decided:** a Surface-only web app, separate from the regular one and exempt from iOS-first. Weather gets the most space, with some to-dos and past performance. Landscape (the Surface is taped to the wall), manually adjustable text size, default 18. Touch stays off because of phantom touch. A Weather Network-style radar map takes the most space; current temperature with feels-like, high, low and humidity (low/medium/high) sits beside the clock. Rain, snow and ice are shown in one radar map. Past performance is a row of 12-week trend lines; habits show their last two weeks. Night mode (clock only) runs from midnight to 06:00. The login display code sits at the bottom of the screen (see Other login work); it is the one secret on the wall, so the dashboard's read-only token can read it, and a leaked token gives away half a login. The pointer hides when the mouse is still. Brightness follows the room's light and never goes above 50%, because the Surface runs warm.

**Recommended:** display-only with its own read-only token; weather always for the saved Home, never posting a location; no weight, spending, journal, selfies or email on screen; Chromium under `cage`. Show the last data and its age if Luna is down.

- Phantom touch can be a sign of a swelling battery. Inspect it, and check that the mount does not trap heat.
- Disable touch with a udev rule, since an X11 setting will not apply under `cage`.
- New backend work: multi-day forecast and one combined read-only endpoint. The endpoint is built (see "Live data" below); the multi-day forecast is not.
- Budget 0.5–1 GB RAM for the browser. Measure before adding Jellyfin.
- Update Arch deliberately, after a backup.

### Checked on the Surface (2026-12-04)

- **Hardware:** Surface Pro 3, i5-4300U, 3.7 GB RAM plus 8 GB swap, 128 GB SSD (84 GB free). Arch, stock kernel, Hyprland with a Lua config.
- **Screen:** 2160×1440 at Hyprland scale 2, so pages see **1080×720**. Chromium is installed, and the kiosk runs under Hyprland rather than `cage`. Touch is already disabled in the Hyprland config.
- **Battery:** 81% of design capacity after 634 cycles, held at 100%, with **no charge limit available**. This model is prone to swelling, so inspect it regularly.
- **Ethernet adapter:** RTL8152, **100 Mbps only**, on a USB 2.0 hub, with no link when checked. Enough for Luna and five 1080p streams; an RTL8153 adapter would give gigabit.
- **Fonts:** `system-ui` resolves to Adwaita Mono there, so the page names `Adwaita Sans` first.
- **Memory:** the kiosk adds about 0.3–0.4 GB.
- **Fit:** at text 20 on 1080×720, the rain chart and the morning briefing did not fit, so the default is now 18. Sections that still do not fit are dropped in a fixed order. The fit check measures the page's own box: the once-a-minute burn-in shift used to count as overflow and made sections vanish every other minute.
- **Radar:** Environment Canada's GeoMet WMS over a darkened OpenStreetMap image at zoom 7, centred on Toronto. The last hour loops. The layer is `Radar_1km_SfcPrecipType`, a frame every 6 minutes: rain, snow, mixed and freezing rain in one map, typed from dual-polarization radar plus the HRDPS surface temperature, with a Rain/Snow/Mix/Ice key on the map. It replaced `RADAR_1KM_RRAI`, which is rain rate only and drew snow as rain. `radar-base.jpg` lives only on the Surface, beside the page.

### Tried with live data (2026-12-05)

The mockup was filled from production's API (read only) and shown on the wall. The committed file keeps sample data; these are the changes that came out of it:

- **Past performance is one row per measure**, not one combined chart: sleep, focus, outside, workouts, journal entries and applications, each with a 12-week line scaled to its own range, this week's value and the 12-week average. Their units differ too much to share an axis read from across a room. The rows replaced the activity heatmap, the 7-night sleep chart and "This week vs last".
- **Habits show the last 14 days as filled boxes**, today outlined, with the streak beside them. Real habit names are long ("10 minutes of chores"), so the wall needs a short name; a user-written one, with the AI suggesting it, is the plan.
- **To-dos and habits are 14px** (of the default 18, so they still follow `+`/`-`). To-dos fill whatever room is left, up to 12, and the radar takes whatever height the trend rows leave.
- **An empty day says "Nothing planned"** rather than leaving a bare heading.
- **Gaps in the data:** the weather sync stores a condition code per hour and no chance of rain, rain/snow split or snowfall amount, so the hourly chart could only be drawn from conditions (the live endpoint now fetches `precipitation_probability` itself). Open-Meteo has `precipitation_probability`, `rain`, `snowfall` and `snow_depth`. Focus (work/leisure switching) has only about a week of history so far.
- **The kiosk starts with Hyprland**, from [wall-kiosk.sh](wall-kiosk.sh) installed as `~/dashboard/kiosk.sh` and a `hyprland.start` hook in `hyprland.lua` (the script's header has both, and the command to start it over SSH). It used to be started by hand: the Surface rebooted on 2026-12-09 when the charger came back after running flat, and the wall stayed blank for three days.
- **Until the kiosk has a `wall.env`, it shows the 2026-12-05 snapshot.** `live.html` is the mockup filled from production that day and makes no requests; only the radar loop is live.

### Live data

The page is [wall/index.html](../../wall/index.html), served by Luna at `/wall`. It is the mockup's layout with the sample data replaced by `GET /api/wall` ([backend/wall.py](../../backend/wall.py), [backend/routes/wall.py](../../backend/routes/wall.py)), polled every 5 minutes.

- **Its own token.** `/api/wall` is outside the session check and needs `Authorization: Bearer <WALL_TOKEN>`, set in the server's `.env`; with no token set the endpoint is off. The token reads that one payload and nothing else, so the kiosk never holds the password or a session. The kiosk reads `WALL_URL` and `WALL_TOKEN` from `~/.config/lunaschal/wall.env` and puts the token in the URL fragment, which the browser never sends to the server.
- **What it carries:** weather, today's and tomorrow's events, up to 12 open to-dos, habits with 14 days and a streak, the six 12-week trend rows, and a one-line morning briefing. Journal entries and applications appear as weekly counts only. No weight, spending, journal text, selfies or email.
- **Weather is for the saved Home** (else the configured default), fetched by the endpoint itself and cached in memory for 30 minutes. It is never written to `lifestyle_weather_hours`, which follows the phone and backs every journal entry's weather. Open-Meteo's `precipitation_probability` is now fetched too, so the rain bars are a real chance of rain; the label falls back to "Rain (from conditions)" if a forecast arrives without it.
- **Down is not blank.** The page keeps the last good payload in `localStorage` and the footer shows its age once it is over 15 minutes old, with the reason ("Server unreachable", "Wall token not accepted"). Each section is built on its own on the server, so one failing source empties only its section.
- **Trends are computed once per 15 minutes**, because Sleep and Focus read about 90 days of nights and activity spans. Journal and Applications come from the same function as the Lifestyle chart (`backend/lifestyle/trend_counts.py`), so the two cannot disagree.
- **The radar base map** is served from `./data/wall/radar-base.jpg` (or `WALL_RADAR_BASE`), since it is drawn for one Home and stays out of the repo.
- **During the trial** the wall points at the desktop, which has the real data: `WALL_URL=https://kozak.tail20a78b.ts.net:5000/wall`. After the move it points at the Surface's own server.
- **Time zone:** the Surface was on UTC, which put the page in night mode all evening. The system zone is now `America/Toronto`, and the kiosk script sets `TZ` as well.
- **Pointer:** Hyprland's `cursor.inactive_timeout = 3`. The page's own `cursor: none` only works after the mouse has moved over it once.
- **Charger alerts:** [power-alert.py](power-alert.py) with [power-alert.service](power-alert.service) (`systemd --user`, config from [power-alert.env.example](power-alert.env.example)). On 2026-12-08 the charger stopped delivering at 16:41 with the plug in the socket, and the Surface ran flat by 21:16 without anyone knowing. The watcher reads `AC0` and `BAT0` every 10 s and, after 30 s in the same state, pushes to the phone through `POST /api/push/host-alert`: _lost power_ (no mains), _not charging_ (mains present but the battery falling), _battery low_ (under 20%), and _charging again_. The first two are separate so the next outage tells a dead charger from one the Surface sees but gets nothing from. Every state change is also in `journalctl --user -u power-alert`.
- **Brightness:** [als-brightness.py](als-brightness.py) with [als-brightness.service](als-brightness.service), a `systemd --user` unit. It reads the ambient light sensor (`iio` device `als`) every 2 s and sets the backlight on a log curve from 4% in the dark to the 50% cap at about 170 lux. It averages over about 15 s and moves at most 1% per step, so it never flickers. It writes through logind's `SetBrightness` on the seat0 session, so it needs no root or udev rule. When the battery is going down (it says Discharging, or has lost 2 points within 45 minutes and not yet climbed 2 back, a drift near full excepted), the cap drops at once to 12%, and to 4% below 30% charge; each change is logged with the battery reading. Added after 2026-12-08, when the charger stopped delivering at 16:41 and the Surface ran about 4½ hours on battery at about 6 W before going flat.

## 6. If the Pi is unusable

Skip a Pi 1 or Zero, or anything without security updates. Then the Surface runs the gateway too, as separate users or containers. Luna binds to loopback, the local-request fix must already be in, mTLS stays on, and guests use WireGuard only. Do not put Jellyfin on the gateway Pi.

## Build order

1. Tighten the local-request rule. Proposed branch: `fix/auth-local-requests`.
2. Add the unreachable state (`feat/inference-unreachable`, built: see [docs/llm-service.md](../llm-service.md#an-unreachable-server)).
3. Test Wake-on-LAN on the real desktop. Deferred: the desktop stays on.
4. Add waking and auto-suspend, with status in the iOS app first. Deferred with 3.
5. Move Luna to the Surface and split out transcription, still on Tailscale (`feat/surface-server`; steps in [surface-setup.md](surface-setup.md)). Done before Wake-on-LAN: the desktop stays on for now.
6. Harden login, add the Pi gateway and mTLS, then drop Tailscale.
7. Add Jellyfin.

Moving Luna before changing public access avoids debugging both at once.

## Open questions

- [ ] Any signs of battery swelling on the Surface?
- [ ] Is text size 18 readable from where you stand?
- [ ] OK to create the two branches?
- [ ] mTLS or WireGuard for your own devices?
- [ ] Which Pi and OS? `cat /proc/device-tree/model; cat /etc/os-release`
- [ ] Which Surface Pro, and how big is its disk?
- [ ] How big is Luna's `data/`?
- [ ] Is the adapter gigabit, and which chip? `lsusb`
- [ ] Can the desktop be wired?
- [ ] What is the wired upload speed?
- [ ] Does the ISP use CGNAT? If so, port forwarding will not work.
- [ ] Which domain? Put Luna on a subdomain from the start.
- [ ] Are all five streams remote, and are any on TVs?
- [ ] Are the admin and Code-agent routes blocked away from home?

## Tests before committing

- [ ] From the Surface: suspend the desktop, then `wakeonlan <MAC>`. Repeat after an hour and after a full shutdown.
- [ ] Time the first chat reply after resume.
- [ ] Surface on Linux for a few days: ping log and `iperf3`.
- [ ] Five streams through the Pi.

## How we got here

1. **Leaving Tailscale:** proposed a Pi gateway with mTLS; found login work that must come first.
2. **Surface as Luna's home:** feasible, but job handling must survive an unreachable model server.
3. **No AI on the Surface:** fits 4 GB; transcription must move to the desktop.
4. **Waking:** considered on-demand Wake-on-LAN, then a timed nightly wake. You chose Wake-on-LAN, which now covers the briefing too.
5. **Cost:** sleeping 7 hours a night saves roughly 15 kWh a month (assuming 70 W idle). The main gains are Luna's uptime and separating the desktop from the public internet. Leaving Luna on the desktop behind the Pi is the much smaller job.
6. **Guests:** Jellyfin, kept separate. The Pi could run it but is better as the gateway.
7. **Surface networking:** Wi-Fi reliability was the main worry; your Ethernet adapter addresses it.
8. **Five streams:** fine without conversion; upload speed decides. Corrected the earlier bitrate-cap advice.
9. **Dashboard:** the Surface's screen is always on, so it is not headless as first assumed. It becomes a wall display.

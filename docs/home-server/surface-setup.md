# Moving the server to the Surface

Step 5 of the [home-server plan](README.md), done before the gateway work and while still on Tailscale. Lunaschal moves to the Surface. llama-server and speech recognition stay on the desktop, reached over the LAN. The desktop stays on for now; Wake-on-LAN is deferred.

**Trying it first, with the desktop's server still in charge?** Do section 1 on the desktop, then follow [Trial alongside the desktop](#trial-alongside-the-desktop) instead of sections 3–4. Section 1 leaves the desktop's own server working.

```
iPhone, iPad, Watch, laptop ──Tailscale──▶ Surface: Lunaschal (Flask, SQLite, media, schedulers)
                                             │  LAN, each with its own key
                                             ├──▶ Desktop :8080  llama-server
                                             └──▶ Desktop :8766  transcription host
```

## What changes in the code

| Piece                                             | How it is configured                                                                                                                                                           |
| ------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| llama-server listens on the LAN and demands a key | `llama/llama.env` on the desktop (`LLAMA_HOST`, `LLAMA_API_KEY`); `start-llama.sh` refuses a LAN address without a key                                                         |
| The server sends the key                          | `LLAMA_API_KEY` in the Surface's `.env`: the SDK, the router calls in Settings and the Code agent proxy all send it                                                            |
| Speech recognition on the desktop                 | `backend/stt_host.py` there, configured by `stt/stt-host.env`; the Surface sets `STT_REMOTE_URL` and `STT_REMOTE_TOKEN`                                                        |
| The transcript merge stays on the Surface         | It is a model call, so it goes through the model service as before                                                                                                             |
| Desktop down means later, not failed              | A transcription job stays pending and the clip is not marked failed; dictation answers 503 "can't reach the transcription service"                                             |
| Desktop-only features off                         | `LUNASCHAL_DESKTOP_FEATURES=0`: no gaming lock, no meeting recording or meeting transcription, no Code agent. Their routes answer 409                                          |
| Smaller install                                   | `ops/pip-install.sh` leaves out Whisper (PyTorch), Parakeet and the desktop window when `STT_REMOTE_URL` is set; the deploy watcher uses it                                    |
| Deploys copy the DB to disk, not RAM              | `/tmp` here is a 1.9 GB RAM disk; `ops/lunaschal-deploy.service` sets `TMPDIR` to `~/.cache/lunaschal-deploy-tmp` for the smoke boot's copy, so keep a DB's worth of disk free |

Text-to-speech (Kokoro) still runs on the server, on the Surface's CPU.

## What stops working for now

- **Gaming lock.** The lock state is still kept, but nothing closes the launchers.
- **Meetings.** You can't record or transcribe; existing meetings stay readable.
- **Code tab.** You can't start or continue a task.
- **Settings → VRAM and the llama-server log.** They read the Surface, which has no GPU or llama-server.
- **Torrents**, until it is decided whether the stack runs on the Surface or on the desktop with Wake-on-LAN (see section 3a).
  Backups, the archive collections (piano scores, Study videos, journal videos) and the Knowledge ZIM files keep working: they are on the external drive, which moves to the Surface with the server (section 3a).

## 1. Desktop

1. **Reserve its LAN address** in the router (wired if possible).
2. **llama-server on the LAN:**
   ```bash
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))'   # the llama key
   cp llama/llama.env.example llama/llama.env    # LLAMA_HOST=0.0.0.0, and the key
   systemctl --user restart lunaschal-llama lunaschal
   # With the key: a model list. Without it: 401. (/models and /health answer
   # without a key, so they prove nothing about it.)
   curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $KEY" \
     -H 'Content-Type: application/json' -d '{"model":"embed","input":"x"}' http://<desktop-ip>:8080/v1/embeddings
   curl -s -o /dev/null -w '%{http_code}\n' \
     -H 'Content-Type: application/json' -d '{"model":"embed","input":"x"}' http://<desktop-ip>:8080/v1/embeddings
   ```
   `LLAMA_HOST` is `0.0.0.0`, not the LAN address: llama-server listens on one address, and the desktop's own server, `start.sh` and the dev server reach it at `localhost`. The desktop's Lunaschal reads the key from `llama/llama.env` (`backend/ai/provider.py`), so its `.env` needs no copy; check Settings → Logs that a chat message still gets an answer on the desktop.
3. **Transcription host:**
   ```bash
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))'   # the STT token
   cp stt/stt-host.env.example stt/stt-host.env  # set STT_HOST_ADDR and STT_HOST_TOKEN
   ln -sf "$PWD/stt/lunaschal-stt-host.service" ~/.config/systemd/user/
   systemctl --user daemon-reload && systemctl --user enable --now lunaschal-stt-host
   curl -s http://<desktop-ip>:8766/health
   ```
   It loads its own Parakeet and Whisper (about 2 GB each of RAM) beside the desktop server's in-process copies, so while both servers run the desktop holds two of each. Whisper runs on the CPU here whatever the Surface's Settings say (`STT_HOST_DEVICE` overrides that), because llama-server holds the card. The deploy watcher restarts it with the server, so it runs the same code.
4. **Firewall:** let only the Surface reach 8080 and 8766. Both keys travel as plain HTTP, so the desktop's Tailscale address (`100.x`) in `llama_url` and `STT_REMOTE_URL` is worth using over its LAN one: WireGuard encrypts it at no cost. With ufw:
   ```bash
   sudo ufw allow from <surface-ip> to any port 8080,8766 proto tcp
   sudo ufw deny 8080,8766/tcp
   ```
5. **Leave the old server running** until step 3 below.

## 2. Surface: install

Needs `sudo`, so run these yourself.

```bash
sudo timedatectl set-timezone America/Toronto  # the app's 4am day uses local time
sudo pacman -S --needed git nodejs npm uv pango  # pango for resume PDFs (WeasyPrint)
uv python install 3.13                          # the repo's tested Python; Arch ships 3.14

mkdir -p ~/workspace && cd ~/workspace
git clone git@github.com:volodymyrkhrystynych/Lunaschal.git   # the deploy watcher requires this remote
cd Lunaschal
"$(uv python find 3.13)" -m venv .venv
```

Then write `.env` (next section) **before** `ops/pip-install.sh`, since it is what tells the script to leave out the local models:

```bash
ops/pip-install.sh
npm ci && npm run build      # slow on this CPU; later builds come from the deploy watcher
```

### The Surface's `.env`

Copy the desktop's `.env` (password, `JWT_SECRET`, APNs settings, anything else in it), then add:

```bash
LLAMA_API_KEY=<the llama key>
STT_REMOTE_URL=http://<desktop-ip>:8766
STT_REMOTE_TOKEN=<the STT token>
LUNASCHAL_DESKTOP_FEATURES=0
```

Copy the APNs key file too, to the path `APNS_KEY_PATH` names. Use `scp`; don't paste secrets into a chat or a commit.

### TLS certificate

`ops/run-prod.sh` needs a Tailscale certificate for the Surface's own name:

```bash
mkdir -p certs && cd certs
sudo tailscale cert <surface>.<tailnet>.ts.net && sudo chown "$USER" ./*
```

## 3. Move the data

1. **On the desktop**, stop the server so the database is not written during the copy:
   ```bash
   systemctl --user stop lunaschal lunaschal-deploy.timer
   du -sh data; du -sh data/* | sort -h | tail
   ```
2. Copy `data/` to the Surface, without the folders it cannot use (`repos/` and `agent/` are clones; `torrents/` is the client's):
   ```bash
   rsync -a --info=progress2 --exclude repos/ --exclude agent/ --exclude torrents/ \
     data/ <surface>:workspace/Lunaschal/data/
   ```
   The database is copied with its `-wal` and `-shm` files, which is safe only because the server is stopped.
3. **On the Surface**, point the server at the desktop's model server:
   ```bash
   sqlite3 data/lunaschal.db "UPDATE settings SET llama_url='http://<desktop-ip>:8080'"
   ```
4. Install and start the units (same files as on the desktop):
   ```bash
   mkdir -p ~/.config/systemd/user
   for u in ops/lunaschal.service ops/lunaschal-deploy.service ops/lunaschal-deploy.timer; do
     ln -sf "$PWD/$u" ~/.config/systemd/user/
   done
   systemctl --user daemon-reload
   systemctl --user enable --now lunaschal lunaschal-deploy.timer
   sudo loginctl enable-linger "$USER"          # keep them running with nobody logged in
   ```
5. **On the desktop**, keep the old server off for good:
   `systemctl --user disable lunaschal lunaschal-deploy.timer`.

## Trial alongside the desktop

Sections 3–4 move everything at once. To try the Surface first, with the desktop's server still the one the phone, the Watch and every schedule use, run the Surface on a **copy** of the data that writes nothing outside itself. Two servers on copies of one database share every outside account, so anything that acts on its own would happen twice:

| Shared thing             | What doubles                                                                                                           | So, on the Surface                                                                     |
| ------------------------ | ---------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| APNs device tokens       | every reminder, email alert and Code notification                                                                      | leave `APNS_KEY_PATH` and `APNS_KEY_ID` out of its `.env`, and don't copy the key file |
| Email and forum accounts | syncs, alerts, scrapes                                                                                                 | schedulers off                                                                         |
| llama-server             | the nightly passes, from two model services that cannot preempt each other: P1 before P2 holds inside one process only | schedulers off                                                                         |
| The backup destination   | two jobs rotating snapshots in one folder                                                                              | don't install the backup timer                                                         |
| The loaded model         | the **GPU pause** switch, on either server, unloads it from under both                                                 | don't use it on the Surface                                                            |

The `.env` additions for the trial, on top of section 2's:

```bash
LUNASCHAL_NO_SCHEDULERS=1   # no nightly passes, email sync, forum scraping or reminders
LUNASCHAL_JOB_WORKER=1      # but do drain the Surface's own queue: transcripts, polish, captions
```

Then:

1. Copy `data/` as in section 3 step 2, but from the latest backup snapshot (or `sqlite3 data/lunaschal.db ".backup /tmp/luna.db"` on the desktop and copy that) rather than stopping the desktop's server.
2. Set the Surface's `llama_url` as in section 3 step 3, and install only `lunaschal.service` (and the deploy timer if you want it to follow `main`). Not the backup units.
3. Leave the phone, the Watch, the STT listener and the wall dashboard on the desktop. Use the Surface from a browser at `https://<surface>.<tailnet>.ts.net:5000`, or a second sign-in on the iPad. A client and the wall must point at the same server, or a mode switched on one never reaches the other.
4. Run the section 5 checks that need no schedulers: a chat answer, a journal clip transcribed, the stopped-host check, `free -h`.

Everything written on the Surface during the trial stays there. When it is time to move for real, copy `data/` again from the desktop as in section 3, which replaces the trial copy, then drop the two trial lines from `.env` and add the APNs settings back.

## 3a. The external drive, and the Surface as a NAS

The Expansion drive moves to the Surface. It holds the nightly backup, the archive collections and torrent downloads, and becomes the household file share.

**Mount it at the same path, with the same options.** The desktop mounts it at `/media/expansion` as exFAT with `uid=1000,gid=1000`. The Surface's user is also uid 1000, and its kernel has the exFAT driver. A matching mount means the backup destination in Settings → Backup, the archive root beside it and `TORRENT_ROOT` all stay valid with no edits. Copy the desktop's fstab line, adding `nofail` so a boot without the drive does not hang:

```
UUID=<the drive's UUID>  /media/expansion  exfat  uid=1000,gid=1000,nofail,x-systemd.device-timeout=10s  0 0
```

Check that Settings → Backup's path and Settings → Knowledge's folder are both under `/media/expansion`. If either uses the old udisks path (`/run/media/volodya/Expansion/...`), change it in Settings after the move. While the folder is missing, Knowledge keeps its list of archives rather than emptying it, and an archive found under a new path is matched to its old entry by its ZIM UUID. Keep the drive exFAT: reformatting to ext4 means copying everything on it somewhere else first, and backups, the archive and torrents already work around exFAT's limits.

An unmounted `/media/expansion` is an empty folder on the Surface's SSD. The archive and backup code already treat a missing root as unavailable rather than creating it. The torrent unit's `RequiresMountsFor=/media/expansion` does the same for qBittorrent.

**Install the backup job on the Surface,** the same way as the server units:

```bash
for u in ops/lunaschal-backup.service ops/lunaschal-backup.timer; do ln -sf "$PWD/$u" ~/.config/systemd/user/; done
# copy ops/backup.env over from the desktop: it holds the tablet destination
systemctl --user daemon-reload && systemctl --user enable --now lunaschal-backup.timer
```

Then disable the timer on the desktop: `systemctl --user disable --now lunaschal-backup.timer`.

**USB and network bandwidth.** The Surface Pro 3 has one USB 3 port, and the hub and RTL8152 adapter checked on 2026-12-04 are USB 2.0 and 100 Mbps:

| Setup                                 | Drive ↔ Surface                   | Surface ↔ network (NAS speed)                 |
| ------------------------------------- | --------------------------------- | --------------------------------------------- |
| Current USB 2.0 hub + RTL8152         | ~35 MB/s, shared with the adapter | ~11 MB/s                                      |
| Powered USB 3 hub + RTL8153 (gigabit) | ~150+ MB/s (the disk's own limit) | ~100 MB/s                                     |
| Wi-Fi (Marvell `mwifiex`)             |                                   | Varies; this driver is known to drop on Linux |

A powered USB 3 hub and a gigabit RTL8153 adapter are the cheap fix, and Jellyfin needs them too. The hub must be powered: the port cannot run a hard drive and an adapter together.

**The file share: Samba.** It works from the Mac, the iPad's Files app and the Linux desktop. Suggested setup:

- Share a dedicated folder such as `/media/expansion/share`, not the whole drive.
- Expose `lunaschal/` (the backups) read-only, or not at all. A share that can delete the backup is one mistake or one piece of ransomware away from losing it.
- Leave `torrents/` out, so a client cannot rename files under qBittorrent.
- Listen only on the LAN and Tailscale (`interfaces = lo <lan-iface> tailscale0`, `bind interfaces only = yes`), with a Samba password for your user.
- exFAT has no permissions to enforce, so set `force user = volodya` and leave access control to Samba's login.

**Torrents: undecided.** Two ways, and neither needs a code change:

- **On the Surface.** Install Docker and the stack from `torrent/` (see [docs/torrent-tab.md](../torrent-tab.md)): `torrent/.env`, then `lunaschal-torrent.service`. qBittorrent is on the server's machine again, so no settings change. Costs roughly 150–300 MB of RAM. It seeds around the clock.
- **On the desktop, woken by Wake-on-LAN** (the desktop is wired, which is what WoL needs). The server reaches qBittorrent and gluetun through two settings that are already there, `torrent_client_url` and `torrent_vpn_url`. A desktop that is off reads as "stack not running", which the Torrent tab already treats as normal. Three things to do:
  1. **Files on the Surface's drive.** The desktop mounts the Surface's share at `/media/expansion` over SMB. `docker-compose.yml` and the unit's `RequiresMountsFor` then need no edits, and the server finds each file under the same `TORRENT_ROOT`, which is how it serves and checks them. Kept on the desktop's own disk instead, the server could not serve them and Jellyfin could not see them. SMB rather than NFS because the Surface already runs Samba for the share, so it is one server rather than two.
  2. **Publish the two ports on the desktop's LAN address.** They are loopback-only on purpose (see the comment in `docker-compose.yml`), so make the bind address a variable, and firewall 8081 and 8000 to the Surface only, as for llama-server.
  3. **Waking.** Adding a torrent must wake the desktop. This is part of the deferred Wake-on-LAN work, and until then the desktop stays on. Seeding stops whenever the desktop sleeps.

  Downloads cross the network to the drive. With the desktop wired, the Surface's adapter sets the speed: about 11 MB/s on the current 100 Mbps one, which is near what a VPN download reaches anyway.

**Memory budget** on 3.7 GB plus 8 GB swap: server, kiosk (0.3–0.4 GB), Samba (tens of MB) and the torrent containers should fit. Measure with `free -h` before adding Jellyfin.

## 4. Point the clients at the Surface

- iPhone, iPad and Watch: change the server address to `https://<surface>.<tailnet>.ts.net:5000` and sign in again.
- Browser extension: set the server address in its options (the default is `http://localhost:5000`).
- The desktop window: `LUNASCHAL_URL=https://<surface>.<tailnet>.ts.net:5000 ops/node-window.sh`. `ops/open-window.sh` takes its address from the desktop's own certificate, so it would still open the desktop.
- The STT listener on the desktop (`npm run stt`): set `LUNASCHAL_URL` and `STT_URL` to the Surface, and `LUNASCHAL_PASSWORD`, which it sends as `X-Lunaschal-Password`. It defaults to `127.0.0.1:5000`, which is no longer the server.

## 5. Check

- [ ] Settings → Logs shows the server starting with no errors on the Surface.
- [ ] A chat message gets an answer, so the model works over the LAN with the key.
- [ ] A recorded journal clip gets a transcript, so the transcription host works.
- [ ] With `lunaschal-stt-host` stopped on the desktop, a new clip stays pending, and it is transcribed within about five minutes of starting the host again.
- [ ] `free -h` on the Surface with the kiosk running: the server should fit with room to spare.
- [ ] The morning briefing arrives the next day.
- [ ] Settings → Backup shows a fresh snapshot the morning after, on the drive at its new home.
- [ ] A journal video or Study video plays, so the archive root resolved.
- [ ] Settings → Knowledge lists the archives as available, and a chat question that needs Wikipedia finds it.
- [ ] Unplug the drive: the archive reports unavailable and nothing is written under `/media/expansion` on the SSD. Plug it back in.

## Open decisions

- **Hub and adapter.** A powered USB 3 hub and a gigabit RTL8153 adapter, or accept ~11 MB/s for the file share.
- **What the share exposes.** Suggested above: a `share/` folder writable, backups read-only or hidden, torrents hidden.

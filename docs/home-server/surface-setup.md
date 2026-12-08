# Moving the server to the Surface

Step 5 of the [home-server plan](README.md), done before the gateway work and while still on Tailscale. Lunaschal moves to the Surface. llama-server and speech recognition stay on the desktop, reached over the LAN. The desktop stays on for now; Wake-on-LAN is deferred.

```
iPhone, iPad, Watch, laptop ──Tailscale──▶ Surface: Lunaschal (Flask, SQLite, media, schedulers)
                                             │  LAN, each with its own key
                                             ├──▶ Desktop :8080  llama-server
                                             └──▶ Desktop :8766  transcription host
```

## What changes in the code

| Piece | How it is configured |
| --- | --- |
| llama-server listens on the LAN and demands a key | `llama/llama.env` on the desktop (`LLAMA_HOST`, `LLAMA_API_KEY`); `start-llama.sh` refuses a LAN address without a key |
| The server sends the key | `LLAMA_API_KEY` in the Surface's `.env`: the SDK, the router calls in Settings and the Code agent proxy all send it |
| Speech recognition on the desktop | `backend/stt_host.py` there, configured by `stt/stt-host.env`; the Surface sets `STT_REMOTE_URL` and `STT_REMOTE_TOKEN` |
| The transcript merge stays on the Surface | It is a model call, so it goes through the model service as before |
| Desktop down means later, not failed | A transcription job stays pending and the clip is not marked failed; dictation answers 503 "can't reach the transcription service" |
| Desktop-only features off | `LUNASCHAL_DESKTOP_FEATURES=0`: no gaming lock, no meeting recording or meeting transcription, no Code agent. Their routes answer 409 |
| Smaller install | `ops/pip-install.sh` leaves out Whisper (PyTorch), Parakeet and the desktop window when `STT_REMOTE_URL` is set; the deploy watcher uses it |

Text-to-speech (Kokoro) still runs on the server, on the Surface's CPU.

## What stops working for now

- **Gaming lock.** The lock state is still kept, but nothing closes the launchers.
- **Meetings.** You can't record or transcribe; existing meetings stay readable.
- **Code tab.** You can't start or continue a task.
- **Settings → VRAM and the llama-server log.** They read the Surface, which has no GPU or llama-server.
- **Backup.** The configured destination is the desktop's drive. Decide this before the move (see Open decisions).
- **The archive drive** (piano scores, Study videos, journal videos), **Knowledge ZIM files** and **torrents** live on the desktop's drives and are unavailable on the Surface. Every one of these already reports "unavailable" rather than failing.

## 1. Desktop

1. **Reserve its LAN address** in the router (wired if possible).
2. **llama-server on the LAN:**
   ```bash
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))'   # the llama key
   cp llama/llama.env.example llama/llama.env    # set LLAMA_HOST and LLAMA_API_KEY
   systemctl --user restart lunaschal-llama
   curl -s -H "Authorization: Bearer $KEY" http://<desktop-ip>:8080/models | head
   ```
3. **Transcription host:**
   ```bash
   python3 -c 'import secrets; print(secrets.token_urlsafe(32))'   # the STT token
   cp stt/stt-host.env.example stt/stt-host.env  # set STT_HOST_ADDR and STT_HOST_TOKEN
   ln -sf "$PWD/stt/lunaschal-stt-host.service" ~/.config/systemd/user/
   systemctl --user daemon-reload && systemctl --user enable --now lunaschal-stt-host
   curl -s http://<desktop-ip>:8766/health
   ```
4. **Firewall:** let only the Surface reach 8080 and 8766. With ufw:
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

## Open decisions

- **Backups.** Either plug a drive into the Surface (through the powered hub, ext4) and point Settings → Backup at it, or keep the drive on the desktop and back up over the network. Until then, Settings → Backup will report it as unavailable.
- **Archive drive and Knowledge files.** Move them to a drive on the Surface, or leave them unavailable until the desktop helper exists.
- **Wi-Fi or Ethernet.** The RTL8152 adapter had no link when checked. Wi-Fi works, but every model call and every clip now crosses it.

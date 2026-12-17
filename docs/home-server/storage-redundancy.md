# Storage redundancy

No single failure should lose the journal: not a dead disk, not a corrupting bug, not a fire or a theft.

_Written 2026-12-08 against `main` at `f46ab38`. A plan, not a record of built work. Sizes are from production on that date._

## Where things stand

| Copy                      | What                                                                                                               | Weakness                                                                                                                  |
| ------------------------- | ------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------- |
| Desktop NVMe              | The live `data/` (33 GB, of which `lunaschal.db` is 8.7 GB)                                                        | One disk                                                                                                                  |
| Expansion drive           | `ops/backup.sh` nightly: 14 dated DB snapshots, an additive media mirror                                           | Same room, same machine, exFAT (no checksums), up to 24 h old                                                             |
| iPhone and iPad           | The app's replica (journal, calendar, food, spending, messages, papers and more), plus the media it has downloaded | Partial; it follows the server, so a restore can remove records from it (see [Restoring](#restoring-or-promoting-a-copy)) |
| Archive collections       | `<backup_path>/archive/`: journal YouTube videos, Study videos, piano scores                                       | **One copy, on the Expansion drive.** The nightly job does not cover them                                                 |
| Second backup destination | None (`BACKUP_TABLET_*` in `ops/backup.env` is empty)                                                              | —                                                                                                                         |
| Offsite                   | None                                                                                                               | A fire, theft, surge or ransomware takes everything but phone                                                             |

## Rules

1. **Three copies of anything irreplaceable**, on at least two machines, one of them outside the house.
2. **Only encrypted data leaves the house.** Encryption happens before upload; the cloud never holds a key.
3. **Every copy keeps history.** A bug that corrupts a record must not be able to overwrite the only good copy, so a copy is a set of versioned snapshots, never a mirror alone. And no machine that can write a copy may be able to erase its history.
4. **A copy counts only once it has been restored.** Each one is restored and checked automatically, and its age and last check are shown in Settings → Backup.
5. **Whole copies, not shards.** Splitting files across devices (erasure coding) needs several of them online to restore anything, and half of these devices are laptops and phones that come and go. A restore must work from any one copy.
6. **One writer.** See below.

## Linked instances

The model is several linked Lunaschal instances. Each one, when it is online and has bandwidth to spare, asks what it should be holding and fetches what it is missing.

**Only one instance accepts writes: the primary**, today the desktop and later the Surface (see [Devices](#devices)). The others are **peers**: read-only copies that pull. Two instances both writing to their own SQLite and merging later is the hard problem of distributed databases, and every edit would need a conflict rule. The phone already shows the alternative works: it writes to its own outbox, and the outbox drains to the primary.

A peer can be **promoted** to primary by hand if the primary is lost, following [Restoring or promoting a copy](#restoring-or-promoting-a-copy). Automatic failover is later work (see the [README](README.md#6-if-the-pi-is-unusable) and the Pi watchdog idea).

### What a peer pulls

Data falls into three tiers by how replaceable it is. **Anything not listed counts as tier 2**, so a new feature's folder is protected until someone decides otherwise:

| Tier                       | Contents                                                                                                                                                                                                                                                                                                                                          | Size (2026-12-08)                                                                               | Copies                          |
| -------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- | ------------------------------- |
| **1. Records**             | The database's personal tables: journal, calendar, health, food, spending, goals, tasks, writing, ideas, chats, memory                                                                                                                                                                                                                            | Under 1 GB once tier 3 is left out (to be measured)                                             | Every peer                      |
| **2. Irreplaceable media** | `journal/` (8.3 GB), `journal_drafts/`, `food/`, `lifestyle/`, `spending/`, `paper/`, `meetings/`, `location/`, `calendar/`, `chat/`, `notebook/`, `study/`, `recipes/`, `piano/`, `jobs/`, `canon/`, `learning/` and `todos/` (clips not yet transcribed), `shortcuts.json`; uploaded fics (see below); on the archive drive, `archive/journal/` | About 10 GB for the folders measured so far; the rest and `archive/journal/` are to be measured | At least 3, one in the cloud    |
| **3. Rebuildable**         | `fanfic/` (17 GB), `newspapers/`, `docpacks/`, `repos/`, `agent/`, `email/media/`; on the archive drive, Study videos and piano scores; in the DB: `fic_chapters`, `emails`, the FTS indexes, `mobile_sync_changes`                                                                                                                               | About 21 GB of files, about 4.5 GB of DB; archive to be measured                                | 2 (`repos/` and `agent/`: none) |

Four exceptions to check before trusting tier 3:

- **Uploaded fics are tier 2.** An epub, docx or PDF the user uploaded has no site to download it from again, so its files and its `fic_chapters` rows travel with the records.
- **A downloaded fic deleted from its site exists only here.** The media mirror's additive rule stays for it.
- **Newspapers with markup** hold handwriting. The strokes are in the DB (tier 1), but they mean little without the issue, and PressReader stops serving old ones. Treat a marked-up issue as tier 2.
- **Archive videos** can be taken down. `archive/journal/` is tier 2 because it belongs to an entry. Study videos and scores get a second copy where there is room; until then, losing the drive loses any that cannot be downloaded again.

Tokens and logins under `data/`, such as `pressreader/session.json`, go in no copy. Signing in again replaces them.

- **Records** travel as a nightly **records snapshot**: a consistent copy of the DB with the tier 3 tables left out (`sqlite3 .backup`, then trim and `VACUUM`; see the next section). The primary also streams the full DB continuously to one place (Litestream, below).
- **Media** travels file by file, addressed by content hash. The phone's media manifest (`backend/mobile_sync/media.py`) already describes files by digest, and the peer protocol builds on it. It needs extending first: it covers journal, paper, study, food, spending, newspaper front pages and PDF fics, not `lifestyle`, `meetings`, `location`, `calendar`, `chat` or the other tier 2 folders, and it leaves out videos on purpose.

### Making a records snapshot safely

Dropping the tier 3 tables is not a plain `DROP TABLE`, because personal rows point at them:

- **With `foreign_keys=ON`**, which is how the app opens the database, dropping `fic_chapters` and `emails` also deletes what cascades from them: `fic_chapter_reads`, `fic_chapter_reactions`, `fic_reading_spans`, `fic_bookmarks`, `job_email_links` and `job_email_scans`. It also clears `journal_entry_fic_refs.chapter_id`. Reading history and bookmarks would vanish from the copy, and `PRAGMA integrity_check` would still say `ok`.
- **So keep the rows and empty the text.** On the copy, with `foreign_keys=OFF`, blank the large columns (chapter text, email bodies) of tier 3 rows instead of dropping the tables. Every id survives and nothing dangles. Uploaded fics keep their text. Getting the rest back needs a small repair pass that refetches blank chapters and emails, for as long as the site or mailbox still has them.
- **Drop the copy's triggers first.** Otherwise the sync triggers log every blanked row as an edit, to be sent to the phones. The server puts its triggers back when it starts.
- **Empty `mobile_sync_changes` as well.** The server rebuilds it from the records at startup or on `rotate-epoch`. The FTS indexes are rebuilt with FTS5's own `rebuild` command after a restore.

Checked on 2026-12-16 against a scratch database: dropping the table lost the reading history, blanking without the triggers kept it and left the sync log alone, and the server then started normally. Not tried on a copy of production.

- **Check before publishing:** every table has the row count it had in the source, apart from the ones emptied on purpose, and `PRAGMA foreign_key_check` reports nothing the source did not.

### Credentials in the snapshot

The database holds live secrets in plain text: email OAuth tokens and the IMAP password (`email_accounts`), forum logins (`site_cookies`), and API keys and the GitHub token (`settings`). A peer needs none of them, so the records snapshot **blanks them**, with the list in one place and a test that fails when a new secret column is not on it.

The cloud copy and the Litestream replica hold the whole database, secrets included. That is why the first is encrypted and the second goes only to a machine that stays at home. After restoring a records snapshot, sign in to email and the forums again and re-enter the keys.

### The copy ledger

The primary keeps a ledger: for each media file, which peers hold it and when each last proved it by re-hashing. That gives three things:

- **Placement.** A peer asking "what should I hold?" gets the files its policy covers, under-replicated ones first.
- **A number to watch.** Settings → Backup shows files with fewer copies than their tier needs.
- **Scrubbing.** Each peer re-hashes a slice of its files every night and reports. A mismatch drops that copy from the count and the file is fetched again.

### When a peer fetches

A peer checks in on start and every few hours, then fetches only when:

- the network is not metered (NetworkManager's metered flag; on iOS, `isExpensive` and `isConstrained`);
- it is on mains power, if it has a battery;
- the primary is not busy (a rate cap, and a daytime limit that the night lifts).

### Deletions

A file deleted on the primary is a tombstone in the ledger, and peers keep their copy for a **30-day grace period** before removing it. A bug that deletes a thousand files must not propagate before anyone looks, so two more limits apply:

- **A mass deletion stops and asks.** If one check-in would remove more than a set share of a peer's files, the peer removes nothing and Settings → Backup shows it.
- **The Expansion drive's mirror stays as it is and never deletes.** Peers are in addition to it, not a replacement.

### Peer security

A peer holds the journal, so a stolen laptop is a leaked journal unless its disk is encrypted. Required for every peer: full-disk encryption (LUKS, FileVault), a per-peer token the primary can revoke, and the existing TLS. A peer exposes nothing to the network; it only pulls. That includes the Pi's USB stick. Until a device is encrypted it gets no copy.

**When a device is lost:** revoke its token on the primary. If it held a full database (the Litestream replica, or the primary itself), also revoke the email sign-ins, forum sessions, API keys and the GitHub token.

## Devices

The server is moving to the Surface, and the Expansion drive goes with it ([README](README.md), [surface-setup.md](surface-setup.md#3a-the-external-drive-and-the-surface-as-a-nas)). That swaps the two main roles, so each is given for both stages:

| Device              | Before the move                                                                                      | After the move                                                                           |
| ------------------- | ---------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------- |
| **Desktop**         | Primary, with the Expansion drive                                                                    | **Peer: records and tier 2 on its own NVMe, plus the Litestream replica of the full DB** |
| **Surface**         | Peer: records and tier 2, plus the Litestream replica, on its own SSD (84 GB free on 2026-12-04)     | **Primary, with the Expansion drive**                                                    |
| **Expansion drive** | Nightly backup and the archive collections                                                           | The same, now on the Surface                                                             |
| **Raspberry Pi**    | Peer: records only, on an encrypted USB stick. Model and free space to check                         | Same                                                                                     |
| **MacBook (Intel)** | Peer: records and tier 2, if there is room. It leaves the house, which makes it a valuable copy      | Same                                                                                     |
| **GPD Pocket 2**    | Peer: records, and tier 2 if it fits in 128 GB. It leaves the house too                              | Same                                                                                     |
| **iPad, iPhone**    | The app's replica; the iPad later keeps every journal attachment. A bonus copy, not one of the three | Same                                                                                     |
| **Cloud**           | Not a peer: an encrypted restic repository. The full DB snapshot and tier 2. Not tier 3              | Same                                                                                     |

Three rules follow:

- **The drive always sits beside the primary**, because the nightly backup, the archive and torrents write to it. It therefore never counts as the second machine. Do not move the drive early: the desktop would lose its backup while still holding the only live database.
- **The Litestream replica is always on the other machine.** On the day of the move its direction reverses. Start the new replica and check a restore from it before reusing the old one.
- **Keep the desktop's old `data/` read-only after the move** until the new replica and a cloud restore have both passed their drills. Its server must stay off: two primaries is the one thing this design cannot repair.

If the desktop later sleeps when idle, Litestream cannot reach it, and catches up when it wakes. Until then the newest writes exist only on the Surface, and "seconds lost" becomes "since the desktop last woke". That needs a limit before auto-suspend is turned on.

## Tools

- **[Litestream](https://litestream.io)** streams every write of the live DB to one replica, so a dead primary loses seconds rather than a day, and any point in time can be restored. Version 0.5 allows **one replica per database**: that is whichever of the desktop and the Surface is not the primary (SFTP). Further copies come from snapshots, not more replicas.
- **[restic](https://restic.net)** for the cloud and for peers' own history: encrypted client-side, deduplicated, versioned. The backend is any S3-compatible store (Backblaze B2 is cheapest for this size).
- **The cloud copy must survive a compromised primary.** The primary pushes to it, so ransomware there could also delete it. The primary's key can add but not delete, and object lock keeps each version for 30 days whatever key is used. Pruning runs elsewhere, from the MacBook, with a key the primary never holds. Check before choosing a store that restic works with its append-only keys and object lock.
- **Retention in the cloud:** 14 daily, 8 weekly, 12 monthly and every yearly snapshot. These are starting values.
- **The restic password** is the single thing that, if lost, loses the cloud copy. It goes in a password manager and on paper, never in the repository or the database.

## Restore drills

A nightly check restores each copy into a scratch directory and runs `PRAGMA integrity_check` on the DB, plus the checks below:

- Litestream replica → a point-in-time restore from 10 minutes ago.
- Cloud → the latest restic snapshot.
- Each peer → its newest records snapshot, reported over the peer protocol.

`integrity_check` only says the file is well formed. It passes on a database whose journal a bug has emptied, which is exactly what rule 3 is about. So every drill also checks:

- **Row counts** for each personal table, against the previous snapshot. Any table that shrinks by more than a few percent fails the drill until someone looks.
- **Freshness:** the newest journal entry and location point are about as old as they should be.
- **`PRAGMA foreign_key_check`** reports nothing new.
- **Media:** each media row's file exists in that copy, and a random sample matches its hash.

Once before relying on any of this, and then every few months, do one **full drill by hand**: start the app on a restored copy, on a scratch port, and follow the steps below with a spare simulator as the phone.

Results go beside the existing snapshot-age check in Settings → Backup (`backend/ops/backup_status.py`), with the same rule: a copy that has not been checked recently is shown as broken, not as fine.

## Restoring or promoting a copy

**The phone can lose entries here, so the order matters.** The phone's replica follows the server. An entry the dead primary had accepted but the restored copy lacks (up to a day's worth from a nightly snapshot) may exist only on the phone. When the phone syncs with a restored server, it drops the records that server does not have. Rotating the sync epoch, which [a restore requires](../../backend/mobile_sync/README.md#maintenance), clears the replica and downloads it again. Skipping the rotation is worse: the bootstrap still removes the missing records, and later edits can be matched against the wrong history.

Edits still waiting to be sent are not lost. They stay on the phone, some as conflicts to review.

1. **Keep the old primary off,** and off the network, even if it seems to recover.
2. **Stop the phone, iPad and Watch from syncing:** airplane mode, or quit the app and keep the server address unreachable. Do not delete the app.
3. **Pick the newest good copy:** the Litestream replica first, then the newest snapshot that passes the drill. If the cause was a bug or ransomware, go back to before it happened.
4. **Restore it on the new primary with the server stopped.** Restore tier 2 media too.
5. **Save what only the phone has.** Compare the phone's records with the restored database and put the missing ones back. **There is no tool for this yet**, because the app cannot export its replica. Build one as part of step 2 of the build order: an export in the iPhone app, and a script that lists and imports what the server lacks. Until then, make an encrypted iPhone backup on the Mac before letting the phone sync. The app does not exclude its replica from device backups, so the records should be recoverable from it by hand; the drill must confirm that.
6. **Rotate the epoch:** `python -m backend.mobile_sync rotate-epoch`, before any device connects.
7. **Start the server and let one device sync.** Check its newest entries, then let the others in.
8. **Point Litestream and the nightly backup** at their places in the [Devices](#devices) table, and check that a new copy arrives.

## Build order

1. **Measure and trim.** Size the records snapshot. Find out why `mobile_sync_changes` is 3.2 GB despite the 90-day compaction; it is the largest table and pure tier 3. Compaction keeps every version from the last 90 days, so the likely cause is a few large records that change often.
2. **Cloud copy.** Nightly restic of the full DB snapshot and tier 2, including `archive/journal/`, with keys that cannot delete, the drill, and the phone export from the restore steps. This alone covers fire and theft. Proposed branch: `feat/encrypted-cloud-backup`.
3. **Litestream to the other machine** (the Surface, or the desktop if the move has happened), once the Surface's network is reliable (wired adapter or Wi-Fi power saving off), with the point-in-time drill.
4. **The copy ledger and peer protocol** on the primary, with that same machine as the first peer.
5. **More peers:** MacBook, Pocket 2, Pi.
6. **iPad keeps every journal attachment** (iOS first, as usual).
7. **Later:** one-step promotion of a peer, the Pi watchdog, automatic failover.

After step 2 the journal and its media survive any single failure, with up to a day of writes at risk. After step 3, a dead primary costs seconds of writes instead. Study videos and piano scores still have one copy until a second place has room for them.

## Open questions

- How large are `archive/journal/`, `archive/study/` and the piano scores, and where could a second copy of the last two go?
- Which S3-compatible store supports both append-only keys and object lock with restic?
- How far behind may the Litestream replica fall once the desktop sleeps?
- How large is the records snapshot, and can peers fetch it by delta rather than whole?
- Does the Pi have security updates and enough storage for records?
- Which media tiers fit on the MacBook and the Pocket 2?
- Does the iPad have room for all journal media (8.3 GB and growing)?

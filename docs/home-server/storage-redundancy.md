# Storage redundancy

No single failure should lose the journal: not a dead disk, not a corrupting bug, not a fire or a theft.

_Written 2026-12-08 against `main` at `f46ab38`. A plan, not a record of built work. Sizes are from production on that date._

## Where things stand

| Copy                      | What                                                                        | Weakness                                                      |
| ------------------------- | --------------------------------------------------------------------------- | ------------------------------------------------------------- |
| Desktop NVMe              | The live `data/` (33 GB, of which `lunaschal.db` is 8.7 GB)                 | One disk                                                      |
| Expansion drive           | `ops/backup.sh` nightly: 14 dated DB snapshots, an additive media mirror    | Same room, same machine, exFAT (no checksums), up to 24 h old |
| iPhone and iPad           | The app's replica of journal entries, plus whatever media it has downloaded | Partial; deleting the app deletes it                          |
| Second backup destination | None (`BACKUP_TABLET_*` in `ops/backup.env` is empty)                       | —                                                             |
| Offsite                   | None                                                                        | A fire, theft, surge or ransomware takes everything but phone |

## Rules

1. **Three copies of anything irreplaceable**, on at least two machines, one of them outside the house.
2. **Only encrypted data leaves the house.** Encryption happens before upload; the cloud never holds a key.
3. **Every copy keeps history.** A bug that corrupts a record must not be able to overwrite the only good copy, so a copy is a set of versioned snapshots, never a mirror alone.
4. **A copy counts only once it has been restored.** Each one is restored and checked automatically, and its age and last check are shown in Settings → Backup.
5. **Whole copies, not shards.** Splitting files across devices (erasure coding) needs several of them online to restore anything, and half of these devices are laptops and phones that come and go. A restore must work from any one copy.
6. **One writer.** See below.

## Linked instances

The model is several linked Lunaschal instances. Each one, when it is online and has bandwidth to spare, asks what it should be holding and fetches what it is missing.

**Only one instance accepts writes: the primary**, today the desktop. The others are **peers**: read-only copies that pull. Two instances both writing to their own SQLite and merging later is the hard problem of distributed databases, and every edit would need a conflict rule. The phone already shows the alternative works: it writes to its own outbox, and the outbox drains to the primary.

A peer can be **promoted** to primary by hand if the primary is lost. Automatic failover is later work (see the [README](README.md#6-if-the-pi-is-unusable) and the Pi watchdog idea).

### What a peer pulls

Data falls into three tiers by how replaceable it is:

| Tier                       | Contents                                                                                                                          | Size (2026-12-08)                                   | Copies                       |
| -------------------------- | --------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------- | ---------------------------- |
| **1. Records**             | The database's personal tables: journal, calendar, health, food, spending, goals, tasks, writing, ideas, chats, memory            | Under 1 GB once tier 3 is left out (to be measured) | Every peer                   |
| **2. Irreplaceable media** | `journal/` (8.3 GB), `food/`, `lifestyle/`, `spending/`, `paper/`, `meetings/`, `location/`, `calendar/`, `chat/`                 | About 10 GB                                         | At least 3, one in the cloud |
| **3. Rebuildable**         | `fanfic/` (17 GB), `newspapers/`, `repos/`, `agent/`; in the DB: `fic_chapters`, `emails`, the FTS indexes, `mobile_sync_changes` | About 21 GB of files, about 4.5 GB of DB            | 2                            |

Fanfic is tier 3 with a caveat: a fic deleted from its site exists only here. The media mirror's additive rule stays for it.

- **Records** travel as a nightly **records snapshot**: a consistent copy of the DB with the tier 3 tables left out (`sqlite3 .backup`, then drop and `VACUUM`). The primary also streams the full DB continuously to one place (Litestream, below).
- **Media** travels file by file, addressed by content hash. The phone's media manifest (`backend/mobile_sync/media.py`) already describes files by digest; the peer protocol builds on it.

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

A file deleted on the primary is a tombstone in the ledger, and peers keep their copy for a **30-day grace period** before removing it. A bug that deletes a thousand files must not propagate before anyone looks.

### Peer security

A peer holds the journal, so a stolen laptop is a leaked journal unless its disk is encrypted. Required for every peer: full-disk encryption (LUKS, FileVault), a per-peer token the primary can revoke, and the existing TLS. A peer exposes nothing to the network; it only pulls.

## Devices

| Device                        | Role                                                              | Notes                                                                 |
| ----------------------------- | ----------------------------------------------------------------- | --------------------------------------------------------------------- |
| **Desktop**                   | Primary                                                           | NVMe, 62 GB RAM                                                       |
| **Surface + Expansion drive** | Peer: all three tiers, plus the Litestream replica of the full DB | Always on, but its Wi-Fi dropped on 2026-12-08; fix the network first |
| **Raspberry Pi**              | Peer: records only, on a USB stick                                | Model and free space to check                                         |
| **MacBook (Intel)**           | Peer: records and tier 2, if there is room                        | Leaves the house, which makes it a valuable copy                      |
| **GPD Pocket 2**              | Peer: records, and tier 2 if it fits in 128 GB                    | Same                                                                  |
| **iPad**                      | App replica, extended to keep every journal attachment            | A bonus copy, not one of the three: deleting the app deletes it       |
| **iPhone**                    | App replica as today                                              | Same                                                                  |
| **Cloud**                     | Not a peer: an encrypted restic repository the primary pushes to  | All three tiers, versioned                                            |

## Tools

- **[Litestream](https://litestream.io)** streams every write of the live DB to one replica, so a dead primary loses seconds rather than a day, and any point in time can be restored. Version 0.5 allows **one replica per database**: that is the Surface (SFTP). Further copies come from snapshots, not more replicas.
- **[restic](https://restic.net)** for the cloud and for peers' own history: encrypted client-side, deduplicated, versioned. The backend is any S3-compatible store (Backblaze B2 is cheapest for this size).
- **The restic password** is the single thing that, if lost, loses the cloud copy. It goes in a password manager and on paper, never in the repository or the database.

## Restore drills

A nightly check restores each copy into a scratch directory and runs `PRAGMA integrity_check` on the DB, plus hashes a sample of media:

- Litestream replica → a point-in-time restore from 10 minutes ago.
- Cloud → the latest restic snapshot.
- Each peer → its newest records snapshot, reported over the peer protocol.

Results go beside the existing snapshot-age check in Settings → Backup (`backend/ops/backup_status.py`), with the same rule: a copy that has not been checked recently is shown as broken, not as fine.

## Build order

1. **Measure and trim.** Size the records snapshot. Find out why `mobile_sync_changes` is 3.2 GB despite the 90-day compaction; it is the largest table and pure tier 3.
2. **Cloud copy.** Nightly restic of the DB snapshot and tier 2 to B2, with the drill. This alone covers fire and theft. Proposed branch: `feat/encrypted-cloud-backup`.
3. **Litestream to the Surface**, once its network is reliable (wired adapter or Wi-Fi power saving off), with the point-in-time drill.
4. **The copy ledger and peer protocol** on the primary, with the Surface as the first peer.
5. **More peers:** MacBook, Pocket 2, Pi.
6. **iPad keeps every journal attachment** (iOS first, as usual).
7. **Later:** promoting a peer, the Pi watchdog, automatic failover.

After step 2 the journal survives any single failure. After step 3, a dead primary costs seconds of writes instead of up to a day.

## Open questions

- How large is the records snapshot, and can peers fetch it by delta rather than whole?
- Does the Pi have security updates and enough storage for records?
- Which media tiers fit on the MacBook and the Pocket 2?
- Does the iPad have room for all journal media (8.3 GB and growing)?

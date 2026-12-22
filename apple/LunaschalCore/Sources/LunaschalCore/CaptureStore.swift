import Foundation
#if canImport(ImageIO)
import ImageIO
#endif

/// Small, append-oriented capture outbox. Each manifest is replaced atomically;
/// recordings are separate files and never loaded into the manifest or pruned.
/// Call from one executor (the app uses MainActor).
public final class CaptureStore {
    public let root: URL
    private let fm = FileManager.default
    /// Each manifest as last decoded, by file name, with the modification date
    /// it had then. `list` runs several times a sync pass and decoded every
    /// capture the device ever made each time; now only a changed file is read.
    /// Keyed by the file rather than invalidated by `save`, because the Watch
    /// receipts write and remove manifests directly.
    private var decoded: [String: (modified: Date, capture: Capture)] = [:]
    private let lock = NSLock()

    public init(root: URL) throws {
        self.root = root
        try fm.createDirectory(at: root, withIntermediateDirectories: true)
    }

    public func list() throws -> [Capture] {
        lock.lock(); defer { lock.unlock() }
        let files = try fm.contentsOfDirectory(at: root, includingPropertiesForKeys: [.contentModificationDateKey])
            .filter { $0.pathExtension == "json" && $0.lastPathComponent != "server.json"
                && !$0.lastPathComponent.hasPrefix("draft") }
        var fresh: [String: (modified: Date, capture: Capture)] = [:]
        for file in files {
            let modified = try file.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate ?? .distantPast
            if let known = decoded[file.lastPathComponent], known.modified == modified {
                fresh[file.lastPathComponent] = known
            } else {
                fresh[file.lastPathComponent] = (modified, try JSONDecoder().decode(Capture.self, from: Data(contentsOf: file)))
            }
        }
        decoded = fresh
        return fresh.values.map(\.capture).sorted { $0.createdAt > $1.createdAt }
    }

    /// What the replica says about a synced capture's journal entry.
    public enum EntryOnServer {
        case present, removed, unknown

        /// A journal capture's entry, from the replica. `filedElsewhere` is a
        /// meal or a purchase holding its id: the server auto-filed it there,
        /// which deletes the journal row, and that is not a removal.
        public static func of(journalDeleted: Bool?, filedElsewhere: Bool) -> EntryOnServer {
            if filedElsewhere { return .present }
            guard let journalDeleted else { return .unknown }
            return journalDeleted ? .removed : .present
        }
    }

    public static let removedOnServer = "Removed on server. This device still holds its original capture."

    /// Settles synced journal captures against the replica's copy of their
    /// entries, which sync already brings (they were once fetched again, one
    /// request each, every pass). An entry deleted on another device marks its
    /// capture, which is kept and never sent again. An entry that is there
    /// stands in for the capture, which the feed then hides, so after a week's
    /// grace the capture is removed: the file only made every `list` slower.
    /// Kept regardless: meals (the feed shows them from here), anything not
    /// synced, and a Watch recording whose receipt the Watch hasn't confirmed.
    /// Receipt files stay, so a replayed delivery is still recognised.
    /// Returns how many captures it changed.
    @discardableResult
    public func tidySynced(entry: (String) throws -> EntryOnServer, olderThan: TimeInterval = 7 * 86_400,
                           now: Date = Date()) throws -> Int {
        var changed = 0
        for var capture in try list() where capture.state == .synced && capture.kind == .journal && capture.entryID == nil {
            switch try entry(capture.snapshot?.id ?? capture.id) {
            case .unknown: continue
            case .removed:
                guard capture.lastError != Self.removedOnServer else { continue }
                capture.lastError = Self.removedOnServer
                try save(capture)
                changed += 1
            case .present:
                // Read as removed by a pass that saw the journal row go before
                // the meal it was filed as arrived.
                if capture.lastError == Self.removedOnServer {
                    capture.lastError = nil
                    try save(capture)
                    changed += 1
                }
                let origin = root.appendingPathComponent(capture.id + ".watch-origin").path
                let confirmed = root.appendingPathComponent(capture.id + ".watch-server-confirmed").path
                guard now.timeIntervalSince(capture.createdAt) > olderThan,
                      !fm.fileExists(atPath: origin) || fm.fileExists(atPath: confirmed) else { continue }
                if capture.attachmentID != nil { try? fm.removeItem(at: audioURL(capture)) }
                for file in capture.files { removeBytes(file) }
                for clip in capture.clips { try? fm.removeItem(at: clipURL(clip)) }
                try fm.removeItem(at: manifest(capture.id))
                changed += 1
            }
        }
        return changed
    }

    public func save(_ capture: Capture) throws {
        guard ULID.isValid(capture.id), capture.attachmentID.map(ULID.isValid) ?? true else {
            throw CaptureError.invalidID
        }
        if capture.kind.isMediaLog {
            // The food log and spending have no links and keep media only.
            guard capture.mode == .text, capture.links.isEmpty else { throw CaptureError.invalidID }
            guard capture.files.allSatisfy(capture.kind.accepts) else {
                throw capture.kind == .spending ? CaptureError.notSpendingMedia : CaptureError.notFoodMedia
            }
        }
        for link in capture.links {
            guard capture.mode == .text, ULID.isValid(link.attachmentID),
                  try JournalLink.canonical(link.url) == link.url else { throw LinkError.invalidURL }
        }
        for file in capture.files {
            guard capture.mode == .text, ULID.isValid(file.attachmentID) else { throw CaptureError.invalidID }
            let size = try fileURL(file).resourceValues(forKeys: [.fileSizeKey]).fileSize
            guard (size ?? 0) > 0 else { throw CaptureError.missingFile }
            if file.isLivePhoto {
                let motion = try motionURL(file).resourceValues(forKeys: [.fileSizeKey]).fileSize
                guard (motion ?? 0) > 0 else { throw CaptureError.missingFile }
            }
        }
        for clip in capture.clips {
            guard capture.mode == .text, ULID.isValid(clip.attachmentID) else { throw CaptureError.invalidID }
            guard clip.state != .recording else { throw CaptureError.stillRecording }
            let size = try clipURL(clip).resourceValues(forKeys: [.fileSizeKey]).fileSize
            guard (size ?? 0) > 0 else { throw CaptureError.missingAudio }
        }
        guard capture.replaces.allSatisfy({ ULID.isValid($0) && $0 != capture.id }),
              capture.replaces.isEmpty || capture.entryID == nil else { throw CaptureError.invalidID }
        if let entryID = capture.entryID {
            // An addition carries attachments only: the entry's words are
            // edited through the replica, where a conflict can be seen.
            guard ULID.isValid(entryID), capture.mode == .text, capture.text.isEmpty, capture.ficID == nil
            else { throw CaptureError.invalidID }
            guard !(capture.files.isEmpty && capture.clips.isEmpty && capture.links.isEmpty) else {
                throw CaptureError.nothingToAdd
            }
        }
        // A photo, clip or link with nothing written about it is still an entry; the
        // server accepts an empty body when it is told attachments are on the way.
        else if capture.mode == .text && capture.files.isEmpty && capture.clips.isEmpty && capture.links.isEmpty
            && capture.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            throw CaptureError.emptyText
        }
        try JSONEncoder().encode(capture).write(to: manifest(capture.id), options: .atomic)
    }

    /// Replaces a waiting entry's words. Refused once a send may have reached
    /// the server, where the old words would win (see `mayBeOnServer`).
    public func editText(_ id: String, to text: String, attempt: TransferAttempt?) throws {
        var capture = try load(id)
        guard capture.canEditText(attempt: attempt) else { throw CaptureError.alreadySent }
        capture.text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        try save(capture)
    }

    public func load(_ id: String) throws -> Capture {
        guard ULID.isValid(id) else { throw CaptureError.invalidID }
        return try JSONDecoder().decode(Capture.self, from: Data(contentsOf: manifest(id)))
    }

    public func audioURL(_ capture: Capture) throws -> URL {
        guard let id = capture.attachmentID, ULID.isValid(id) else { throw CaptureError.invalidID }
        return root.appendingPathComponent(id).appendingPathExtension("m4a")
    }

    /// Attached files live in their own folder, extensionless, so nothing the
    /// user picks (a `.json`, say) can be mistaken for a capture manifest.
    public func fileURL(_ file: CaptureFile) throws -> URL {
        guard ULID.isValid(file.attachmentID) else { throw CaptureError.invalidID }
        return root.appendingPathComponent("files").appendingPathComponent(file.attachmentID)
    }

    /// A Live Photo's clip, beside its still.
    public func motionURL(_ file: CaptureFile) throws -> URL {
        CaptureFile.motionURL(beside: try fileURL(file))
    }

    /// A staged file's bytes — both halves of a Live Photo.
    private func removeBytes(_ file: CaptureFile) {
        guard let url = try? fileURL(file) else { return }
        try? fm.removeItem(at: url)
        try? fm.removeItem(at: CaptureFile.motionURL(beside: url))
    }

    public func clipURL(_ clip: CaptureClip) throws -> URL {
        guard ULID.isValid(clip.attachmentID) else { throw CaptureError.invalidID }
        // AVAudioRecorder picks its container from the extension.
        return root.appendingPathComponent("files").appendingPathComponent(clip.attachmentID).appendingPathExtension("m4a")
    }

    // MARK: Draft

    /// The Capture tab stages into `draft.json`; editing a server entry stages
    /// into a draft of its own, named for the entry, so a half-made addition
    /// waits on that entry and the composer's draft is never touched by it.
    private func draftURL(_ entryID: String?) throws -> URL {
        guard let entryID else { return root.appendingPathComponent("draft.json") }
        guard ULID.isValid(entryID) else { throw CaptureError.invalidID }
        return root.appendingPathComponent("draft-\(entryID).json")
    }

    /// The composer's draft, or with `entryID` the one staged for that entry.
    public func draft(for entryID: String? = nil) throws -> CaptureDraft {
        let url = try draftURL(entryID)
        guard fm.fileExists(atPath: url.path) else { return CaptureDraft() }
        return try JSONDecoder().decode(CaptureDraft.self, from: Data(contentsOf: url))
    }

    /// Every entry with something staged for it, by entry id.
    public func entryDrafts() throws -> [String: CaptureDraft] {
        var out: [String: CaptureDraft] = [:]
        for url in try fm.contentsOfDirectory(at: root, includingPropertiesForKeys: nil) {
            let name = url.deletingPathExtension().lastPathComponent
            guard url.pathExtension == "json", name.hasPrefix("draft-") else { continue }
            let entryID = String(name.dropFirst("draft-".count))
            guard ULID.isValid(entryID) else { continue }
            let value = try draft(for: entryID)
            if !value.isEmpty { out[entryID] = value }
        }
        return out
    }

    private func updateDraft(_ entryID: String? = nil, _ change: (inout CaptureDraft) throws -> Void) throws {
        var value = try draft(for: entryID)
        try change(&value)
        let url = try draftURL(entryID)
        // An entry's emptied draft goes away rather than lingering as a file.
        if entryID != nil && value.isEmpty {
            if fm.fileExists(atPath: url.path) { try fm.removeItem(at: url) }
            return
        }
        try JSONEncoder().encode(value).write(to: url, options: .atomic)
    }

    /// The draft (nil for the composer's) holding this clip or file.
    private func draftKey(holding attachmentID: String) throws -> String?? {
        if try draft().holds(attachmentID) { return .some(nil) }
        return try entryDrafts().first { $0.value.holds(attachmentID) }.map { .some($0.key) }
    }

    /// Copies a picked file into the draft, so it survives the picker's
    /// temporary URL going away and the app being closed before Save.
    @discardableResult
    /// `capturedAt` is for what the store cannot read itself — a movie's
    /// creation date, which takes AVFoundation; a photo's EXIF is read here.
    public func stageFile(from source: URL, name: String, contentType: String?, into entryID: String? = nil,
                          capturedAt: Date? = nil, now: Date = Date()) throws -> CaptureFile {
        _ = try draftURL(entryID)
        let photoTime = contentType?.hasPrefix("image/") == true
            ? Self.photoDate(try? Data(contentsOf: source, options: .mappedIfSafe)) : nil
        let file = CaptureFile(name: name, contentType: contentType,
                               capturedAt: capturedAt ?? photoTime, now: now)
        let destination = try fileURL(file)
        try fm.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
        try fm.copyItem(at: source, to: destination)
        guard (try destination.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0) > 0 else {
            try? fm.removeItem(at: destination)
            throw CaptureError.missingFile
        }
        try updateDraft(entryID) { $0.files.append(file) }
        return file
    }

    @discardableResult
    public func stageFile(data: Data, name: String, contentType: String?, into entryID: String? = nil,
                          capturedAt: Date? = nil,
                          now: Date = Date()) throws -> CaptureFile {
        guard !data.isEmpty else { throw CaptureError.missingFile }
        _ = try draftURL(entryID)
        let photoTime = contentType?.hasPrefix("image/") == true ? Self.photoDate(data) : nil
        let file = CaptureFile(name: name, contentType: contentType,
                               capturedAt: capturedAt ?? photoTime, now: now)
        let destination = try fileURL(file)
        try fm.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
        try data.write(to: destination, options: .atomic)
        try updateDraft(entryID) { $0.files.append(file) }
        return file
    }

    /// A Live Photo: the still and its clip, staged together as one file so
    /// neither can be uploaded, discarded or lost without the other.
    @discardableResult
    public func stageLivePhoto(still: Data, stillType: String, motion: URL, motionType: String, name: String,
                               into entryID: String? = nil, now: Date = Date()) throws -> CaptureFile {
        guard !still.isEmpty,
              (try motion.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0) > 0 else {
            throw CaptureError.missingFile
        }
        _ = try draftURL(entryID)
        let file = CaptureFile(name: name, contentType: stillType, capturedAt: Self.photoDate(still),
                               motionContentType: motionType, now: now)
        let destination = try fileURL(file)
        try fm.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
        do {
            try still.write(to: destination, options: .atomic)
            try fm.copyItem(at: motion, to: CaptureFile.motionURL(beside: destination))
        } catch {
            removeBytes(file)
            throw error
        }
        try updateDraft(entryID) { $0.files.append(file) }
        return file
    }

    /// When an entry is dated. A meal or purchase is dated by its first photo,
    /// and so is a journal entry that is nothing but pictures and videos: with
    /// no words, no voice and no link, it is a record of when they were taken
    /// rather than of when they were attached — an old photo saved today lands
    /// on the day it was taken. Anything with words says when it was written.
    public static func entryDate(kind: CaptureKind, text: String, files: [CaptureFile], clips: [CaptureClip],
                                 links: [String], now: Date) -> Date {
        if kind.isMediaLog {
            return files.first(where: { $0.isImage && $0.capturedAt != nil })?.capturedAt ?? now
        }
        guard text.isEmpty, clips.isEmpty, links.isEmpty else { return now }
        let taken = files.filter { $0.isImage || $0.isVideo }.compactMap(\.capturedAt)
        // Never in the future: a camera with a wrong clock must not file an
        // entry under a day that has not happened.
        return min(taken.min() ?? now, now)
    }

    /// Read the original camera time before the picker or upload can strip it.
    private static func photoDate(_ data: Data?) -> Date? {
        #if canImport(ImageIO)
        guard let data, let source = CGImageSourceCreateWithData(data as CFData, nil),
              let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [String: Any],
              let exif = properties[kCGImagePropertyExifDictionary as String] as? [String: Any],
              let original = exif[kCGImagePropertyExifDateTimeOriginal as String] as? String else { return nil }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.dateFormat = "yyyy:MM:dd HH:mm:ss"
        if let offset = exif[kCGImagePropertyExifOffsetTimeOriginal as String] as? String {
            formatter.dateFormat = "yyyy:MM:dd HH:mm:ssXXXXX"
            return formatter.date(from: original + offset)
        }
        return formatter.date(from: original)
        #else
        return nil
        #endif
    }

    /// Records the clip in the draft before any audio is written, so a crash
    /// mid-recording still leaves a draft entry explaining whose file it is.
    public func beginClip(transcribe: Bool, into entryID: String? = nil, now: Date = Date()) throws -> CaptureClip {
        let clip = CaptureClip(transcribe: transcribe, now: now)
        _ = try draftURL(entryID)
        try fm.createDirectory(at: clipURL(clip).deletingLastPathComponent(), withIntermediateDirectories: true)
        try updateDraft(entryID) { $0.clips.append(clip) }
        return clip
    }

    /// A clip that captured nothing is dropped rather than kept as an empty row.
    public func finishClip(_ id: String) throws {
        guard let key = try draftKey(holding: id),
              let clip = try draft(for: key).clips.first(where: { $0.attachmentID == id }) else { return }
        let size = (try? clipURL(clip).resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? nil
        guard (size ?? 0) > 0 else {
            try discard(clip)
            throw CaptureError.missingAudio
        }
        try setClipState(id, .ready)
    }

    public func interruptClip(_ id: String) throws { try setClipState(id, .interrupted) }

    private func setClipState(_ id: String, _ state: CaptureClip.State) throws {
        guard let key = try draftKey(holding: id) else { return }
        try updateDraft(key) { draft in
            if let index = draft.clips.firstIndex(where: { $0.attachmentID == id }) { draft.clips[index].state = state }
        }
    }

    /// Removes a staged file the user took back out of the draft.
    public func discardStaged(_ file: CaptureFile) throws {
        _ = try fileURL(file)
        removeBytes(file)
        guard let key = try draftKey(holding: file.attachmentID) else { return }
        try updateDraft(key) { $0.files.removeAll { $0.attachmentID == file.attachmentID } }
    }

    public func discard(_ clip: CaptureClip) throws {
        let url = try clipURL(clip)
        if fm.fileExists(atPath: url.path) { try fm.removeItem(at: url) }
        guard let key = try draftKey(holding: clip.attachmentID) else { return }
        try updateDraft(key) { $0.clips.removeAll { $0.attachmentID == clip.attachmentID } }
    }

    /// Save entry (or Save food entry): turns the typed text plus everything
    /// staged into one capture, then empties the draft. The staged bytes are
    /// not moved — the capture refers to them where they already are.
    /// A food entry takes no links; the caller keeps them for the next entry.
    @discardableResult
    /// `location` is the device's fix at Save, if it had a recent one; the
    /// server uses it for the entry's place and the weather it looks up.
    /// `images` are the draft notebook's rendered pages, filed after what was
    /// staged; the notebook itself is let go with the rest of the draft.
    public func commitDraft(text: String, linkURLs: [String], kind: CaptureKind = .journal,
                            images: [(data: Data, name: String)] = [], forReview: Bool = false,
                            autoFile: Bool = false,
                            location: (latitude: Double, longitude: Double)? = nil,
                            now: Date = Date()) throws -> Capture {
        let staged = try draft()
        // A meal takes no notebook: its pages, and the notebook, wait for the next entry.
        let pages = try writeImages(kind.isMediaLog ? [] : images, now: now)
        let capture: Capture
        do {
            // A meal is never a review card, as it never takes the notebook.
            capture = try commit(text: text, linkURLs: linkURLs, kind: kind, files: staged.files + pages,
                                 clips: staged.clips, forReview: forReview && kind == .journal,
                                 autoFile: autoFile && kind == .journal, location: location, now: now)
        } catch {
            for file in pages { removeBytes(file) }
            throw error
        }
        try updateDraft { $0 = CaptureDraft(); if kind.isMediaLog { $0.notebookID = staged.notebookID } }
        return capture
    }

    /// Ties a notebook to the composer's draft, so Notes reopens it and Save
    /// entry files its pages; nil lets it go (it stays in Draw).
    public func setDraftNotebook(_ id: String?) throws {
        if let id { guard ULID.isValid(id) else { throw CaptureError.invalidID } }
        try updateDraft { $0.notebookID = id }
    }

    /// Save on an edited server entry: what is staged for it, plus `linkURLs`
    /// (journal only), becomes one addition queued for upload under that entry,
    /// and the entry's draft is emptied. Nil when there was nothing to add.
    @discardableResult
    public func commitAdditions(to entryID: String, kind: CaptureKind, linkURLs: [String] = [],
                                now: Date = Date()) throws -> Capture? {
        let staged = try draft(for: entryID)
        let links = kind.isMediaLog ? [] : try linkURLs.map(JournalLink.canonical)
        guard !(staged.isEmpty && links.isEmpty) else { return nil }
        let capture = Capture(kind: kind, now: now, linkURLs: links, files: staged.files,
                              clips: staged.clips, entryID: entryID)
        try save(capture)
        try updateDraft(entryID) { $0 = CaptureDraft() }
        return capture
    }

    /// Cancel on an edited entry, or Discard on the composer (nil): everything
    /// staged there, bytes included.
    public func discardDraft(for entryID: String?) throws {
        let staged = try draft(for: entryID)
        for file in staged.files { removeBytes(file) }
        for clip in staged.clips { try? fm.removeItem(at: clipURL(clip)) }
        try updateDraft(entryID) { $0 = CaptureDraft() }
    }

    /// The additions queued for one entry that have not landed yet.
    public func pendingAdditions(to entryID: String) throws -> [Capture] {
        try list().filter { $0.entryID == entryID && $0.state != .synced }
    }

    /// A journal entry made of pictures that were never staged: the iPad
    /// notebook's rendered pages. The composer's draft is neither read nor
    /// cleared, so a half-written text entry waits where it was. `replaces`
    /// names entries this one supersedes (see `Capture.replaces`).
    @discardableResult
    public func commitImages(text: String, linkURLs: [String], images: [(data: Data, name: String)],
                             replaces: [String] = [], forReview: Bool = false,
                             location: (latitude: Double, longitude: Double)? = nil,
                             now: Date = Date()) throws -> Capture {
        let files = try writeImages(images, now: now)
        do {
            return try commit(text: text, linkURLs: linkURLs, kind: .journal, files: files, clips: [],
                              replaces: replaces, forReview: forReview, location: location, now: now)
        } catch {
            for file in files { removeBytes(file) }
            throw error
        }
    }

    /// Writes rendered JPEGs where staged files live; all or nothing.
    private func writeImages(_ images: [(data: Data, name: String)], now: Date) throws -> [CaptureFile] {
        var files: [CaptureFile] = []
        do {
            for image in images {
                guard !image.data.isEmpty else { throw CaptureError.missingFile }
                let file = CaptureFile(name: image.name, contentType: "image/jpeg", now: now)
                let destination = try fileURL(file)
                try fm.createDirectory(at: destination.deletingLastPathComponent(), withIntermediateDirectories: true)
                try image.data.write(to: destination, options: .atomic)
                files.append(file)
            }
            return files
        } catch {
            for file in files { removeBytes(file) }
            throw error
        }
    }

    /// Whether `capture` must wait: an entry it replaces is still on its way
    /// up, and sending this first would leave the old one to land after it.
    public func waitsForReplaced(_ capture: Capture) throws -> Bool {
        try capture.replaces.contains { id in
            guard fm.fileExists(atPath: manifest(id).path) else { return false }
            let old = try load(id)
            return old.state == .pending || old.state == .recording || old.state == .interrupted
        }
    }

    /// Once a replacement has landed, the server has deleted what it
    /// replaced; the device's copies of those go too, bytes included.
    public func retireReplaced(by capture: Capture) throws {
        guard capture.state == .synced else { return }
        for id in capture.replaces where fm.fileExists(atPath: manifest(id).path) {
            let old = try load(id)
            if old.attachmentID != nil { try? fm.removeItem(at: audioURL(old)) }
            for file in old.files { removeBytes(file) }
            for clip in old.clips { try? fm.removeItem(at: clipURL(clip)) }
            try fm.removeItem(at: manifest(id))
        }
    }

    private func commit(text: String, linkURLs: [String], kind: CaptureKind, files: [CaptureFile],
                        clips: [CaptureClip], replaces: [String] = [], forReview: Bool = false,
                        autoFile: Bool = false,
                        location: (latitude: Double, longitude: Double)?, now: Date) throws -> Capture {
        let links = kind.isMediaLog ? [] : try linkURLs.map(JournalLink.canonical)
        let body = text.trimmingCharacters(in: .whitespacesAndNewlines)
        // Links are attachments, just like files and clips, never substitute words.
        let date = Self.entryDate(kind: kind, text: body, files: files, clips: clips, links: links, now: now)
        var capture = Capture(text: body, kind: kind, now: date,
                              linkURLs: links, files: files, clips: clips)
        capture.latitude = location?.latitude
        capture.longitude = location?.longitude
        capture.replaces = replaces
        capture.forReview = forReview
        capture.autoFile = autoFile
        try save(capture)
        return capture
    }

    public func finishRecording(_ id: String) throws {
        var capture = try load(id)
        let url = try audioURL(capture)
        let size = try url.resourceValues(forKeys: [.fileSizeKey]).fileSize ?? 0
        guard size > 0 else { throw CaptureError.missingAudio }
        capture.state = .pending
        capture.lastError = nil
        try save(capture)
    }

    /// Throws away a clip that is still being recorded, which is the only
    /// kind nothing else can have seen: a finished one may already be on its
    /// way to the phone. The manifest stays until the audio has gone.
    public func discardRecording(_ id: String) throws {
        let capture = try load(id)
        guard capture.state == .recording else { throw CaptureError.invalidResponse }
        let audio = try audioURL(capture)
        if fm.fileExists(atPath: audio.path) { try fm.removeItem(at: audio) }
        try fm.removeItem(at: manifest(id))
    }

    // MARK: A clip held for Keep / Discard

    /// The Watch stops a clip and asks before filing it. While it asks, the
    /// clip stays `.recording` on disk and this file names it, so a relaunch
    /// (the app killed while suspended) asks again instead of turning it into
    /// an interrupted clip that only a manual recovery would ever send.
    /// Not a `.json`: `list()` reads every one of those as a capture.
    private var heldReviewFile: URL { root.appendingPathComponent("held-review.plist") }

    public func holdForReview(_ id: String, length: TimeInterval) throws {
        lock.lock(); defer { lock.unlock() }
        try PropertyListEncoder().encode(HeldReview(id: id, length: length)).write(to: heldReviewFile, options: .atomic)
    }

    /// The clip waiting for a decision, if it is still there to decide on.
    public func heldReview() -> HeldReview? {
        lock.lock(); defer { lock.unlock() }
        guard let data = try? Data(contentsOf: heldReviewFile),
              let held = try? PropertyListDecoder().decode(HeldReview.self, from: data) else { return nil }
        guard (try? load(held.id))?.state == .recording else {
            try? fm.removeItem(at: heldReviewFile)
            return nil
        }
        return held
    }

    public func clearHeldReview() {
        lock.lock(); defer { lock.unlock() }
        try? fm.removeItem(at: heldReviewFile)
    }

    /// Do not automatically upload an unfinalized container after an OS kill.
    /// The UI offers playback/export and an explicit recovery action. A clip
    /// held for Keep / Discard was finalised before it was held, and is left
    /// for that decision.
    public func recoverInterruptedRecordings() throws {
        let held = heldReview()?.id
        for var capture in try list() where capture.state == .recording && capture.id != held {
            capture.state = .interrupted
            capture.lastError = "Recording was interrupted. Check playback before keeping it."
            try save(capture)
        }
        // A draft clip is only uploaded once Save entry is pressed, which is
        // the explicit keep; it just stays marked so the row can say so.
        for key in [nil] + (try entryDrafts().keys.map { Optional($0) }) {
            try updateDraft(key) { draft in
                for index in draft.clips.indices where draft.clips[index].state == .recording {
                    draft.clips[index].state = .interrupted
                }
            }
        }
    }

    public var server: URL? {
        get throws {
            let file = root.appendingPathComponent("server.json")
            guard fm.fileExists(atPath: file.path) else { return nil }
            return try ServerAddress.parse(JSONDecoder().decode(String.self, from: Data(contentsOf: file)))
        }
    }

    public func bind(to address: URL) throws {
        let normalized = try ServerAddress.parse(address.absoluteString)
        if let existing = try server, existing != normalized { throw CaptureError.differentServer }
        try JSONEncoder().encode(normalized.absoluteString)
            .write(to: root.appendingPathComponent("server.json"), options: .atomic)
    }

    private func manifest(_ id: String) -> URL { root.appendingPathComponent(id).appendingPathExtension("json") }
}

/// A stopped clip waiting for Keep or Discard (`CaptureStore.holdForReview`).
public struct HeldReview: Codable, Equatable, Sendable {
    public let id: String
    /// How long it ran, in seconds: the too-short rule is applied on Keep.
    public let length: TimeInterval
    public init(id: String, length: TimeInterval) { self.id = id; self.length = length }
}

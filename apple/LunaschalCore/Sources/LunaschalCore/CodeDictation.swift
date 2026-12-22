import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// Speaking an instruction for the coding agent. The words are waited for, so
// the clip used to live in a temporary file and in one in-flight request: leave
// the app while it uploaded and the connection dropped, and the clip was
// deleted with the error. Now a clip is kept here, with where its words go,
// until the words are somewhere that survives a relaunch.

public struct CodeClip: Codable, Equatable, Identifiable, Sendable {
    public let id: String
    /// Where the words belong: `CodeDictation.newTask`, or a task's id for its reply.
    public let target: String
    public let createdAt: Date
    /// Times the server failed this clip (a 5xx, a 413, an unreadable reply).
    /// A lost connection is not counted: that says nothing about the clip.
    public var attempts: Int
    /// Not tried again on its own before this.
    public var retryAfter: Date?

    public init(id: String = ULID.make(), target: String, createdAt: Date = Date(),
                attempts: Int = 0, retryAfter: Date? = nil) {
        self.id = id; self.target = target; self.createdAt = createdAt
        self.attempts = attempts; self.retryAfter = retryAfter
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        target = try c.decode(String.self, forKey: .target)
        createdAt = try c.decode(Date.self, forKey: .createdAt)
        attempts = try c.decodeIfPresent(Int.self, forKey: .attempts) ?? 0
        retryAfter = try c.decodeIfPresent(Date.self, forKey: .retryAfter)
    }

    /// Past this many failures a clip is only tried when the user asks (Retry),
    /// so one the server cannot handle is not uploaded again and again.
    public var isStuck: Bool { attempts >= CodeDictation.maxAttempts }

    public func isDue(at now: Date) -> Bool {
        !isStuck && (retryAfter.map { $0 <= now } ?? true)
    }
}

public enum CodeDictation {
    /// The target of the new-task field; a reply's is its task's id.
    public static let newTask = "new"
    public static let maxAttempts = 5

    /// One minute, then four times longer each failure, at most an hour.
    public static func backoff(afterAttempts attempts: Int) -> TimeInterval {
        min(3600, 60 * pow(4, Double(max(0, attempts - 1))))
    }
}

public final class CodeDictationStore {
    public let root: URL
    private let lock = NSRecursiveLock()

    public init(root: URL) throws {
        self.root = root
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        sweepOrphanAudio()
    }

    private func manifest(_ id: String) -> URL { root.appendingPathComponent("\(id).json") }
    public func audio(_ clip: CodeClip) -> URL { root.appendingPathComponent("\(clip.id).m4a") }

    /// Takes the recorded file over, moving it out of wherever it was recorded.
    /// The manifest is written first: a crash between the two leaves a clip with
    /// no audio, which the next pass drops, never audio nothing lists.
    @discardableResult
    public func add(_ audioURL: URL, target: String, at date: Date = Date()) throws -> CodeClip {
        lock.lock(); defer { lock.unlock() }
        let clip = CodeClip(target: target, createdAt: date)
        try save(clip)
        do { try FileManager.default.moveItem(at: audioURL, to: audio(clip)) } catch {
            try? FileManager.default.removeItem(at: manifest(clip.id))
            throw error
        }
        return clip
    }

    private func save(_ clip: CodeClip) throws {
        try JSONEncoder().encode(clip).write(to: manifest(clip.id), options: .atomic)
    }

    /// Oldest first, which is the order they were spoken.
    public func clips() -> [CodeClip] {
        lock.lock(); defer { lock.unlock() }
        guard let names = try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
        else { return [] }
        return names.filter { $0.pathExtension == "json" }
            .compactMap { try? JSONDecoder().decode(CodeClip.self, from: Data(contentsOf: $0)) }
            .sorted { ($0.createdAt, $0.id) < ($1.createdAt, $1.id) }
    }

    public func clips(for target: String) -> [CodeClip] { clips().filter { $0.target == target } }

    /// Counts a server failure against the clip and holds it back for a while.
    public func recordFailure(_ clip: CodeClip, at now: Date = Date()) {
        lock.lock(); defer { lock.unlock() }
        guard var current = clips().first(where: { $0.id == clip.id }) else { return }
        current.attempts += 1
        current.retryAfter = now.addingTimeInterval(CodeDictation.backoff(afterAttempts: current.attempts))
        try? save(current)
    }

    /// The manifest goes first: it is what makes a clip a clip, so once it is
    /// gone the words can never be delivered a second time.
    public func remove(_ clip: CodeClip) {
        lock.lock(); defer { lock.unlock() }
        try? FileManager.default.removeItem(at: manifest(clip.id))
        try? FileManager.default.removeItem(at: audio(clip))
    }

    /// Throws away the clips that have failed too often to be tried on their own.
    @discardableResult
    public func discardStuck() -> Int {
        lock.lock(); defer { lock.unlock() }
        let stuck = clips().filter(\.isStuck)
        stuck.forEach(remove)
        return stuck.count
    }

    /// Audio whose manifest is gone (a removal cut short) is deleted.
    private func sweepOrphanAudio() {
        lock.lock(); defer { lock.unlock() }
        guard let names = try? FileManager.default.contentsOfDirectory(at: root, includingPropertiesForKeys: nil)
        else { return }
        let listed = Set(names.filter { $0.pathExtension == "json" }.map { $0.deletingPathExtension().lastPathComponent })
        for url in names where url.pathExtension == "m4a" && !listed.contains(url.deletingPathExtension().lastPathComponent) {
            try? FileManager.default.removeItem(at: url)
        }
    }
}

/// Words that have been transcribed but not yet put into their field, kept
/// across a relaunch. A target accumulates: a second clip carries on the first.
public final class CodeDictatedWords {
    private let defaults: UserDefaults
    private let key: String
    private let lock = NSLock()

    public init(defaults: UserDefaults = .standard, key: String = "code.dictatedWords") {
        self.defaults = defaults; self.key = key
    }

    private func all() -> [String: String] { defaults.dictionary(forKey: key) as? [String: String] ?? [:] }

    public func add(_ words: String, to target: String) {
        lock.lock(); defer { lock.unlock() }
        var map = all()
        map[target] = CodeDraft.appending(words, to: map[target] ?? "")
        defaults.set(map, forKey: key)
    }

    public func words(for target: String) -> String? { lock.lock(); defer { lock.unlock() }; return all()[target] }

    /// Hands the words over and forgets them.
    public func take(_ target: String) -> String? {
        lock.lock(); defer { lock.unlock() }
        var map = all()
        guard let words = map.removeValue(forKey: target) else { return nil }
        defaults.set(map, forKey: key)
        return words
    }
}

/// What one call to `CodeDictationSync.run` did.
public struct CodeDictationOutcome: Equatable, Sendable {
    /// False when another pass was already running: that pass picks up
    /// whatever this call wanted, and its caller reports it.
    public var ran = false
    public var delivered = 0
    /// Clips that came back with no words in them.
    public var silent = 0
    /// Clips the server called unusable, or whose audio was missing: dropped.
    public var refused: [String] = []
    /// Why something is still waiting, when it is.
    public var failure: String?
    /// The pass was cancelled (the screen went away); nothing to report.
    public var cancelled = false

    public init() {}
    static let notRun = CodeDictationOutcome()
}

public final class CodeDictationSync {
    private let clips: CodeDictationStore
    private let gate = NSLock()
    private var running = false
    private var again = false
    private var againForced = false

    public init(clips: CodeDictationStore) { self.clips = clips }

    /// Transcribes every waiting clip that is due and hands the words to
    /// `deliver`, which must have them stored before it returns: only then is
    /// the audio deleted. `force` (the Retry button) also tries clips that are
    /// backing off or stuck.
    ///
    /// - A clip the server calls unusable (400), or whose audio is missing or
    ///   empty, is dropped.
    /// - A lost connection, or a cancelled pass, ends the pass and counts
    ///   against nothing: every clip waits for the next one.
    /// - Any other failure is counted against that clip, which backs off, and
    ///   the pass goes on to the next: one bad clip never holds up the rest.
    ///
    /// Asked while a pass is running, it returns at once (`ran == false`) and
    /// the running pass goes round once more, so a clip added meanwhile is sent.
    public func run(using transcriber: WritingTranscriber, force: Bool = false,
                    now: () -> Date = { Date() },
                    deliver: @MainActor (CodeClip, String) throws -> Void) async -> CodeDictationOutcome {
        guard begin(force: force) else { return .notRun }
        var outcome = CodeDictationOutcome()
        outcome.ran = true
        var forced = force
        var tried = Set<String>()
        while true {
            let batch = clips.clips().filter { !tried.contains($0.id) && (forced || $0.isDue(at: now())) }
            for clip in batch {
                tried.insert(clip.id)
                if Task.isCancelled { outcome.cancelled = true; return finish(outcome) }
                let audio = clips.audio(clip)
                let size = (try? FileManager.default.attributesOfItem(atPath: audio.path)[.size] as? NSNumber)?.intValue
                guard let size else {
                    outcome.refused.append("A recording was lost before it could be transcribed.")
                    clips.remove(clip)
                    continue
                }
                if size == 0 {
                    outcome.refused.append("A recording was empty.")
                    clips.remove(clip)
                    continue
                }
                let text: String
                do {
                    text = try await transcriber.transcribeWriting(audioURL: audio)
                        .trimmingCharacters(in: .whitespacesAndNewlines)
                } catch let refusal as WritingDictationRefusal {
                    outcome.refused.append("A recording couldn't be transcribed: \(refusal.message)")
                    clips.remove(clip)
                    continue
                } catch {
                    if Self.isCancellation(error) { outcome.cancelled = true; return finish(outcome) }
                    outcome.failure = error.localizedDescription
                    if error is URLError { return finish(outcome) }
                    clips.recordFailure(clip, at: now())
                    continue
                }
                if text.isEmpty {
                    outcome.silent += 1
                } else {
                    do { try await deliver(clip, text) } catch {
                        // The words could not be stored: keep the audio.
                        if Self.isCancellation(error) { outcome.cancelled = true } else { outcome.failure = error.localizedDescription }
                        return finish(outcome)
                    }
                    outcome.delivered += 1
                }
                clips.remove(clip)
            }
            guard let next = goAgain() else { return outcome }
            forced = next
        }
    }

    public static func isCancellation(_ error: Error) -> Bool {
        if error is CancellationError { return true }
        if let url = error as? URLError, url.code == .cancelled { return true }
        return false
    }

    private func begin(force: Bool) -> Bool {
        gate.lock(); defer { gate.unlock() }
        if running {
            again = true
            againForced = againForced || force
            return false
        }
        running = true
        return true
    }

    /// Ends the pass, or says to go round again (and whether forced).
    private func goAgain() -> Bool? {
        gate.lock(); defer { gate.unlock() }
        if again {
            let forced = againForced
            again = false; againForced = false
            return forced
        }
        running = false
        return nil
    }

    private func finish(_ outcome: CodeDictationOutcome) -> CodeDictationOutcome {
        gate.lock(); defer { gate.unlock() }
        running = false; again = false; againForced = false
        return outcome
    }
}

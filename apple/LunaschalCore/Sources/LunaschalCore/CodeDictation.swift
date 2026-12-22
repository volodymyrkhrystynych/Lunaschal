import Foundation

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

    public init(id: String = ULID.make(), target: String, createdAt: Date = Date()) {
        self.id = id; self.target = target; self.createdAt = createdAt
    }
}

public enum CodeDictation {
    /// The target of the new-task field; a reply's is its task's id.
    public static let newTask = "new"
}

public final class CodeDictationStore {
    public let root: URL
    private let lock = NSRecursiveLock()

    public init(root: URL) throws {
        self.root = root
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    }

    private func manifest(_ id: String) -> URL { root.appendingPathComponent("\(id).json") }
    public func audio(_ clip: CodeClip) -> URL { root.appendingPathComponent("\(clip.id).m4a") }

    /// Takes the recorded file over, moving it out of wherever it was recorded.
    @discardableResult
    public func add(_ audioURL: URL, target: String, at date: Date = Date()) throws -> CodeClip {
        lock.lock(); defer { lock.unlock() }
        let clip = CodeClip(target: target, createdAt: date)
        try FileManager.default.moveItem(at: audioURL, to: audio(clip))
        try JSONEncoder().encode(clip).write(to: manifest(clip.id), options: .atomic)
        return clip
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

    public func remove(_ clip: CodeClip) {
        lock.lock(); defer { lock.unlock() }
        try? FileManager.default.removeItem(at: audio(clip))
        try? FileManager.default.removeItem(at: manifest(clip.id))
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

public final class CodeDictationSync {
    private let clips: CodeDictationStore
    private let gate = NSLock()
    private var running = false

    public init(clips: CodeDictationStore) { self.clips = clips }

    /// Transcribes every waiting clip and hands the words to `deliver`, which
    /// must have them stored before it returns: only then is the audio deleted.
    /// A clip the server calls unusable is dropped. Any other failure (a lost
    /// connection above all) leaves the clip and ends the pass, to be tried again
    /// when the app next runs or the server is back. Returns what was unusable.
    public func run(using transcriber: WritingTranscriber,
                    deliver: @MainActor (CodeClip, String) throws -> Void) async throws -> [String] {
        guard begin() else { return [] }
        defer { end() }
        var refused: [String] = []
        for clip in clips.clips() {
            try Task.checkCancellation()
            do {
                let text = try await transcriber.transcribeWriting(audioURL: clips.audio(clip))
                    .trimmingCharacters(in: .whitespacesAndNewlines)
                if !text.isEmpty { try await deliver(clip, text) }
                clips.remove(clip)
            } catch let refusal as WritingDictationRefusal {
                refused.append("A recording couldn't be transcribed: \(refusal.message)")
                clips.remove(clip)
            }
        }
        return refused
    }

    private func begin() -> Bool {
        gate.lock(); defer { gate.unlock() }
        if running { return false }
        running = true
        return true
    }

    private func end() {
        gate.lock(); defer { gate.unlock() }
        running = false
    }
}

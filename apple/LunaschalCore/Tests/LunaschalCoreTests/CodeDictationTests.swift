import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif
import XCTest
@testable import LunaschalCore

final class CodeDictationTests: XCTestCase {
    private var root: URL!

    override func setUpWithError() throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent("code-dictation-\(UUID().uuidString)")
    }

    override func tearDown() { try? FileManager.default.removeItem(at: root) }

    private func recording(_ bytes: String = "audio") throws -> URL {
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("rec-\(UUID().uuidString).m4a")
        try Data(bytes.utf8).write(to: url)
        return url
    }

    private struct Transcriber: WritingTranscriber {
        let reply: (URL) async throws -> String
        func transcribeWriting(audioURL: URL) async throws -> String { try await reply(audioURL) }
    }

    private func text(_ url: URL) throws -> String { try String(contentsOf: url, encoding: .utf8) }

    func testAClipIsMovedInAndKeptWithItsTarget() throws {
        let store = try CodeDictationStore(root: root)
        let url = try recording()
        let clip = try store.add(url, target: "task-1")
        XCTAssertFalse(FileManager.default.fileExists(atPath: url.path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: store.audio(clip).path))
        // A fresh store over the same folder (a relaunch) still finds it.
        XCTAssertEqual(try CodeDictationStore(root: root).clips().map(\.target), ["task-1"])
        XCTAssertEqual(store.clips(for: CodeDictation.newTask), [])
    }

    func testALostConnectionKeepsTheClipForNextTime() async throws {
        // The reported case: leave the app mid-upload, "Connection lost".
        let store = try CodeDictationStore(root: root)
        try store.add(try recording(), target: CodeDictation.newTask)
        let sync = CodeDictationSync(clips: store)
        let lost = await sync.run(using: Transcriber { _ in throw URLError(.networkConnectionLost) }) { _, _ in
            XCTFail("nothing was transcribed")
        }
        XCTAssertTrue(lost.ran)
        XCTAssertNotNil(lost.failure)
        XCTAssertEqual(store.clips().count, 1)
        // The connection is not the clip's fault: nothing counted, no wait.
        XCTAssertEqual(store.clips().first?.attempts, 0)
        XCTAssertNil(store.clips().first?.retryAfter)
        // Back online: the same clip goes through, and is only then deleted.
        var delivered: [(String, String)] = []
        let outcome = await sync.run(using: Transcriber { _ in "  fix the streak  " }) { clip, words in
            delivered.append((clip.target, words))
        }
        XCTAssertEqual(outcome.refused, [])
        XCTAssertNil(outcome.failure)
        XCTAssertEqual(outcome.delivered, 1)
        XCTAssertEqual(delivered.first?.0, CodeDictation.newTask)
        XCTAssertEqual(delivered.first?.1, "fix the streak")
        XCTAssertEqual(store.clips(), [])
    }

    func testACancelledPassReportsNothingAndKeepsTheClip() async throws {
        // Leaving the screen cancels the upload with URLError.cancelled.
        let store = try CodeDictationStore(root: root)
        try store.add(try recording(), target: "t")
        let outcome = await CodeDictationSync(clips: store).run(using: Transcriber { _ in throw URLError(.cancelled) }) { _, _ in }
        XCTAssertTrue(outcome.cancelled)
        XCTAssertNil(outcome.failure)
        XCTAssertEqual(store.clips().first?.attempts, 0)
    }

    func testTheAudioStaysIfTheWordsCouldNotBeStored() async throws {
        let store = try CodeDictationStore(root: root)
        try store.add(try recording(), target: "t")
        struct Full: Error {}
        let outcome = await CodeDictationSync(clips: store).run(using: Transcriber { _ in "words" }) { _, _ in throw Full() }
        XCTAssertNotNil(outcome.failure)
        XCTAssertEqual(outcome.delivered, 0)
        XCTAssertEqual(store.clips().count, 1)
    }

    func testAnUnusableClipIsDroppedAndTheRestGoOn() async throws {
        let store = try CodeDictationStore(root: root)
        try store.add(try recording("short"), target: "a", at: Date(timeIntervalSince1970: 1))
        try store.add(try recording("fine"), target: "b", at: Date(timeIntervalSince1970: 2))
        var got: [String] = []
        let outcome = await CodeDictationSync(clips: store).run(using: Transcriber { url in
            if try self.text(url) == "short" { throw WritingDictationRefusal(message: "Audio too short.") }
            return "hello"
        }) { clip, _ in got.append(clip.target) }
        XCTAssertEqual(got, ["b"])
        XCTAssertEqual(outcome.refused, ["A recording couldn't be transcribed: Audio too short."])
        XCTAssertEqual(store.clips(), [])
    }

    func testAServerFailureBacksOffThatClipAndTheNextStillGoes() async throws {
        // A 500 for one clip (audio the server can't decode) must neither be
        // uploaded on every poll nor hold up the clips spoken after it.
        let store = try CodeDictationStore(root: root)
        try store.add(try recording("broken"), target: "a", at: Date(timeIntervalSince1970: 1))
        try store.add(try recording("fine"), target: "b", at: Date(timeIntervalSince1970: 2))
        let sync = CodeDictationSync(clips: store)
        var uploads = 0
        let transcriber = Transcriber { url in
            uploads += 1
            if try self.text(url) == "broken" { throw HTTPFailure(status: 500) }
            return "hello"
        }
        var clock = Date(timeIntervalSince1970: 1000)
        var got: [String] = []
        let first = await sync.run(using: transcriber, now: { clock }) { clip, _ in got.append(clip.target) }
        XCTAssertEqual(got, ["b"])
        XCTAssertNotNil(first.failure)
        XCTAssertEqual(uploads, 2)
        let broken = try XCTUnwrap(store.clips().first)
        XCTAssertEqual(broken.attempts, 1)

        // The next poll, a moment later, leaves it alone.
        _ = await sync.run(using: transcriber, now: { clock }) { _, _ in }
        XCTAssertEqual(uploads, 2)
        // Retry tries it at once.
        _ = await sync.run(using: transcriber, force: true, now: { clock }) { _, _ in }
        XCTAssertEqual(uploads, 3)

        // Once its wait is over it is tried again, until it has failed too often.
        for _ in 0..<10 {
            clock = clock.addingTimeInterval(3601)
            _ = await sync.run(using: transcriber, now: { clock }) { _, _ in }
        }
        // One upload for the clip that worked, then every attempt of the broken one (the forced one included).
        XCTAssertEqual(uploads, 1 + CodeDictation.maxAttempts)
        XCTAssertTrue(try XCTUnwrap(store.clips().first).isStuck)
        XCTAssertEqual(store.discardStuck(), 1)
        XCTAssertEqual(store.clips(), [])
    }

    func testMissingOrEmptyAudioIsDroppedAndOrphanAudioSwept() async throws {
        let store = try CodeDictationStore(root: root)
        let lost = try store.add(try recording(), target: "a", at: Date(timeIntervalSince1970: 1))
        try FileManager.default.removeItem(at: store.audio(lost))
        try store.add(try recording(""), target: "b", at: Date(timeIntervalSince1970: 2))
        let outcome = await CodeDictationSync(clips: store).run(using: Transcriber { _ in
            XCTFail("nothing worth sending"); return ""
        }) { _, _ in }
        XCTAssertEqual(outcome.refused.count, 2)
        XCTAssertEqual(store.clips(), [])

        // Audio with no manifest (a removal cut short) is cleared on the next launch.
        let orphan = root.appendingPathComponent("orphan.m4a")
        try Data("x".utf8).write(to: orphan)
        _ = try CodeDictationStore(root: root)
        XCTAssertFalse(FileManager.default.fileExists(atPath: orphan.path))
    }

    func testAClipAddedDuringAPassIsSentByThatPass() async throws {
        let store = try CodeDictationStore(root: root)
        try store.add(try recording("one"), target: "a", at: Date(timeIntervalSince1970: 1))
        let sync = CodeDictationSync(clips: store)
        var second: CodeDictationOutcome?
        var got: [String] = []
        let outcome = await sync.run(using: Transcriber { url in
            if try self.text(url) == "one" {
                // A reply dictated while the first clip is uploading.
                try store.add(try self.recording("two"), target: "b", at: Date(timeIntervalSince1970: 2))
                second = await sync.run(using: Transcriber { _ in "x" }) { _, _ in XCTFail("not this pass") }
            }
            return "words"
        }) { clip, _ in got.append(clip.target) }
        XCTAssertEqual(second?.ran, false)
        XCTAssertTrue(outcome.ran)
        XCTAssertEqual(got, ["a", "b"])
        XCTAssertEqual(store.clips(), [])
    }

    func testASilentClipIsCountedAndDeleted() async throws {
        let store = try CodeDictationStore(root: root)
        try store.add(try recording(), target: "a")
        let outcome = await CodeDictationSync(clips: store).run(using: Transcriber { _ in "   " }) { _, _ in
            XCTFail("no words to deliver")
        }
        XCTAssertEqual(outcome.silent, 1)
        XCTAssertEqual(store.clips(), [])
    }

    func testAClipFromBeforeTheRetryFieldsStillDecodes() throws {
        let json = #"{"id":"01J","target":"new","createdAt":0}"#
        let clip = try JSONDecoder().decode(CodeClip.self, from: Data(json.utf8))
        XCTAssertEqual(clip.attempts, 0)
        XCTAssertTrue(clip.isDue(at: Date()))
    }

    func testWordsWaitAcrossARelaunchAndAccumulate() throws {
        let suite = "code-dictation-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        CodeDictatedWords(defaults: defaults).add("fix the streak", to: "new")
        CodeDictatedWords(defaults: defaults).add("and add a test", to: "new")
        let later = CodeDictatedWords(defaults: defaults)
        XCTAssertEqual(later.words(for: "other"), nil)
        XCTAssertEqual(later.take("new"), "fix the streak and add a test")
        XCTAssertNil(later.take("new"))
    }
}

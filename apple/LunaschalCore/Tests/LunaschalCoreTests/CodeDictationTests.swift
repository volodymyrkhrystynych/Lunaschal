import Foundation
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
        let reply: (URL) throws -> String
        func transcribeWriting(audioURL: URL) async throws -> String { try reply(audioURL) }
    }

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
        do {
            _ = try await sync.run(using: Transcriber { _ in throw URLError(.networkConnectionLost) }) { _, _ in
                XCTFail("nothing was transcribed")
            }
            XCTFail("a network failure ends the pass")
        } catch let error as URLError {
            XCTAssertEqual(error.code, .networkConnectionLost)
        }
        XCTAssertEqual(store.clips().count, 1)
        // Back online: the same clip goes through, and is only then deleted.
        var delivered: [(String, String)] = []
        let refused = try await sync.run(using: Transcriber { _ in "  fix the streak  " }) { clip, words in
            delivered.append((clip.target, words))
        }
        XCTAssertEqual(refused, [])
        XCTAssertEqual(delivered.count, 1)
        XCTAssertEqual(delivered.first?.0, CodeDictation.newTask)
        XCTAssertEqual(delivered.first?.1, "fix the streak")
        XCTAssertEqual(store.clips(), [])
    }

    func testTheAudioStaysIfTheWordsCouldNotBeStored() async throws {
        let store = try CodeDictationStore(root: root)
        try store.add(try recording(), target: "t")
        struct Full: Error {}
        do {
            _ = try await CodeDictationSync(clips: store).run(using: Transcriber { _ in "words" }) { _, _ in throw Full() }
            XCTFail("delivery failed")
        } catch is Full {}
        XCTAssertEqual(store.clips().count, 1)
    }

    func testAnUnusableClipIsDroppedAndTheRestGoOn() async throws {
        let store = try CodeDictationStore(root: root)
        try store.add(try recording("empty"), target: "a", at: Date(timeIntervalSince1970: 1))
        try store.add(try recording("fine"), target: "b", at: Date(timeIntervalSince1970: 2))
        var got: [String] = []
        let refused = try await CodeDictationSync(clips: store).run(using: Transcriber { url in
            if try String(contentsOf: url, encoding: .utf8) == "empty" {
                throw WritingDictationRefusal(message: "The clip was empty.")
            }
            return "hello"
        }) { clip, _ in got.append(clip.target) }
        XCTAssertEqual(got, ["b"])
        XCTAssertEqual(refused.count, 1)
        XCTAssertEqual(store.clips(), [])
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

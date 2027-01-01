import XCTest
@testable import LunaschalCore

final class WritingGoalPhotoTests: XCTestCase {
    private let text = "One.\n![](photo:A)\nTwo."

    func testPhotoMarkersAreNotWordsAndAreFound() {
        XCTAssertEqual(WritingStats.words(text), 2)
        XCTAssertEqual(WritingStats.words("a![](photo:A)b"), 2)
        XCTAssertEqual(WritingPhotos.find(text), [.init(id: "A", location: 5, length: 12)])
        XCTAssertEqual(WritingPhotos.readable(text), "One.\n[photo]\nTwo.")
    }

    func testPositionsTranslateBetweenStoredAndShownText() {
        XCTAssertEqual(WritingPhotos.displayOffset(5, in: text), 5)
        XCTAssertEqual(WritingPhotos.displayOffset(17, in: text), 6)
        XCTAssertEqual(WritingPhotos.displayOffset(9, in: text), 6)
        XCTAssertEqual(WritingPhotos.storedOffset(5, in: text), 5)
        XCTAssertEqual(WritingPhotos.storedOffset(6, in: text), 17)
        XCTAssertEqual(WritingPhotos.storedOffset(8, in: text), 19)
    }

    func testAPhotoGoesOnItsOwnLine() {
        XCTAssertEqual(WritingPhotos.insertion(["A"], at: 4, in: "One.Two."), "\n![](photo:A)\n")
        XCTAssertEqual(WritingPhotos.insertion(["A"], at: 0, in: ""), "![](photo:A)\n")
    }

    func testGoalCountsWhatTheServerHasNotSeenAndExtendsTheStreak() {
        let state = WritingGoalState(unit: .minutes, amount: 10, today: "2026-12-30", todaySeconds: 540, streak: 2,
                                     days: [.init(day: "2026-12-30", words: 0, seconds: 540, met: false)])
        let before = state.today("2026-12-30", unsyncedWords: 0, unsentSeconds: 0)
        XCTAssertEqual([before.done, before.streak], [9, 2])
        let after = state.today("2026-12-30", unsyncedWords: 0, unsentSeconds: 60)
        XCTAssertEqual([after.done, after.streak], [10, 3])
        XCTAssertEqual(after.summary, "10 of 10 minutes")
        // Yesterday's copy: today starts from nothing, and an unmet day ended the run.
        let stale = state.today("2026-12-31", unsyncedWords: 0, unsentSeconds: 0)
        XCTAssertEqual([stale.done, stale.streak], [0, 0])
    }

    func testTimeIsKeptUntilSentAndAReportCarriesTheTotal() async throws {
        final class Spy: WritingTimeTransport {
            var reports: [Int] = []
            var down = true
            func reportWritingSession(_ id: String, seconds: Int, startedAt: Date) async throws {
                if down { throw URLError(.notConnectedToInternet) }
                reports.append(seconds)
            }
        }
        let file = FileManager.default.temporaryDirectory.appendingPathComponent(ULID.make())
        defer { try? FileManager.default.removeItem(at: file) }
        let store = WritingTimeStore(file: file)
        let now = Date()
        let id = store.count(into: nil, now: now)
        XCTAssertEqual(store.count(into: id, now: now), id)
        store.save()
        let spy = Spy()
        try? await store.push(using: spy)
        XCTAssertEqual(WritingTimeStore(file: file).unsentSeconds(day: DayKey.of(now)), 2)
        spy.down = false
        try await store.push(using: spy)
        XCTAssertEqual(spy.reports, [2])
        XCTAssertEqual(store.unsentSeconds(day: DayKey.of(now)), 0)
        XCTAssertNotEqual(store.count(into: id, now: now.addingTimeInterval(86_400)), id)
    }

    func testPhotosWaitForTheServerAndSurviveBeingOffline() async throws {
        final class Spy: WritingPhotoTransport {
            var sent: [String] = []
            var down = true
            func uploadWritingPhoto(_ id: String, project: String, file: URL) async throws {
                if down { throw URLError(.notConnectedToInternet) }
                sent.append("\(project)/\(id)")
            }
        }
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(ULID.make())
        defer { try? FileManager.default.removeItem(at: root) }
        let store = try WritingPhotoStore(root: root)
        let id = try store.add(Data([1]), project: "P", id: "A")
        let spy = Spy()
        _ = try? await store.push(using: spy)
        XCTAssertEqual(store.pending().map(\.id), [id])
        spy.down = false
        _ = try await store.push(using: spy)
        XCTAssertEqual(spy.sent, ["P/A"])
        XCTAssertTrue(store.pending().isEmpty)
        XCTAssertEqual(store.data("A"), Data([1]))
    }
}

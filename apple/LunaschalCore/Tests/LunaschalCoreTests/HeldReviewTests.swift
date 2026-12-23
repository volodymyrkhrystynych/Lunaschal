import Foundation
import XCTest
@testable import LunaschalCore

/// The Watch holds a stopped clip for Keep / Discard. While it waits, the app
/// may be killed; the clip must come back as the same question, not as an
/// interrupted recording that only a manual recovery ever sends.
final class HeldReviewTests: XCTestCase {
    private var root: URL!
    private var store: CaptureStore!

    override func setUpWithError() throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        store = try CaptureStore(root: root)
    }

    override func tearDownWithError() throws { try? FileManager.default.removeItem(at: root) }

    private func recording() throws -> Capture {
        let capture = Capture(mode: .record)
        try store.save(capture)
        try Data("audio".utf8).write(to: store.audioURL(capture))
        return capture
    }

    func testAHeldClipSurvivesARelaunchAsTheSameQuestion() throws {
        let held = try recording()
        let other = try recording()
        try store.holdForReview(held.id, length: 7200)

        let relaunched = try CaptureStore(root: root)
        try relaunched.recoverInterruptedRecordings()
        XCTAssertEqual(relaunched.heldReview(), HeldReview(id: held.id, length: 7200))
        XCTAssertEqual(try relaunched.load(held.id).state, .recording)
        // A clip that was not held is still recovered as interrupted.
        XCTAssertEqual(try relaunched.load(other.id).state, .interrupted)
        // The hold file is not mistaken for a capture.
        XCTAssertEqual(Set(try relaunched.list().map(\.id)), [held.id, other.id])

        // Keep: filed, and the question is gone.
        try relaunched.finishRecording(held.id)
        relaunched.clearHeldReview()
        XCTAssertNil(relaunched.heldReview())
        XCTAssertEqual(try relaunched.load(held.id).state, .pending)
    }

    func testAHoldForAClipNoLongerRecordingIsForgotten() throws {
        let held = try recording()
        try store.holdForReview(held.id, length: 60)
        try store.discardRecording(held.id)
        XCTAssertNil(store.heldReview())
        XCTAssertNil(try CaptureStore(root: root).heldReview())
    }
}

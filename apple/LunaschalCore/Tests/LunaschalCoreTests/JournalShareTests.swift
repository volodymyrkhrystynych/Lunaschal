import XCTest
@testable import LunaschalCore

final class JournalShareTests: XCTestCase {
    private let utc = TimeZone(identifier: "UTC")!
    private let enUS = Locale(identifier: "en_US_POSIX")
    private var noon: Date { JournalTimestamp.parse("2026-11-29T12:05:00Z")! }

    func testEntryTextIsTitleDateThenBody() {
        let text = JournalShare.text(title: "Walk", content: "  Saw a heron.\n", createdAt: noon,
                                     timeZone: utc, locale: enUS)
        XCTAssertEqual(text, "Walk\n29 Nov 2026, 12:05\n\nSaw a heron.")
    }

    func testUntitledEntryStartsWithItsDate() {
        let text = JournalShare.text(title: "", content: "Body", createdAt: noon, timeZone: utc, locale: enUS)
        XCTAssertEqual(text, "29 Nov 2026, 12:05\n\nBody")
    }

    func testEntryWithNoWordsHasNothingToCopy() {
        XCTAssertEqual(JournalShare.text(title: nil, content: " \n", createdAt: noon), "")
    }

    func testEntryWithNoDateIsJustItsWords() {
        XCTAssertEqual(JournalShare.text(title: "T", content: "B", createdAt: nil), "T\n\nB")
        XCTAssertEqual(JournalShare.text(title: nil, content: "B", createdAt: nil), "B")
    }

    private func photo(name: String, mime: String) -> JournalAttachmentItem {
        JournalAttachmentItem(id: "01ABC", entryID: "e", kind: "image", name: name, mime: mime)
    }

    func testFileNameKeepsItsOwnExtension() {
        XCTAssertEqual(JournalShare.fileName(for: photo(name: "IMG_0001.HEIC", mime: "image/heic")), "IMG_0001.HEIC")
    }

    func testFileNameGainsAnExtensionFromItsType() {
        XCTAssertEqual(JournalShare.fileName(for: photo(name: "lunch", mime: "image/jpeg")), "lunch.jpg")
        XCTAssertEqual(JournalShare.fileName(for: photo(name: "", mime: "image/png; charset=binary")), "01ABC.png")
    }

    func testFileNameCannotEscapeItsFolder() {
        XCTAssertEqual(JournalShare.fileName(for: photo(name: "../a/b.jpg", mime: "image/jpeg")), "..-a-b.jpg")
    }

    func testUnknownTypeIsLeftBare() {
        XCTAssertEqual(JournalShare.fileName(for: photo(name: "", mime: "application/x-odd")), "01ABC")
    }
}

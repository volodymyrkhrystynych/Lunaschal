import XCTest
@testable import LunaschalCore

final class FicCommentaryRefTests: XCTestCase {
    func testReadsRefsInOrderAndSkipsMalformedOnes() {
        let data: [String: JSONValue] = ["ficRefs": .array([
            .object(["ficId": .string("F1"), "chapterId": .string("C1")]),
            .object(["ficId": .string("F2"), "chapterId": .null]),
            .object(["chapterId": .string("C3")]),
            .object(["ficId": .string(""), "chapterId": .string("C4")]),
        ])]
        XCTAssertEqual(FicCommentaryRef.refs(in: data), [
            FicCommentaryRef(ficID: "F1", chapterID: "C1"),
            FicCommentaryRef(ficID: "F2", chapterID: nil),
        ])
    }

    func testAnEntryWithoutRefsHasNone() {
        XCTAssertEqual(FicCommentaryRef.refs(in: ["content": .string("hi")]), [])
        XCTAssertEqual(FicCommentaryRef.refs(in: nil), [])
    }

    func testLabelNamesTheFicAndChapter() {
        XCTAssertEqual(FicCommentaryRef.label(ficTitle: "Worm", chapterTitle: "Gestation 1.1"), "Worm › Gestation 1.1")
        XCTAssertEqual(FicCommentaryRef.label(ficTitle: "Worm", chapterTitle: nil), "Worm")
        XCTAssertEqual(FicCommentaryRef.label(ficTitle: "Worm", chapterTitle: ""), "Worm")
        XCTAssertEqual(FicCommentaryRef.label(ficTitle: nil, chapterTitle: "Gestation 1.1"), "Gestation 1.1")
        XCTAssertNil(FicCommentaryRef.label(ficTitle: nil, chapterTitle: nil))
    }
}

import XCTest
@testable import LunaschalCore

final class ChatTodoExpandTests: XCTestCase {
    private func todo(_ title: String, notes: String? = nil, reason: String? = nil) -> ChatTodo {
        ChatTodo(id: "1", title: title, notes: notes, due: nil, priority: 3, done: false, reason: reason)
    }

    func testOnlyARowWithMoreToReadExpands() {
        XCTAssertFalse(todo("Buy milk").hasMoreToShow)
        XCTAssertFalse(todo("Buy milk", notes: "", reason: "").hasMoreToShow)
        XCTAssertTrue(todo("Buy milk", notes: "The oat one").hasMoreToShow)
        XCTAssertTrue(todo("Buy milk", reason: "Out since Monday").hasMoreToShow)
    }

    func testALongTitleExpandsToo() {
        XCTAssertFalse(todo(String(repeating: "x", count: ChatTodo.longTitle)).hasMoreToShow)
        XCTAssertTrue(todo(String(repeating: "x", count: ChatTodo.longTitle + 1)).hasMoreToShow)
    }
}

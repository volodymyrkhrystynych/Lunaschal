import XCTest
import LunaschalCore
@testable import Lunaschal

@MainActor
final class DayMapEditorTests: XCTestCase {
    private var root: URL!
    private var drafts: MapDrawingDrafts { MapDrawingDrafts(root: root) }
    private let day = "2026-07-08"

    override func setUp() {
        root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    }

    override func tearDown() { try? FileManager.default.removeItem(at: root) }

    private func stroke(_ id: String) -> MapStroke {
        MapStroke(id: id, tool: .pen, color: "#000000", width: 4, points: [[43.65, -79.38], [43.66, -79.37]])
    }

    /// Runs `during` while the first save is on its way, then answers.
    @MainActor private final class Server: MapDrawingAPI {
        var drawing = MapDrawing()
        var during: (() -> Void)?
        var failure: Error?
        func saveDrawing(day: String, revision: Int, strokes: [MapStroke]) async throws -> DrawingSaveResult {
            during?(); during = nil
            if let failure { throw failure }
            guard revision == drawing.revision else { return .conflict(drawing) }
            drawing = MapDrawing(revision: revision + 1, strokes: strokes)
            return .saved(revision: drawing.revision, imageUrl: nil)
        }
    }

    func testAStrokeDrawnWhileSavingIsSentToo() async {
        let server = Server(), editor = DayMapEditor(day: day, drafts: drafts)
        editor.open(MapDrawing())
        editor.edit { $0.add(self.stroke("first-001")) }
        server.during = { editor.edit { $0.add(self.stroke("second-01")) } }
        let confirmed = await editor.save(api: server)
        XCTAssertEqual(server.drawing.strokes.map(\.id), ["first-001", "second-01"])
        XCTAssertEqual(confirmed, server.drawing)
        XCTAssertNil(drafts.load(day), "nothing is left to send")
    }

    func testAStrokeUndoneWhileSavingDoesNotComeBack() async {
        let server = Server(), editor = DayMapEditor(day: day, drafts: drafts)
        editor.open(MapDrawing())
        editor.edit { $0.add(self.stroke("first-001")) }
        server.during = { editor.edit { $0.undo() } }
        _ = await editor.save(api: server)
        XCTAssertEqual(server.drawing.strokes, [])
        XCTAssertEqual(editor.session?.strokes, [])
    }

    func testAFailedSaveKeepsWhatWasDrawnMeanwhileOnDisk() async {
        let server = Server(), editor = DayMapEditor(day: day, drafts: drafts)
        server.failure = URLError(.timedOut)
        editor.open(MapDrawing())
        editor.edit { $0.add(self.stroke("first-001")) }
        server.during = { editor.edit { $0.add(self.stroke("second-01")) } }
        let confirmed = await editor.save(api: server)
        XCTAssertNil(confirmed)
        XCTAssertEqual(drafts.load(day)?.strokes.map(\.id), ["first-001", "second-01"])
        XCTAssertNotNil(editor.status)
        // The next time the map opens, it is sent.
        server.failure = nil
        let reopened = DayMapEditor(day: day, drafts: drafts)
        reopened.open(MapDrawing())
        _ = await reopened.save(api: server)
        XCTAssertEqual(server.drawing.strokes.count, 2)
    }

    func testARefusalIsNotCalledUnreachable() async {
        let server = Server(), editor = DayMapEditor(day: day, drafts: drafts)
        server.failure = HTTPFailure(status: 413)
        editor.open(MapDrawing())
        editor.edit { $0.add(self.stroke("first-001")) }
        _ = await editor.save(api: server)
        XCTAssertEqual(editor.status, "Saved on this phone, but the server refused it (HTTP 413).")
    }
}

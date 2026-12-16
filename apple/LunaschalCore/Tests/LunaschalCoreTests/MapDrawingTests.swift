import Foundation
import XCTest
@testable import LunaschalCore

final class MapDrawingTests: XCTestCase {
    private func stroke(_ id: String, color: String = "#dc2626") -> MapStroke {
        MapStroke(id: id, tool: .pen, color: color, width: 4, points: [[43.65, -79.38, 0.5], [43.66, -79.37]])
    }

    func testTheDayGeoDecodes() throws {
        let geo = try JSONDecoder().decode(DayGeo.self, from: Data("""
        {"date":"2026-07-08",
         "lines":[{"style":"track","mode":"fine","coords":[[43.65,-79.38,1783000000],[43.651,-79.38,1783000060]]},
                  {"style":"jump","mode":null,"coords":[[43.651,-79.38,1783000060],[43.66,-79.38,1783003600]]}],
         "points":[],
         "stays":[{"lat":43.66,"lon":-79.38,"arrived":1783003600,"departed":null,"role":"work"}],
         "pins":[{"kind":"food","id":"M1","ts":1783005000,"lat":43.66,"lon":-79.38,"label":"Ramen"}],
         "drawing":{"revision":2,"strokes":[{"id":"stroke-0001","tool":"highlight","color":"#facc15",
           "width":18,"points":[[43.65,-79.38],[43.66,-79.37,0.4]]}]}}
        """.utf8))
        XCTAssertEqual(geo.lines.map(\.style), ["track", "jump"])
        XCTAssertNil(geo.lines[1].mode)
        XCTAssertEqual(geo.stays.first?.role, "work")
        XCTAssertEqual(geo.pins.first?.label, "Ramen")
        XCTAssertEqual(geo.drawing.strokes.first?.tool, .highlight)
        XCTAssertEqual(geo.coordinates.count, 4 + 1 + 1 + 2)
    }

    func testAStrokeEncodesAsTheServerReadsIt() throws {
        let json = try JSONSerialization.jsonObject(with: JSONEncoder().encode(stroke("stroke-0001"))) as? [String: Any]
        XCTAssertEqual(json?["tool"] as? String, "pen")
        XCTAssertEqual(json?["color"] as? String, "#dc2626")
        XCTAssertEqual((json?["points"] as? [[Double]])?.first, [43.65, -79.38, 0.5])
        let id = MapStroke.newID()
        XCTAssertTrue((8...64).contains(id.count))
        XCTAssertTrue(id.allSatisfy { $0.isLetter || $0.isNumber })
    }

    func testDrawingErasingAndUndo() {
        var session = MapDrawingSession(base: MapDrawing(revision: 1, strokes: [stroke("server-1")]))
        XCTAssertFalse(session.hasChanges)
        session.add(stroke("local-01"))
        XCTAssertEqual(session.strokes.map(\.id), ["server-1", "local-01"])
        session.erase(["server-1"])
        XCTAssertEqual(session.strokes.map(\.id), ["local-01"])
        session.undo()
        XCTAssertEqual(session.strokes.map(\.id), ["server-1", "local-01"])
        session.undo()
        XCTAssertEqual(session.strokes.map(\.id), ["server-1"])
        XCTAssertFalse(session.hasChanges)
        session.redo()
        XCTAssertEqual(session.strokes.map(\.id), ["server-1", "local-01"])
        // Erasing a stroke drawn this sitting, then undoing, brings it back.
        session.erase(["local-01"])
        XCTAssertEqual(session.strokes.map(\.id), ["server-1"])
        session.undo()
        XCTAssertEqual(session.strokes.map(\.id), ["server-1", "local-01"])
        XCTAssertTrue(session.canRedo)
    }

    func testARefusedSaveIsReplayedOntoTheOtherDevicesDrawing() {
        var session = MapDrawingSession(base: MapDrawing(revision: 1, strokes: [stroke("server-1"), stroke("server-2")]))
        session.add(stroke("local-01"))
        session.erase(["server-1"])
        // Meanwhile the iPad added one and erased server-2.
        session.rebase(onto: MapDrawing(revision: 2, strokes: [stroke("server-1"), stroke("ipad-001")]))
        XCTAssertEqual(session.base.revision, 2)
        XCTAssertEqual(session.strokes.map(\.id), ["ipad-001", "local-01"])
        XCTAssertTrue(session.hasChanges)
    }

    func testSyncRetriesAConflictAndThenSaves() async throws {
        actor FakeServer: MapDrawingAPI {
            var drawing = MapDrawing(revision: 5, strokes: [MapStroke(id: "ipad-001", tool: .pen, color: "#000000",
                                                                    width: 2, points: [[1, 2]])])
            var calls = 0
            func saveDrawing(day: String, revision: Int, strokes: [MapStroke]) async throws -> DrawingSaveResult {
                calls += 1
                guard revision == drawing.revision else { return .conflict(drawing) }
                drawing = MapDrawing(revision: revision + 1, strokes: strokes)
                return .saved(revision: revision + 1, imageUrl: "/api/location/days/\(day)/map.png?v=x")
            }
        }
        let server = FakeServer()
        var session = MapDrawingSession(base: MapDrawing(revision: 4, strokes: []))
        session.add(stroke("local-01"))
        let url = try await MapDrawingSync.save(&session, day: "2026-07-08", api: server)
        XCTAssertEqual(url, "/api/location/days/2026-07-08/map.png?v=x")
        let saved = await server.drawing
        let calls = await server.calls
        XCTAssertEqual(calls, 2)
        XCTAssertEqual(saved.strokes.map(\.id), ["ipad-001", "local-01"])
        XCTAssertEqual(session.base.revision, 6)
        XCTAssertFalse(session.hasChanges)
    }

    func testUndoingASavedStrokeErasesIt() {
        var session = MapDrawingSession(base: MapDrawing(revision: 1))
        session.add(stroke("local-01"))
        session.rebase(onto: MapDrawing(revision: 2, strokes: session.strokes), saved: true)
        XCTAssertFalse(session.hasChanges)
        session.undo()
        XCTAssertEqual(session.strokes, [])
        XCTAssertTrue(session.hasChanges, "the server still has it")
        session.redo()
        XCTAssertEqual(session.strokes.map(\.id), ["local-01"])
        XCTAssertFalse(session.hasChanges)
    }

    func testEditsMadeWhileASaveIsInFlightAreStillToSend() {
        var live = MapDrawingSession(base: MapDrawing(revision: 1, strokes: [stroke("server-1"), stroke("server-2")]))
        live.add(stroke("local-01"))
        let sent = live
        live.undo()
        live.add(stroke("local-02"))
        live.erase(["server-1"])
        // Meanwhile the iPad had added one and erased server-2.
        live.settle(sent: sent, saved: MapDrawing(revision: 3, strokes: [stroke("server-1"), stroke("ipad-001"),
                                                                         stroke("local-01")]))
        XCTAssertEqual(live.base.revision, 3)
        XCTAssertEqual(live.strokes.map(\.id), ["ipad-001", "local-02"])
        XCTAssertTrue(live.hasChanges)
        live.undo()
        XCTAssertEqual(live.strokes.map(\.id), ["server-1", "ipad-001", "local-02"])
    }

    func testASaveWithNothingNewLeavesNothingToSend() {
        var live = MapDrawingSession(base: MapDrawing(revision: 1, strokes: [stroke("server-1")]))
        live.add(stroke("local-01"))
        live.settle(sent: live, saved: MapDrawing(revision: 2, strokes: live.strokes))
        XCTAssertFalse(live.hasChanges)
        XCTAssertTrue(live.canUndo)
        XCTAssertEqual(live.strokes.map(\.id), ["server-1", "local-01"])
    }

    func testAnUnsentEraseOutlivesAnOlderOfflineCopy() {
        let saved = MapDrawing(revision: 2, strokes: [stroke("local-01")])
        var draft = MapDrawingSession(base: saved)
        draft.erase(["local-01"])
        // The copy on the phone is from before local-01 was saved.
        XCTAssertEqual(MapDrawingSession.resume(draft, server: MapDrawing(revision: 1)), draft)
        let onto = MapDrawingSession.resume(draft, server: MapDrawing(revision: 3, strokes: saved.strokes + [stroke("ipad-001")]))
        XCTAssertEqual(onto.strokes.map(\.id), ["ipad-001"])
        XCTAssertTrue(onto.hasChanges)
        XCTAssertFalse(MapDrawingSession.resume(nil, server: saved).hasChanges)
    }

    func testTheKeptDayTakesTheConfirmedDrawingButNeverAnOlderOne() throws {
        let day = try JSONDecoder().decode(DayGeo.self, from: Data(#"""
        {"date":"2026-07-08","lines":[],"points":[],"stays":[],"pins":[],"drawing":{"revision":2,"strokes":[]}}
        """#.utf8))
        XCTAssertEqual(day.confirming(MapDrawing(revision: 3, strokes: [stroke("local-01")])).drawing.strokes.count, 1)
        XCTAssertEqual(day.confirming(MapDrawing(revision: 1, strokes: [stroke("local-01")])), day)
    }

    func testAnUnsavedEditSurvivesOnDisk() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let drafts = MapDrawingDrafts(root: root)
        var session = MapDrawingSession(base: MapDrawing(revision: 3))
        session.add(stroke("local-01"))
        try drafts.store(session, day: "2026-07-08")
        XCTAssertEqual(drafts.load("2026-07-08"), session)
        session.undo()
        try drafts.store(session, day: "2026-07-08")
        XCTAssertNil(drafts.load("2026-07-08"))
    }

    func testSimplifyKeepsTheShapeAndDropsTheNoise() {
        let line = (0...100).map { (x: Double($0), y: Double($0 % 2) * 0.2, p: 0.5) }
        let simple = MapStrokeGeometry.simplify(line, tolerance: 1)
        XCTAssertEqual(simple.count, 2)
        let corner = [(x: 0.0, y: 0.0, p: 1.0), (x: 5, y: 0.1, p: 1), (x: 10, y: 0, p: 1), (x: 10, y: 10, p: 1)]
        XCTAssertEqual(MapStrokeGeometry.simplify(corner, tolerance: 1).map(\.x), [0, 10, 10])
    }

    func testTheEraserHitsALineNearItsPath() {
        let line = [(x: 0.0, y: 0.0), (x: 100, y: 0)]
        XCTAssertTrue(MapStrokeGeometry.hits((50, 8), line: line, radius: 10))
        XCTAssertFalse(MapStrokeGeometry.hits((50, 12), line: line, radius: 10))
        XCTAssertFalse(MapStrokeGeometry.hits((115, 0), line: line, radius: 10))
        XCTAssertTrue(MapStrokeGeometry.hits((3, 4), line: [(x: 0, y: 0)], radius: 5))
    }
}

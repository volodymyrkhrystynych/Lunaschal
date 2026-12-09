import MapKit
import SwiftUI
import XCTest
import LunaschalCore
@testable import Lunaschal

final class DayMapViewTests: XCTestCase {
    private func geo(lines: [GeoLine] = [], pins: [GeoPin] = [], strokes: [MapStroke] = []) -> DayGeo {
        try! JSONDecoder().decode(DayGeo.self, from: JSONEncoder().encode(Fixture(
            date: "2026-07-08", lines: lines, points: [], stays: [], pins: pins,
            drawing: MapDrawing(revision: 1, strokes: strokes))))
    }

    private struct Fixture: Encodable {
        let date: String; let lines: [GeoLine]; let points: [[Double]]; let stays: [GeoStay]
        let pins: [GeoPin]; let drawing: MapDrawing
    }

    /// The map opens on the whole day: trail, pins and drawing together.
    func testTheMapIsFramedAroundEverythingOnIt() throws {
        let line = try JSONDecoder().decode(GeoLine.self, from: Data(
            #"{"style":"track","mode":"fine","coords":[[43.65,-79.38,0],[43.66,-79.38,60]]}"#.utf8))
        let day = geo(lines: [line],
                      pins: [GeoPin(kind: "food", id: "M1", ts: 0, lat: 43.70, lon: -79.40, label: "")],
                      strokes: [MapStroke(id: "stroke-0001", tool: .pen, color: "#000000", width: 4,
                                          points: [[43.64, -79.30]])])
        let region = try XCTUnwrap(DayMapView.frame(day).region)
        XCTAssertEqual(region.center.latitude, 43.67, accuracy: 1e-9)
        XCTAssertEqual(region.center.longitude, -79.35, accuracy: 1e-9)
        XCTAssertEqual(region.span.latitudeDelta, 0.06 * 1.4, accuracy: 1e-9)
        XCTAssertEqual(region.span.longitudeDelta, 0.10 * 1.4, accuracy: 1e-9)
    }

    /// A day of one stay still opens at street level, not the whole planet.
    func testASinglePointIsNotZoomedToNothing() throws {
        let day = geo(pins: [GeoPin(kind: "journal", id: "E1", ts: 0, lat: 43.65, lon: -79.38, label: "")])
        let region = try XCTUnwrap(DayMapView.frame(day).region)
        XCTAssertEqual(region.span.latitudeDelta, 0.004, accuracy: 1e-12)
    }

    func testColoursAndNames() {
        XCTAssertEqual(DayMapView.hex("#dc2626"), 0xDC2626)
        XCTAssertEqual(DayMapView.hex("nonsense"), 0)
        XCTAssertEqual(DayMapView.kindName("spending"), "Purchase")
        XCTAssertEqual(DayMapView.symbol("calendar"), "calendar")
    }
}

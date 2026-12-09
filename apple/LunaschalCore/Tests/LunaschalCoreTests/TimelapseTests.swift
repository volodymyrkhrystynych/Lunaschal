import Foundation
import XCTest
@testable import LunaschalCore

final class TimelapseTests: XCTestCase {
    private let sample = MonthTimelapse(month: "2026-06", archivedAt: "2026-07-01T07:59:59+00:00",
                                        videoUrl: "/api/location/timelapses/2026-06.mp4?v=abc123",
                                        posterUrl: "/api/location/timelapses/2026-06.jpg?v=abc123")

    func testTheListDecodes() throws {
        let list = try JSONDecoder().decode([MonthTimelapse].self, from: Data("""
        [{"month":"2026-06","archivedAt":"2026-07-01T07:59:59+00:00",
          "videoUrl":"/api/location/timelapses/2026-06.mp4?v=abc123",
          "posterUrl":"/api/location/timelapses/2026-06.jpg?v=abc123"}]
        """.utf8))
        XCTAssertEqual(list, [sample])
    }

    func testTitleAndCacheName() {
        XCTAssertEqual(sample.title(locale: Locale(identifier: "en_US")), "June 2026")
        XCTAssertEqual(MonthTimelapse(month: "nope", archivedAt: "", videoUrl: "", posterUrl: "").title(), "nope")
        XCTAssertEqual(sample.posterCacheName, "2026-06-abc123.jpg")
    }

    func testTheVideoStreamsFromTheServerWithItsVersion() throws {
        let api = try JournalAPI(server: XCTUnwrap(URL(string: "https://home.example:5000")), token: nil, allowCellular: true)
        XCTAssertEqual(try api.timelapseVideoURL(sample).absoluteString,
                       "https://home.example:5000/api/location/timelapses/2026-06.mp4?v=abc123")
        let foreign = MonthTimelapse(month: "2026-06", archivedAt: "", videoUrl: "https://evil.example/x.mp4",
                                     posterUrl: "")
        XCTAssertThrowsError(try api.timelapseVideoURL(foreign))
    }
}

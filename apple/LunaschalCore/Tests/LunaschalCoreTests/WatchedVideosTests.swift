import XCTest
@testable import LunaschalCore

final class WatchedVideosTests: XCTestCase {
    private var calendar: Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        return calendar
    }
    private var now: Date { calendar.date(from: DateComponents(year: 2026, month: 12, day: 17, hour: 15))! }

    private func video(_ id: String, day: String) -> WatchedVideo {
        let json = """
        {"id":"\(id)","videoId":"aircAruvnKk","url":"https://www.youtube.com/watch?v=aircAruvnKk",
         "thumbnailUrl":"https://i.ytimg.com/vi/aircAruvnKk/mqdefault.jpg","title":"T","channel":null,
         "durationSeconds":null,"progress":null,"watchedDay":"\(day)","journaled":false,"journalEntryId":null}
        """
        return try! JSONDecoder().decode(WatchedVideo.self, from: Data(json.utf8))
    }

    func testDecodesTheServersList() throws {
        let json = """
        {"items":[{"id":"01HZ","videoId":"aircAruvnKk","url":"https://www.youtube.com/watch?v=aircAruvnKk",
         "thumbnailUrl":"https://i.ytimg.com/vi/aircAruvnKk/mqdefault.jpg","title":"Neural nets",
         "channel":"3Blue1Brown","durationSeconds":1100,"progress":40,"watchedDay":"2026-12-10",
         "journaled":true,"journalEntryId":"01HY"}],"hasMore":false,"total":3,"lastSyncAt":1700000000}
        """
        let history = try JSONDecoder().decode(WatchedHistory.self, from: Data(json.utf8))
        XCTAssertEqual(history.total, 3)
        XCTAssertEqual(history.lastSyncAt, 1_700_000_000)
        XCTAssertEqual(history.items.first?.durationSeconds, 1100)
        XCTAssertEqual(history.items.first?.journaled, true)
    }

    func testGroupsConsecutiveDays() {
        let groups = WatchedVideos.groups([
            video("a", day: "2026-12-17"), video("b", day: "2026-12-17"), video("c", day: "2026-12-16"),
        ])
        XCTAssertEqual(groups.map(\.day), ["2026-12-17", "2026-12-16"])
        XCTAssertEqual(groups.map { $0.items.count }, [2, 1])
    }

    func testDurations() {
        XCTAssertEqual(WatchedVideos.duration(19), "0:19")
        XCTAssertEqual(WatchedVideos.duration(754), "12:34")
        XCTAssertEqual(WatchedVideos.duration(3723), "1:02:03")
        XCTAssertEqual(WatchedVideos.duration(nil), "")
    }

    func testDayLabels() {
        XCTAssertEqual(WatchedVideos.dayLabel("2026-12-17", now: now, calendar: calendar), "Today")
        XCTAssertEqual(WatchedVideos.dayLabel("2026-12-16", now: now, calendar: calendar), "Yesterday")
        XCTAssertEqual(WatchedVideos.dayLabel("2026-12-10", now: now, calendar: calendar), "Thu, Dec 10")
        XCTAssertEqual(WatchedVideos.dayLabel("2025-12-10", now: now, calendar: calendar), "Wed, Dec 10, 2025")
        XCTAssertEqual(WatchedVideos.dayLabel("garbage", now: now, calendar: calendar), "garbage")
    }

    func testSyncLine() {
        let t = Int(now.timeIntervalSince1970)
        XCTAssertEqual(WatchedVideos.syncLine(nil, now: now), "Not synced yet")
        XCTAssertEqual(WatchedVideos.syncLine(t - 10, now: now), "Synced just now")
        XCTAssertEqual(WatchedVideos.syncLine(t - 600, now: now), "Synced 10 min ago")
        XCTAssertEqual(WatchedVideos.syncLine(t - 3 * 3600, now: now), "Synced 3 h ago")
        XCTAssertEqual(WatchedVideos.syncLine(t - 5 * 86400, now: now), "Synced 5 days ago")
    }
}

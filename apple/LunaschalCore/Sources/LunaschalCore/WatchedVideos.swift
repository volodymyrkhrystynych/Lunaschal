import Foundation

/// One line of the YouTube watch history, as `GET /api/youtube-history` lists
/// it. The server reads the history off youtube.com/feed/history through the
/// browser extension; the phone only lists it and turns a video into a journal
/// entry (saving the entry is what downloads the video).
public struct WatchedVideo: Decodable, Equatable, Identifiable {
    public let id: String
    public let videoId: String
    public let url: String
    public let thumbnailUrl: String
    public let title: String
    public let channel: String?
    public let durationSeconds: Int?
    /// How far through the video, 0–100, when the history page showed a bar.
    public let progress: Int?
    /// The calendar day YouTube filed it under (YYYY-MM-DD). It publishes no
    /// clock times.
    public let watchedDay: String
    public let journaled: Bool
    public let journalEntryId: String?
}

public struct WatchedHistory: Decodable, Equatable {
    public let items: [WatchedVideo]
    public let hasMore: Bool
    /// Every row the server holds, whatever the filter — what tells "nothing
    /// synced yet" apart from "everything here is written about".
    public let total: Int
    /// Unix seconds of the extension's last sync, nil if it never ran.
    public let lastSyncAt: Int?
}

public enum WatchedVideos {
    public struct Group: Equatable, Identifiable {
        public let day: String
        public let items: [WatchedVideo]
        public var id: String { day }
    }

    /// Consecutive items sharing a day, in the order given (newest first).
    public static func groups(_ items: [WatchedVideo]) -> [Group] {
        var result: [Group] = []
        for item in items {
            if let last = result.last, last.day == item.watchedDay {
                result[result.count - 1] = Group(day: last.day, items: last.items + [item])
            } else {
                result.append(Group(day: item.watchedDay, items: [item]))
            }
        }
        return result
    }

    /// "12:34" or "1:02:03"; empty when the length is unknown.
    public static func duration(_ seconds: Int?) -> String {
        guard let seconds, seconds >= 0 else { return "" }
        let h = seconds / 3600, m = (seconds % 3600) / 60, s = seconds % 60
        return h > 0 ? String(format: "%ld:%02ld:%02ld", h, m, s) : String(format: "%ld:%02ld", m, s)
    }

    /// "Today", "Yesterday", else "Thu, Dec 10" (with the year when it isn't
    /// this one). `day` is a calendar date, so it is read in `calendar`.
    public static func dayLabel(_ day: String, now: Date = Date(), calendar: Calendar = .current) -> String {
        let parts = day.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 3,
              let date = calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: parts[2]))
        else { return day }
        if calendar.isDate(date, inSameDayAs: now) { return "Today" }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now),
           calendar.isDate(date, inSameDayAs: yesterday) { return "Yesterday" }
        let formatter = DateFormatter()
        formatter.calendar = calendar
        formatter.timeZone = calendar.timeZone
        formatter.locale = Locale(identifier: "en_US")
        let sameYear = calendar.component(.year, from: date) == calendar.component(.year, from: now)
        formatter.dateFormat = sameYear ? "EEE, MMM d" : "EEE, MMM d, yyyy"
        return formatter.string(from: date)
    }

    /// "Synced 3 min ago" — how fresh the extension's last read is.
    public static func syncLine(_ lastSyncAt: Int?, now: Date = Date()) -> String {
        guard let lastSyncAt else { return "Not synced yet" }
        let minutes = max(0, Int((now.timeIntervalSince1970 - Double(lastSyncAt)) / 60.0 + 0.5))
        if minutes < 1 { return "Synced just now" }
        if minutes < 60 { return "Synced \(minutes) min ago" }
        let hours = Int((Double(minutes) / 60.0).rounded())
        if hours < 48 { return "Synced \(hours) h ago" }
        return "Synced \(Int((Double(hours) / 24.0).rounded())) days ago"
    }
}

extension JournalAPI {
    /// The watch history, newest day first. `hideJournaled` leaves out videos
    /// already attached to an entry.
    public func watchedHistory(hideJournaled: Bool, limit: Int = 200) async throws -> WatchedHistory {
        var query = ["limit": String(limit)]
        if hideJournaled { query["journaled"] = "0" }
        return try JSONDecoder().decode(WatchedHistory.self, from: await get("api/youtube-history", query))
    }

    /// Remove a line from the list. It stays in YouTube's own history.
    public func dismissWatched(_ id: String) async throws {
        guard ULID.isValid(id) else { throw CaptureError.invalidID }
        let (data, response) = try await session.data(for: request("api/youtube-history/\(id)/dismiss", method: "POST"))
        try check(data, response)
    }
}

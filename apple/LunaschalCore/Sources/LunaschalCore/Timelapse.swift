import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// `/api/location/timelapses`: a finished month of movement as a video
/// (backend/location/timelapse.py), filed at the last second of the month's
/// last day. Both URLs carry the video's version, so a cached poster named
/// by it is never stale.
public struct MonthTimelapse: Codable, Equatable, Identifiable, Sendable {
    public let month: String  // YYYY-MM
    public let archivedAt: String
    public let videoUrl: String
    public let posterUrl: String
    public var id: String { month }

    public init(month: String, archivedAt: String, videoUrl: String, posterUrl: String) {
        self.month = month; self.archivedAt = archivedAt; self.videoUrl = videoUrl; self.posterUrl = posterUrl
    }

    /// "June 2026".
    public func title(locale: Locale = .current) -> String {
        let parts = month.split(separator: "-").compactMap { Int($0) }
        guard parts.count == 2, (1...12).contains(parts[1]) else { return month }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        guard let date = calendar.date(from: DateComponents(year: parts[0], month: parts[1], day: 15)) else {
            return month
        }
        let format = DateFormatter()
        format.locale = locale
        format.timeZone = calendar.timeZone
        format.setLocalizedDateFormatFromTemplate("MMMMyyyy")
        return format.string(from: date)
    }

    /// The poster's file name in a cache: month and version.
    public var posterCacheName: String {
        let version = URLComponents(string: posterUrl)?.queryItems?.first { $0.name == "v" }?.value ?? "current"
        return "\(month)-\(version).jpg"
    }
}

extension JournalAPI {
    public func timelapses() async throws -> [MonthTimelapse] {
        try JSONDecoder().decode([MonthTimelapse].self, from: await get("api/location/timelapses", [:]))
    }

    /// A timelapse's poster. The path is the server's own `posterUrl`.
    public func timelapsePoster(_ timelapse: MonthTimelapse) async throws -> Data {
        guard timelapse.posterUrl.hasPrefix("/api/location/timelapses/") else { throw CaptureError.invalidResponse }
        var parts = URLComponents(string: timelapse.posterUrl)
        let query = Dictionary(uniqueKeysWithValues: (parts?.queryItems ?? []).map { ($0.name, $0.value ?? "") })
        parts?.queryItems = nil
        return try await get(String((parts?.path ?? timelapse.posterUrl).dropFirst()), query)
    }

    /// Where the video streams from: AVPlayer reads it by Range, with the
    /// session cookie the caller attaches.
    public func timelapseVideoURL(_ timelapse: MonthTimelapse) throws -> URL {
        guard timelapse.videoUrl.hasPrefix("/api/location/timelapses/"),
              let parts = URLComponents(string: timelapse.videoUrl) else { throw CaptureError.invalidResponse }
        var url = URLComponents(url: server.appendingPathComponent(String(parts.path.dropFirst())),
                                resolvingAgainstBaseURL: false)
        url?.queryItems = parts.queryItems
        guard let built = url?.url else { throw CaptureError.invalidResponse }
        return built
    }
}

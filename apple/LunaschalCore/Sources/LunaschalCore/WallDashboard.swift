import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// What the Surface's wall dashboard shows. `standard` is the whole day;
/// `display` is weather only, for when company is over. The server leaves
/// everything private out of the wall's data in display mode, so this is a
/// privacy switch, not a layout preference.
public enum WallMode: String, Codable, Sendable, CaseIterable {
    case standard
    case display
}

public struct WallSettings: Codable, Equatable, Sendable {
    public var mode: WallMode

    public init(mode: WallMode) { self.mode = mode }
}

extension JournalAPI {
    public func wallSettings() async throws -> WallSettings {
        try JSONDecoder().decode(WallSettings.self, from: await get("api/wall/settings", [:]))
    }

    public func updateWallSettings(_ mode: WallMode) async throws -> WallSettings {
        let req = try wallSettingsRequest(mode)
        let (data, response) = try await session.data(for: req)
        try check(data, response)
        return try JSONDecoder().decode(WallSettings.self, from: data)
    }

    func wallSettingsRequest(_ mode: WallMode) throws -> URLRequest {
        var req = request("api/wall/settings", method: "PATCH")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(WallSettings(mode: mode))
        return req
    }
}

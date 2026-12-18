import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// The away profile (`/api/away`, backend/away/): while the phone is away from
// Home the desktop closes the apps holding its graphics card and loads a
// roomier chat model. It all happens on the desktop, but away is when only the
// phone can see that it went wrong, so the phone shows it and can hold it home.

public struct AwayStatus: Codable, Equatable, Sendable {
    public enum Mode: String, Codable, CaseIterable, Sendable {
        case auto, home, away

        public var label: String {
            switch self {
            case .auto: return "Follow my phone"
            case .home: return "Hold home"
            case .away: return "Hold away"
            }
        }
    }

    public struct Settings: Codable, Equatable, Sendable {
        public let enabled: Bool
        public let mode: Mode
        public let afterMinutes: Int
        public let awayModel: String
        public let closeApps: Bool
    }

    public struct State: Codable, Equatable, Sendable {
        public let applied: String  // home | away
        public let appliedAt: Double?
        public let pendingSince: Double?
        public let homeModel: String?
        public let closedApps: [String]
        public let lastError: String?
    }

    public struct Presence: Codable, Equatable, Sendable {
        public let state: String  // home | away | unknown
        public let reason: String
    }

    public let settings: Settings
    public let state: State
    public let presence: Presence
    /// False when the server is not the desktop, so there is nothing to switch.
    public let desktopFeatures: Bool

    /// What the desktop is doing now, in a sentence.
    public func summary(now: Date = Date()) -> String {
        guard desktopFeatures else { return "This server isn't the desktop, so there is nothing to switch." }
        if state.applied == "away" {
            let apps = state.closedApps.isEmpty ? "" : " Closed: \(state.closedApps.joined(separator: ", "))."
            let model = state.homeModel == nil ? "" : " Running the away model."
            return "The desktop is on the away profile." + apps + model
        }
        guard settings.enabled, settings.mode == .auto, let since = state.pendingSince else {
            return "The desktop is as you left it."
        }
        let left = max(0, settings.afterMinutes - Int(now.timeIntervalSince1970 - since) / 60)
        return left == 0 ? "Switching to the away profile once the model is idle."
            : "Switching to the away profile in \(left) min."
    }

    /// Where the server thinks the phone is, and why.
    public var presenceSummary: String {
        let place = presence.state == "home" ? "At home" : presence.state == "away" ? "Away from home" : "Can't tell"
        return presence.reason.isEmpty ? place : "\(place): \(presence.reason)"
    }
}

/// The settings the phone changes; only what is set is sent.
public struct AwayChange: Encodable, Equatable, Sendable {
    public var enabled: Bool?
    public var mode: AwayStatus.Mode?
    public init(enabled: Bool? = nil, mode: AwayStatus.Mode? = nil) { self.enabled = enabled; self.mode = mode }
}

public struct AwayRefusal: LocalizedError, Equatable {
    public let message: String
    public var errorDescription: String? { message }
}

extension JournalAPI {
    public func awayStatus() async throws -> AwayStatus {
        try JSONDecoder().decode(AwayStatus.self, from: await get("api/away", [:]))
    }

    public func updateAway(_ change: AwayChange) async throws -> AwayStatus {
        var req = request("api/away/settings", method: "PATCH")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(change)
        let (data, response) = try await session.data(for: req)
        struct Refused: Decodable { let error: String }
        if (response as? HTTPURLResponse)?.statusCode == 400,
           let refused = try? JSONDecoder().decode(Refused.self, from: data) {
            throw AwayRefusal(message: refused.error)
        }
        try check(data, response)
        return try JSONDecoder().decode(AwayStatus.self, from: data)
    }
}

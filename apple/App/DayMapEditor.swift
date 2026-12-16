import Foundation
import LunaschalCore

/// One day's drawing while its map is open, and until its last save finishes.
///
/// A class rather than view state because a save outlives the view: Done
/// closes the map at once, and what comes back from the server still has to be
/// reconciled with whatever was drawn while it was being sent.
@MainActor
final class DayMapEditor: ObservableObject {
    @Published private(set) var session: MapDrawingSession?
    @Published private(set) var status: String?
    private(set) var saving = false
    let day: String
    private let drafts: MapDrawingDrafts

    init(day: String, drafts: MapDrawingDrafts) {
        self.day = day; self.drafts = drafts
    }

    /// A map reopened while its last save is still going keeps the session it has.
    func open(_ drawing: MapDrawing) {
        guard session == nil else { return }
        session = MapDrawingSession.resume(drafts.load(day), server: drawing)
        keep()
    }

    func edit(_ change: (inout MapDrawingSession) -> Void) {
        guard var changed = session else { return }
        change(&changed)
        session = changed
        status = nil
        keep()
    }

    /// Send what is unsent, including anything drawn while sending. The edit
    /// is already on disk, so a failure keeps it for the next time the map is
    /// opened. Returns the last drawing the server confirmed.
    func save(api: MapDrawingAPI?) async -> MapDrawing? {
        guard !saving, session?.hasChanges == true else { return nil }
        guard let api else { status = Self.offline; return nil }
        saving = true
        defer { saving = false }
        var confirmed: MapDrawing?
        while let sent = session, sent.hasChanges {
            var working = sent
            do {
                try await MapDrawingSync.save(&working, day: day, api: api)
                session?.settle(sent: sent, saved: working.base)
                confirmed = working.base
                keep()
            } catch {
                // Another device's drawing may have arrived before the failure.
                if working.base.revision > sent.base.revision { session?.rebase(onto: working.base) }
                keep()
                if let refused = error as? HTTPFailure, !refused.retryAutomatically {
                    status = [401, 403].contains(refused.status)
                        ? "Saved on this phone. Sign in again to send it."
                        : "Saved on this phone, but the server refused it (HTTP \(refused.status))."
                } else {
                    status = Self.offline
                }
                return confirmed
            }
        }
        status = nil
        return confirmed
    }

    private func keep() {
        if let session { try? drafts.store(session, day: day) }
    }

    private static let offline = "Saved on this phone. It will be sent when this map is next opened with the server in reach."
}

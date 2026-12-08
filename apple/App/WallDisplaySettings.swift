import SwiftUI
import LunaschalCore

/// Settings → Wall dashboard: one switch that turns the Surface on the wall
/// into a weather display when company is over. The server stops sending the
/// wall anything private the moment it is on, and the wall picks the change
/// up on its next poll, within about 30 seconds. It stays on until it is
/// switched off here.
struct WallDisplaySettings: View {
    @ObservedObject var model: CaptureModel
    @State private var mode: WallMode?
    @State private var saving = false
    @State private var failure: String?

    var body: some View {
        Section {
            if let mode {
                Toggle("Company over: weather only", isOn: Binding(
                    get: { mode == .display },
                    set: { on in save(on ? .display : .standard) }))
                    .disabled(saving)
                    .accessibilityIdentifier("settings-wall-display")
            } else if failure == nil {
                HStack { Text("Wall dashboard"); Spacer(); ProgressView() }
            }
            if let failure {
                Text(failure).font(.footnote).foregroundStyle(.red)
                Button("Try again") { Task { await load() } }
            }
        } header: {
            Text("Wall dashboard")
        } footer: {
            Text("Shows only the clock and the weather on the wall: no journal, to-dos, habits, calendar, trends or briefing. Stays on until you switch it off.")
        }
        .task { await load() }
    }

    private func load() async {
        failure = nil
        guard let api = model.chatAPI() else { failure = "Sign in to switch the wall dashboard."; return }
        do {
            mode = try await api.wallSettings().mode
        } catch {
            failure = "Couldn't reach your server."
        }
    }

    /// Shown switched at once; put back if the server didn't take it, so the
    /// switch never claims the wall is hiding things when it isn't.
    private func save(_ next: WallMode) {
        let previous = mode
        mode = next
        failure = nil
        saving = true
        Task {
            defer { saving = false }
            guard let api = model.chatAPI() else {
                mode = previous
                failure = "Sign in to switch the wall dashboard."
                return
            }
            do {
                mode = try await api.updateWallSettings(next).mode
            } catch {
                mode = previous
                failure = "Couldn't reach your server. The wall is unchanged."
            }
        }
    }
}

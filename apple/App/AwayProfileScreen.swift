import LunaschalCore
import SwiftUI

/// Settings → Away profile: what the desktop is doing while you're out, and
/// the switch to hold it home. The rest of its settings are on the web.
struct AwayProfileScreen: View {
    @ObservedObject var model: CaptureModel
    @State private var status: AwayStatus?
    /// Why the status couldn't be read, or the last change didn't go through.
    @State private var problem: String?
    @State private var busy = false

    var body: some View {
        Form {
            if let status {
                Section {
                    Toggle("Away profile", isOn: Binding(
                        get: { status.settings.enabled },
                        set: { on in change(AwayChange(enabled: on)) }))
                        .accessibilityIdentifier("away-enabled")
                    if status.settings.enabled {
                        Picker("Mode", selection: Binding(
                            get: { status.settings.mode },
                            set: { mode in change(AwayChange(mode: mode)) })) {
                            ForEach(AwayStatus.Mode.allCases, id: \.self) { Text($0.label).tag($0) }
                        }
                        .accessibilityIdentifier("away-mode")
                    }
                } footer: {
                    Text("When this phone has been away from Home for \(status.settings.afterMinutes) minutes, the desktop closes Discord, Steam and its Lunaschal window, and switches chat to a model that reads long prompts faster. Coming home puts everything back.")
                }
                .disabled(busy || !status.desktopFeatures)
                Section("Now") {
                    Text(status.summary()).accessibilityIdentifier("away-status")
                    Text(status.presenceSummary).font(.footnote).foregroundStyle(.secondary)
                    if let error = status.state.lastError {
                        Text(error).font(.footnote).foregroundStyle(.red)
                    }
                }
            } else if problem == nil {
                ProgressView()
            }
            if let problem {
                Text(problem).foregroundStyle(.secondary).accessibilityIdentifier("away-problem")
            }
        }
        .navigationTitle("Away profile")
        .task { await load() }
        .refreshable { await load() }
    }

    private func load() async {
        guard let api = model.chatAPI() else { problem = "Connect to your server to see the away profile."; return }
        do {
            status = try await api.awayStatus()
            problem = nil
        } catch {
            if Task.isCancelled { return }
            problem = (error as? HTTPFailure)?.status == 404
                ? "Your server doesn't have the away profile yet." : "Couldn't reach your server."
        }
    }

    private func change(_ change: AwayChange) {
        guard let api = model.chatAPI(), !busy else { return }
        busy = true
        Task {
            defer { busy = false }
            do {
                status = try await api.updateAway(change)
                problem = nil
            } catch let refused as AwayRefusal {
                problem = refused.message
            } catch {
                // It may have been applied with only the reply lost: ask, and
                // if that fails too, show nothing rather than a stale switch.
                status = try? await api.awayStatus()
                problem = status == nil ? "Couldn't reach your server, so this may or may not have changed."
                    : "The connection dropped. This is how it stands now."
            }
        }
    }
}

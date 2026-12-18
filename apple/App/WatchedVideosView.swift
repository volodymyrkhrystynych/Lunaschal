import SwiftUI
import LunaschalCore

/// The YouTube watch history, read off youtube.com/feed/history by the browser
/// extension on the server's side. Choosing a video hands its link to the
/// composer; saving the entry is what downloads it, and what marks it here as
/// written about. Asked fresh from the server each time: unlike the journal it
/// is not part of the offline replica, so offline there is only a message.
struct WatchedVideosView: View {
    @ObservedObject var model: CaptureModel
    var onJournal: (WatchedVideo) -> Void
    @Environment(\.dismiss) private var dismiss

    @State private var history: WatchedHistory?
    @State private var hideJournaled = true
    @State private var message: String?

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Toggle("Hide ones I've written about", isOn: $hideJournaled)
                    if let history {
                        Text(WatchedVideos.syncLine(history.lastSyncAt)).font(.footnote).foregroundStyle(.secondary)
                    }
                    if let message { Text(message).foregroundStyle(.red) }
                    if let history, history.total == 0 {
                        Text("Nothing yet. Open the browser extension's \"YouTube watch history\" tab in the browser you watch in and leave it running.")
                            .foregroundStyle(.secondary)
                    } else if let history, history.items.isEmpty {
                        Text("Everything here has been written about.").foregroundStyle(.secondary)
                    }
                }
                ForEach(WatchedVideos.groups(history?.items ?? [])) { group in
                    Section(WatchedVideos.dayLabel(group.day)) {
                        ForEach(group.items) { video in
                            row(video)
                                .swipeActions {
                                    Button("Hide", role: .destructive) { Task { await hide(video) } }
                                }
                        }
                    }
                }
            }
            .navigationTitle("Watched")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } } }
            .task(id: hideJournaled) { await load() }
            .refreshable { await load() }
        }
        .accessibilityIdentifier("watched-videos")
    }

    private func row(_ video: WatchedVideo) -> some View {
        HStack(alignment: .top, spacing: 12) {
            AsyncImage(url: URL(string: video.thumbnailUrl)) { image in
                image.resizable().aspectRatio(16 / 9, contentMode: .fill)
            } placeholder: {
                Rectangle().fill(.quaternary)
            }
            .frame(width: 112, height: 63)
            .clipShape(RoundedRectangle(cornerRadius: 6))
            .overlay(alignment: .bottomLeading) {
                if let progress = video.progress, progress > 0 {
                    GeometryReader { box in
                        Rectangle().fill(.red).frame(width: box.size.width * CGFloat(min(progress, 100)) / 100, height: 3)
                            .frame(maxHeight: .infinity, alignment: .bottom)
                    }
                }
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(video.title).font(.subheadline.weight(.medium)).lineLimit(2)
                Text([video.channel, WatchedVideos.duration(video.durationSeconds)]
                        .compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                if video.journaled {
                    Label("In your journal", systemImage: "checkmark.circle.fill").font(.caption).foregroundStyle(.tint)
                }
                Button("Journal about this") { onJournal(video) }
                    .buttonStyle(.borderedProminent).controlSize(.small)
                    .accessibilityIdentifier("watched-journal-\(video.videoId)")
            }
        }
        .padding(.vertical, 2)
    }

    @MainActor
    private func load() async {
        guard let api = model.chatAPI() else {
            message = "Connect to your server to see your watch history."
            return
        }
        do {
            history = try await api.watchedHistory(hideJournaled: hideJournaled)
            message = nil
        } catch {
            message = error.localizedDescription
        }
    }

    @MainActor
    private func hide(_ video: WatchedVideo) async {
        guard let api = model.chatAPI() else { return }
        do {
            try await api.dismissWatched(video.id)
            await load()
        } catch {
            message = error.localizedDescription
        }
    }
}

import SwiftUI
import LunaschalCore

/// Entries that are only photos and sounds, waiting for a word about what
/// was happening. The server picks the day's batch and remembers dismissals,
/// so every client shows the same few.
@MainActor
final class JournalContextModel: ObservableObject {
    @Published private(set) var prompts: [JournalContextPrompt] = []
    @Published private(set) var problem: String?
    @Published private(set) var loaded = false
    let capture: CaptureModel
    /// Bumped by every fetch and every local removal. A fetch applies its
    /// result only if nothing has happened since it started, so one that
    /// finishes late cannot resurrect a prompt just answered or dismissed.
    private var generation = 0
    /// For tests: answers in place of the server.
    private let injected: (any JournalContextTransport)?

    init(capture: CaptureModel, transport: (any JournalContextTransport)? = nil) {
        self.capture = capture
        injected = transport
    }

    private var transport: (any JournalContextTransport)? {
        if let injected { return injected }
        #if DEBUG
        if let fixture = JournalContextFixture.server { return fixture }
        #endif
        return capture.chatAPI()
    }

    func refresh() async {
        guard let transport else {
            problem = capture.server == nil ? "Connect to your server in Settings to see entries waiting for context."
                                            : "Sign in again in Settings to see entries waiting for context."
            loaded = true
            return
        }
        generation += 1
        let started = generation
        do {
            let fresh = try await transport.journalContextPrompts()
            guard started == generation else { return }
            // An entry with recordings already queued for it has its answer.
            prompts = fresh.filter { capture.pendingAdditions(to: $0.id).isEmpty }
            problem = nil
        } catch {
            if Task.isCancelled || started != generation { return }
            problem = "Couldn't refresh the entries waiting for context."
        }
        loaded = true
    }

    private func remove(_ prompt: JournalContextPrompt) {
        generation += 1
        prompts.removeAll { $0.id == prompt.id }
        feed.remove(prompt.id)
    }

    // MARK: The Context page's endless feed

    @Published private(set) var feed = JournalContextFeed()
    @Published private(set) var feedProblem: String?
    @Published private(set) var feedLoaded = false
    @Published private(set) var loadingMore = false
    /// Bumped by every reload: a page that started before one is thrown away,
    /// so pull-to-refresh cannot be followed by a stale page's cards.
    private var feedGeneration = 0

    /// An entry with recordings already queued for it has its answer.
    private func unanswered(_ page: JournalContextBacklogPage) -> JournalContextBacklogPage {
        JournalContextBacklogPage(items: page.items.filter { capture.pendingAdditions(to: $0.id).isEmpty }, next: page.next)
    }

    func reloadFeed() async {
        guard let transport else {
            feedProblem = capture.server == nil ? "Connect to your server in Settings to see entries waiting for context."
                                                : "Sign in again in Settings to see entries waiting for context."
            feedLoaded = true
            return
        }
        feedGeneration += 1
        let started = feedGeneration
        do {
            let page = try await transport.journalContextBacklog(before: nil)
            guard started == feedGeneration else { return }
            feed.reset(with: unanswered(page))
            feedProblem = nil
        } catch {
            if Task.isCancelled || started != feedGeneration { return }
            feedProblem = "Couldn't load the entries waiting for context."
        }
        feedLoaded = true
        // A first page that showed nothing has no card to scroll to, so
        // nothing would ever ask for the second.
        if feedProblem == nil, feed.isEmpty, feed.hasMore { await loadMore() }
    }

    /// The next page, once the last card has scrolled into view.
    func loadMore() async {
        guard let transport, feedLoaded, feed.hasMore, !loadingMore, let cursor = feed.cursor else { return }
        loadingMore = true
        defer { loadingMore = false }
        let started = feedGeneration
        var before: String? = cursor
        do {
            // A page that adds no card leaves the spinner on screen with its
            // onAppear already spent, so keep going until one does.
            while let next = before {
                let page = try await transport.journalContextBacklog(before: next)
                guard started == feedGeneration else { return }
                if feed.append(unanswered(page)) > 0 { break }
                before = feed.hasMore ? feed.cursor : nil
            }
        } catch {
            if !Task.isCancelled && started == feedGeneration { feedProblem = "Couldn't load more entries." }
        }
    }

    /// What the model would call this screenshot run, from words not saved
    /// yet. Nil when it couldn't say (no server, paused, down).
    func suggestCategories(_ prompt: JournalContextPrompt, text: String) async -> [String]? {
        guard let transport else { return nil }
        return try? await transport.suggestJournalContextCategories(
            prompt.id, content: text.trimmingCharacters(in: .whitespacesAndNewlines))
    }

    func dismiss(_ prompt: JournalContextPrompt) async -> String? {
        guard let transport else { return "Connect to your server to dismiss this prompt." }
        do {
            try await transport.resolveJournalContext(prompt.id, resolution: .init(action: .dismiss))
            remove(prompt)
            return nil
        } catch { return error.localizedDescription }
    }

    /// `categories` are the screenshot run's, as confirmed on the card; none
    /// leaves the run to the server's classifier, which reads the context.
    func save(_ prompt: JournalContextPrompt, text: String, categories: [String] = []) async -> String? {
        let content = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let confirmed = prompt.calendarEvent == nil ? [] : JournalContextCategories.confirmed(categories)
        // Text first: a fast transcript must not race the context write. The
        // clip stays in its durable draft if this request fails.
        if !content.isEmpty {
            guard let transport else { return "Connect to your server to save typed context. Your recordings remain on this device." }
            do {
                try await transport.resolveJournalContext(prompt.id, resolution: .init(
                    action: .save, content: content, categories: confirmed))
            } catch { return error.localizedDescription }
        } else if let event = prompt.calendarEvent, !confirmed.isEmpty {
            // Answered by recording alone: the ticks go the way an event's
            // detail page sends them, through the calendar's offline queue.
            guard capture.queueCalendar(.categories(id: event.id, tags: confirmed)) else {
                return capture.message ?? "Couldn't save the tags."
            }
        }
        guard capture.commitJournalContextClips(prompt.id) else { return capture.message ?? "Couldn't save the recording." }
        remove(prompt)
        return nil
    }
}

/// Journal → Context: the third page of the Journal tab, beside Calendar.
/// Every entry still waiting for words, answered in place one card after
/// another, with the next page fetched as the end scrolls into view — so the
/// whole backlog can be cleared in one sitting.
struct JournalContextPage: View {
    @ObservedObject var context: JournalContextModel
    @ObservedObject var capture: CaptureModel
    /// Chat's voice message holds the microphone too.
    @ObservedObject var chat: ChatModel

    var body: some View {
        List {
            if let error = context.feedProblem {
                Section {
                    Text(error).font(.footnote).foregroundStyle(.red)
                    Button("Retry") { Task { await context.reloadFeed() } }
                }
            }
            ForEach(context.feed.items) { prompt in
                JournalContextCard(context: context, capture: capture, recorder: capture.recorder,
                                   prompt: prompt, otherRecording: chat.isRecording, canDismiss: true)
                    .onAppear {
                        if prompt.id == context.feed.items.last?.id { Task { await context.loadMore() } }
                    }
            }
            if context.feedLoaded {
                if context.feed.isEmpty && context.feedProblem == nil {
                    ContentUnavailableView("Nothing waiting", systemImage: "checkmark.circle",
                        description: Text("Photos and recordings saved without any words show up here."))
                } else if !context.feed.isEmpty {
                    Section {
                        if context.feed.hasMore {
                            HStack { Spacer(); ProgressView(); Spacer() }
                                .onAppear { Task { await context.loadMore() } }
                                .accessibilityIdentifier("journal-context-loading")
                        } else {
                            Text("All caught up").font(.footnote).foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity)
                                .accessibilityIdentifier("journal-context-end")
                        }
                    } footer: {
                        Text("What you add goes into the original entry; its date stays the same.")
                    }
                }
            }
        }
        // Moving on to the next card puts the keyboard away.
        .scrollDismissesKeyboard(.immediately)
        .animation(.default, value: context.feed.items.map(\.id))
        .refreshable { await context.reloadFeed() }
        .task { await context.reloadFeed() }
    }
}

/// One entry waiting for words: its media, a box and a mic for what was
/// happening, and — for a screenshot run — the categories its calendar event
/// will be drawn in, suggested from those words for the person to confirm.
/// A Section, so the feed is a list of them and the sheet a Form of one.
struct JournalContextCard: View {
    @ObservedObject var context: JournalContextModel
    @ObservedObject var capture: CaptureModel
    @ObservedObject var recorder: Recorder
    let prompt: JournalContextPrompt
    var otherRecording = false
    /// The feed offers "Dismiss permanently"; Daily keeps it in its row menu.
    var canDismiss = false
    var onSaved: () -> Void = {}
    @State private var text = ""
    @State private var chips: JournalContextCategories
    @State private var suggesting = false
    @State private var suggestFailed = false
    @State private var saving = false
    @State private var problem: String?
    @FocusState private var typing: Bool

    init(context: JournalContextModel, capture: CaptureModel, recorder: Recorder, prompt: JournalContextPrompt,
         otherRecording: Bool = false, canDismiss: Bool = false, onSaved: @escaping () -> Void = {}) {
        self.context = context
        self.capture = capture
        self.recorder = recorder
        self.prompt = prompt
        self.otherRecording = otherRecording
        self.canDismiss = canDismiss
        self.onSaved = onSaved
        _chips = State(initialValue: JournalContextCategories(existing: prompt.calendarEvent?.categoryTags ?? []))
    }

    private var draft: CaptureDraft { capture.entryDrafts[prompt.id] ?? CaptureDraft() }
    private var recordingHere: Bool {
        guard let id = recorder.activeID else { return false }
        return draft.clips.contains { $0.attachmentID == id }
    }
    private var blank: Bool { text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && draft.isEmpty }

    var body: some View {
        Section {
            VStack(alignment: .leading, spacing: 2) {
                Text(prompt.displayTitle).font(.headline)
                if let date = JournalTimestamp.parse(prompt.createdAt) {
                    Text(date.formatted(date: .abbreviated, time: .shortened))
                        .font(.subheadline).foregroundStyle(.secondary)
                }
            }
            let photos = prompt.media.filter { $0.media == .image }
            if !photos.isEmpty { PhotoStrip(model: capture, photos: photos) }
            ForEach(prompt.media.filter { $0.media == .audio }) { item in
                AudioRow(model: capture, item: item)
            }
            ZStack(alignment: .topLeading) {
                if text.isEmpty {
                    Text("What was happening?").foregroundStyle(.tertiary)
                        .padding(.top, 8).padding(.leading, 5).allowsHitTesting(false)
                }
                TextEditor(text: $text).frame(minHeight: 88)
                    .focused($typing)
                    .accessibilityIdentifier("journal-context-text-\(prompt.id)")
            }
            Button {
                if recordingHere { recorder.stop() }
                else { Task { await recorder.startClip(transcribe: true, into: prompt.id) } }
            } label: {
                Label(recordingHere ? "Stop" : recorder.isStarting ? "Starting…" : "Transcribe",
                      systemImage: recordingHere ? "stop.fill" : "mic")
            }
            .buttonStyle(.borderless)
            .tint(recordingHere ? .red : .accentColor)
            .disabled(saving || recorder.isStarting || otherRecording || (recorder.activeID != nil && !recordingHere))
            .accessibilityIdentifier("journal-context-record-\(prompt.id)")
            if !draft.isEmpty {
                StagedAttachmentRows(model: capture, recorder: recorder, draft: draft)
            }
            if prompt.calendarEvent != nil { categories }
            if let error = problem ?? capture.message {
                Text(error).foregroundStyle(.red).font(.footnote)
                    .accessibilityIdentifier("journal-context-error-\(prompt.id)")
            }
            HStack {
                if canDismiss {
                    Button("Dismiss permanently") {
                        saving = true
                        Task {
                            problem = await context.dismiss(prompt)
                            saving = false
                        }
                    }
                    .buttonStyle(.borderless)
                    .disabled(saving)
                    .accessibilityIdentifier("journal-context-dismiss-\(prompt.id)")
                }
                Spacer()
                Button(saving ? "Saving…" : "Save context") { save() }
                    .buttonStyle(.borderedProminent)
                    .disabled(saving || recorder.isStarting || blank)
                    .accessibilityIdentifier("journal-context-save-\(prompt.id)")
            }
        }
        .onChange(of: typing) { _, now in if !now { suggest() } }
    }

    @ViewBuilder private var categories: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Text("Tags").font(.subheadline.bold())
                if chips.isSuggested {
                    Text("Suggested").font(.caption).foregroundStyle(.secondary)
                        .accessibilityIdentifier("journal-context-suggested-\(prompt.id)")
                }
                Spacer()
                if suggesting { ProgressView().controlSize(.small) }
                Button { typing = false; suggest(force: true) } label: { Label("Suggest", systemImage: "sparkles") }
                    .buttonStyle(.borderless)
                    .disabled(suggesting || text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    .accessibilityIdentifier("journal-context-suggest-\(prompt.id)")
            }
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 96), spacing: 8)], alignment: .leading, spacing: 8) {
                ForEach(CalendarCategory.all, id: \.self) { category in
                    let on = chips.contains(category)
                    let color = Color(hex: CalendarCategory.colors[category]!)
                    Button { chips.toggle(category) } label: {
                        Text(category.capitalized).font(.subheadline)
                            .frame(maxWidth: .infinity).padding(.vertical, 6)
                            .foregroundStyle(on ? Color.white : Color.primary)
                            .background(Capsule().fill(on ? color : Color.clear))
                            .overlay(Capsule().strokeBorder(color, lineWidth: 1.5))
                    }
                    .buttonStyle(.plain)
                    .disabled(!chips.canToggle(category))
                    .accessibilityIdentifier("journal-context-category-\(prompt.id)-\(category)")
                    .accessibilityAddTraits(on ? .isSelected : [])
                }
            }
            Text(suggestFailed ? "Couldn't suggest tags right now. Tick them yourself, or save and they're worked out later."
                 : chips.isStale(for: text) ? "Suggested from what you wrote before. Suggest again, or save and they're worked out from the new words."
                 : chips.isSuggested ? "Suggested from what you wrote. Untick anything that's wrong."
                 : "The screenshot run's calendar colours. Left unticked, they're worked out from your words.")
                .font(.footnote).foregroundStyle(.secondary)
        }
        .padding(.vertical, 4)
    }

    private func suggest(force: Bool = false) {
        // Save drops focus too, and an answer for a card being saved is
        // thrown away — a P1 call that preempted background work for nothing.
        guard prompt.calendarEvent != nil, !suggesting, !saving else { return }
        let words = text
        guard force ? !words.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                    : chips.wantsSuggestion(for: words) else { return }
        suggesting = true
        Task {
            let answer = await context.suggestCategories(prompt, text: words)
            suggesting = false
            suggestFailed = answer == nil
            if let answer { chips.suggest(answer, for: words) }
        }
    }

    private func save() {
        if recordingHere { recorder.stop() }
        typing = false
        saving = true
        Task {
            problem = await context.save(prompt, text: text, categories: chips.toSave(for: text))
            saving = false
            if problem == nil { onSaved() }
        }
    }
}

/// Daily → Needs context: today's photos and recordings saved without a word,
/// listed while the day is still remembered. Counted in the Daily badge.
/// The sheet is the page's (`todayContextSheet`): presented from a Form row,
/// it closed itself the moment a refresh redrew the list.
struct TodayContextSection: View {
    @ObservedObject var context: JournalContextModel
    let items: [JournalContextToday.Item]
    @Binding var opened: JournalContextPrompt?
    @State private var busy: String?
    @State private var problem: String?

    var body: some View {
        if !items.isEmpty {
            Section {
                ForEach(items) { item in row(item) }
                if let problem { Text(problem).font(.footnote).foregroundStyle(.red) }
            } header: {
                Text("Needs context (\(items.count))")
            } footer: {
                Text("Saved today with only photos or sound. A word about what was happening goes into the entry; its time stays the same.")
            }
        }
    }

    @ViewBuilder private func row(_ item: JournalContextToday.Item) -> some View {
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 2) {
                Text(title(item)).font(.subheadline)
                Text(detail(item)).font(.caption).foregroundStyle(.secondary)
            }
            Spacer()
            switch item {
            case .prompt(let prompt):
                Menu {
                    Button("Dismiss permanently", role: .destructive) {
                        busy = prompt.id
                        Task { problem = await context.dismiss(prompt); busy = nil }
                    }
                } label: { Image(systemName: "ellipsis.circle").accessibilityLabel("More") }
                .disabled(busy != nil)
                .accessibilityIdentifier("daily-context-more-\(prompt.id)")
                Button("Add") { problem = nil; opened = prompt }
                    .buttonStyle(.borderedProminent)
                    .disabled(busy != nil)
                    .accessibilityIdentifier("daily-context-open-\(prompt.id)")
            case .local:
                // The server answers for an entry only once it has it, and
                // lists one only after it has settled.
                Label("Uploading", systemImage: item.awaitingServer ? "clock" : "icloud.and.arrow.up")
                    .labelStyle(.iconOnly).foregroundStyle(.secondary)
                    .accessibilityLabel(item.awaitingServer ? "Uploaded, ready in a moment" : "Waiting to upload")
            }
        }
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("daily-context-\(item.id)")
    }

    private func title(_ item: JournalContextToday.Item) -> String {
        if case .prompt(let prompt) = item, prompt.title?.isEmpty == false { return prompt.displayTitle }
        return [item.photoCount > 0 ? "\(item.photoCount) photo\(item.photoCount == 1 ? "" : "s")" : nil,
                item.clipCount > 0 ? "\(item.clipCount) recording\(item.clipCount == 1 ? "" : "s")" : nil]
            .compactMap { $0 }.joined(separator: " · ")
    }

    private func detail(_ item: JournalContextToday.Item) -> String {
        let time = item.createdAt?.formatted(date: .omitted, time: .shortened) ?? ""
        if item.awaitingServer { return time + " · add words in a moment" }
        if case .local = item { return time + " · add words once it uploads" }
        return time
    }
}

extension View {
    /// The context sheet for `TodayContextSection`, hung on the page rather
    /// than a row. `chat` is read, not observed: it publishes every refresh tick.
    func todayContextSheet(_ opened: Binding<JournalContextPrompt?>, context: JournalContextModel,
                           capture: CaptureModel, chat: ChatModel) -> some View {
        sheet(item: opened) { prompt in
            JournalContextSheet(context: context, capture: capture, recorder: capture.recorder,
                                prompt: prompt, otherRecording: chat.isRecording)
        }
    }
}

/// Daily's way into one card, as a sheet.
private struct JournalContextSheet: View {
    @ObservedObject var context: JournalContextModel
    @ObservedObject var capture: CaptureModel
    @ObservedObject var recorder: Recorder
    let prompt: JournalContextPrompt
    var otherRecording = false
    @Environment(\.dismiss) private var dismiss
    @State private var problem: String?

    var body: some View {
        NavigationStack {
            Form {
                JournalContextCard(context: context, capture: capture, recorder: recorder, prompt: prompt,
                                   otherRecording: otherRecording, onSaved: { dismiss() })
                if let problem {
                    Section { Text(problem).foregroundStyle(.red) }
                }
            }
            .navigationTitle("Add journal context")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") {
                        if capture.commitJournalContextClips(prompt.id) { dismiss() }
                        else { problem = capture.message }
                    }
                    .disabled(recorder.isStarting)
                }
            }
            // Close explicitly commits stored clips; a swipe must not bypass it.
            .interactiveDismissDisabled()
        }
    }
}

#if DEBUG
/// Simulator-only stand-in: exercises the real cards and request payloads
/// without requiring a running server or modifying the user's journal.
enum JournalContextFixture {
    static let server: JournalContextDemoServer? = ProcessInfo.processInfo.arguments.contains("-journalContextFixture")
        ? JournalContextDemoServer() : nil
}

actor JournalContextDemoServer: JournalContextTransport {
    private var prompts: [JournalContextPrompt] = ((try? JSONDecoder().decode([JournalContextPrompt].self, from: Data("""
    [{"id":"01K00000000000000000000001","title":"Game night","createdAt":"2026-10-13T20:00:00Z",
      "calendarEvent":{"id":"01K00000000000000000000007","categoryTags":[]},
      "attachments":[{"id":"01K00000000000000000000003","kind":"image","name":"Victory screen","mime":"image/jpeg","position":0}]},
     {"id":"01K00000000000000000000002","title":"Evening sounds","createdAt":"2026-10-12T20:00:00Z",
      "attachments":[{"id":"01K00000000000000000000004","kind":"audio","name":"Game audio","mime":"audio/webm","position":0}]}]
    """.replacingOccurrences(of: "01K00000000000000000000002",
        with: ProcessInfo.processInfo.environment["JOURNAL_CONTEXT_RECORDING_ID"] ?? "01K00000000000000000000002").utf8))) ?? [])
        // One from five minutes ago: today's and settled, so Daily lists it too.
        + ((try? JSONDecoder().decode([JournalContextPrompt].self, from: Data("""
    [{"id":"01K00000000000000000000005","createdAt":"\(ISO8601DateFormatter().string(from: Date().addingTimeInterval(-300)))",
      "attachments":[{"id":"01K00000000000000000000006","kind":"image","name":"Lunch","mime":"image/jpeg","position":0}]}]
    """.utf8))) ?? [])

    func journalContextPrompts() -> [JournalContextPrompt] { prompts }
    func resolveJournalContext(_ id: String, resolution: JournalContextResolution) throws {
        if resolution.action == .save && resolution.content == "fail" { throw ChatError.server("Could not save context. Try again.") }
        prompts.removeAll { $0.id == id }
    }
    /// Two to a page, so the feed's paging is exercised with the three here.
    func journalContextBacklog(before: String?) -> JournalContextBacklogPage {
        let ordered = prompts.sorted { ($0.createdAt ?? "", $0.id) > ($1.createdAt ?? "", $1.id) }
        let rest = before.map { cursor in ordered.drop { $0.id != cursor }.dropFirst() }.map(Array.init) ?? ordered
        let page = Array(rest.prefix(2))
        return JournalContextBacklogPage(items: page, next: rest.count > 2 ? page.last?.id : nil)
    }
    func suggestJournalContextCategories(_ id: String, content: String) -> [String] { ["leisure", "indoors"] }
}
#endif

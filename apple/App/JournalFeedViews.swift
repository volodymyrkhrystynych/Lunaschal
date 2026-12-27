import AVKit
import Photos
import PhotosUI
import LunaschalCore
import SwiftUI
import UniformTypeIdentifiers

/// The Journal page, read the way the desktop's feed is: one timeline, newest
/// first, every entry's photos, clips and videos on its card, and a ring in an
/// event's category colours around the entries written during it.
struct JournalFeedView: View {
    @ObservedObject var model: CaptureModel
    @State private var query = ""
    /// The card at the top of the screen. Held by id, so an entry arriving
    /// above it (a sync, a capture becoming its server entry) doesn't move
    /// what is being read.
    @State private var anchor: String?

    private var searching: Bool { !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }

    /// What this device holds that the server's record doesn't show yet. An
    /// addition to an entry is shown on that entry, never as one of its own.
    private var localCaptures: [Capture] {
        let onServer = Set(model.journalRecords.map(\.id) + model.foodRecords.map(\.id) + model.spendingRecords.map(\.id))
        // Once the server's entry (or meal) is here it stands in for the
        // capture, which shares its id, so the card keeps its place in the list.
        return model.captures.filter { capture in
            capture.entryID == nil && capture.matchesSearch(query)
                && !onServer.contains(capture.snapshot?.id ?? capture.id)
        }
    }

    /// Server entries, meals and this device's captures, as one timeline.
    private var items: [FeedItem] {
        let records = model.journalRecords.map {
            FeedItem.entry($0, JournalTimestamp.parse($0.data?["createdAt"]?.string) ?? .distantPast)
        }
        let meals = model.foodRecords.map {
            FeedItem.meal($0, JournalTimestamp.parse($0.data?["createdAt"]?.string) ?? .distantPast)
        }
        let purchases = model.spendingRecords.map {
            FeedItem.purchase($0, JournalTimestamp.parse($0.data?["createdAt"]?.string) ?? .distantPast)
        }
        // A day's map card sits at the day's last second, as its summary. Not
        // a search result: it has no text of its own.
        let days = searching ? [] : model.locationDays.map {
            FeedItem.day($0, JournalTimestamp.parse($0.archivedAt) ?? .distantPast)
        }
        // A month's timelapse closes its month, just under that last day's map.
        let months = searching ? [] : model.timelapses.map {
            FeedItem.month($0, (JournalTimestamp.parse($0.archivedAt) ?? .distantPast).addingTimeInterval(-0.5))
        }
        return (records + meals + purchases + days + months + localCaptures.map { FeedItem.capture($0) })
            .sorted { $0.time > $1.time }
    }

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 14) {
                if !model.pendingEdits.isEmpty {
                    FeedHeading("Pending edits")
                    ForEach(model.pendingEdits) { edit in
                        NavigationLink { PendingEditView(model: model, edit: edit) } label: {
                            FeedCard {
                                Text(edit.original.title).lineLimit(1)
                                Text(edit.state == "pending" ? "Saved on device · Waiting to sync" : "Needs resolution")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                        }.buttonStyle(.plain)
                    }
                    FeedHeading("Journal")
                }
                ForEach(blocks(items), id: \.id) { block in
                    switch block {
                    case .item(let item): card(item)
                    case .event(let occurrence, let items):
                        EventGroup(occurrence: occurrence) { ForEach(items, id: \.id) { card($0) } }
                    }
                }
                if model.journalRecords.count < model.journalCount {
                    Button("Load more entries (\(model.journalRecords.count) of \(model.journalCount))") { model.loadMoreJournal() }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 8)
                }
            }
            .padding(.horizontal, 16)
            .padding(.vertical, 8)
            .scrollTargetLayout()
        }
        .scrollPosition(id: $anchor, anchor: .top)
        .background(Color(.systemGroupedBackground))
        .overlay {
            if localCaptures.isEmpty && model.journalRecords.isEmpty && model.foodRecords.isEmpty
                && model.spendingRecords.isEmpty && model.pendingEdits.isEmpty {
                ContentUnavailableView(searching ? "No matching entries" : "No captures yet", systemImage: "book.closed")
            }
        }
        .navigationTitle("Journal")
        #if DEBUG
        .toolbar {
            if JournalFixture.arrivalEnabled {
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Arrive") { model.fixtureArrival() }.accessibilityIdentifier("fixture-arrive")
                }
            }
        }
        #endif
        .searchable(text: $query, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search saved journal")
        .onAppear { model.searchJournal(query) }
        .onChange(of: query) { _, value in
            anchor = nil
            model.searchJournal(value)
        }
    }

    @ViewBuilder private func card(_ item: FeedItem) -> some View {
        switch item {
        case .entry(let record, _): EntryCard(model: model, record: record)
        case .meal(let record, _): FoodEntryCard(model: model, record: record)
        case .purchase(let record, _): SpendingEntryCard(model: model, record: record)
        case .day(let day, _): LocationDayCard(model: model, day: day)
        case .month(let timelapse, _): TimelapseCard(model: model, timelapse: timelapse)
        case .capture(let capture):
            NavigationLink { CaptureDetail(model: model, id: capture.id) } label: {
                LocalCaptureCard(model: model, capture: capture)
            }.buttonStyle(.plain)
        }
    }

    private enum FeedItem {
        case entry(SyncChange, Date)
        case meal(SyncChange, Date)
        case purchase(SyncChange, Date)
        case day(LocationDay, Date)
        case month(MonthTimelapse, Date)
        case capture(Capture)
        var id: String {
            switch self {
            case .entry(let record, _): return record.id
            case .meal(let record, _): return "meal:" + record.id
            case .purchase(let record, _): return "purchase:" + record.id
            case .day(let day, _): return "day:" + day.date
            case .month(let timelapse, _): return "timelapse:" + timelapse.month
            // The entry's own id: the same card before and after it syncs.
            case .capture(let capture):
                let id = capture.snapshot?.id ?? capture.id
                switch capture.kind {
                case .food: return "meal:" + id
                case .spending: return "purchase:" + id
                case .journal: return id
                }
            }
        }
        var time: Date {
            switch self {
            case .entry(_, let time), .meal(_, let time), .purchase(_, let time), .day(_, let time),
                 .month(_, let time): return time
            case .capture(let capture): return capture.createdAt
            }
        }
    }

    private enum Block {
        case item(FeedItem)
        case event(CalendarOccurrence, [FeedItem])
        var id: String {
            switch self {
            case .item(let item): return item.id
            // The occurrence alone: an entry joining the run mustn't make it a new view.
            case .event(let occurrence, _): return "event:\(occurrence.id)"
            }
        }
    }

    /// The feed cut into runs: an item on its own, or an event's border
    /// around the items written during it.
    private func blocks(_ items: [FeedItem]) -> [Block] {
        let spans = searching ? [] : JournalEventGroups.spans(times: items.map(\.time), occurrences: model.journalOccurrences)
        var out: [Block] = []
        var index = 0
        var next = spans.makeIterator()
        var span = next.next()
        while index < items.count {
            if let current = span, current.start == index {
                out.append(.event(current.occurrence, Array(items[current.start...current.end])))
                index = current.end + 1
                span = next.next()
            } else {
                out.append(.item(items[index]))
                index += 1
            }
        }
        return out
    }
}

private struct FeedHeading: View {
    let text: String
    init(_ text: String) { self.text = text }
    var body: some View {
        Text(text).font(.footnote.weight(.semibold)).foregroundStyle(.secondary).textCase(.uppercase)
            .padding(.top, 4)
    }
}

private struct FeedCard<Content: View>: View {
    @ViewBuilder let content: Content
    var body: some View {
        VStack(alignment: .leading, spacing: 8) { content }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(12)
            .background(Color(.secondarySystemGroupedBackground), in: RoundedRectangle(cornerRadius: 12))
            .contentShape(RoundedRectangle(cornerRadius: 12))
    }
}

/// An event's border: one ring per category, widening outward, the web's
/// `categoryRingBoxShadow`.
private struct EventGroup<Content: View>: View {
    let occurrence: CalendarOccurrence
    @ViewBuilder let content: Content

    private static var ring: CGFloat { 3 }
    private var colors: [Color] {
        occurrence.event.categoryTags.compactMap { CalendarCategory.colors[$0] }.map(Color.init(hex:))
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                HStack(alignment: .firstTextBaseline) {
                    Text(occurrence.event.title).font(.caption.weight(.semibold))
                    Spacer()
                    Text(eventTimeLabel(occurrence)).font(.caption).foregroundStyle(.secondary)
                }
                if let description = occurrence.event.authoredDescriptionText {
                    AuthoredTextView(text: description).font(.subheadline)
                }
            }
            .padding(.horizontal, 4)
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("journal-event-group")
            content
        }
        .padding(6)
        .overlay {
            ForEach(Array(colors.enumerated()), id: \.offset) { index, color in
                let outset = Self.ring * CGFloat(index)
                RoundedRectangle(cornerRadius: 14 + outset)
                    .strokeBorder(color, lineWidth: Self.ring)
                    .padding(-outset)
            }
        }
        .padding(Self.ring * CGFloat(max(0, colors.count - 1)))
    }
}

/// A capture on its way to the server: its words, its photos, where it stands.
private struct LocalCaptureCard: View {
    @ObservedObject var model: CaptureModel
    let capture: Capture

    var body: some View {
        FeedCard {
            Text(capture.snapshot?.title ?? (capture.text.isEmpty
                ? (capture.files.first?.name ?? (capture.links.isEmpty ? "Recording" : "Journal entry")) : capture.text))
                .lineLimit(2)
                // The server's title is generated; the words typed here are the user's.
                .authored(capture.snapshot?.title == nil && !capture.text.isEmpty ? .user : .ai)
            if capture.kind == .food { Label("Food log", systemImage: "fork.knife").font(.caption) }
            if capture.kind == .spending { Label("Spending", systemImage: "banknote").font(.caption) }
            let photos = capture.files.filter(\.isImage).compactMap { try? model.store.fileURL($0) }
            if !photos.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 6) {
                        ForEach(photos, id: \.self) { url in
                            LocalThumbnail(url: url).frame(height: 90)
                        }
                    }
                }
            }
            if !capture.clips.isEmpty || capture.attachmentID != nil {
                Label(capture.clips.count > 1 ? "\(capture.clips.count) recordings" : "Recording", systemImage: "waveform")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if !capture.links.isEmpty {
                Label(capture.links.count == 1 ? "1 link" : "\(capture.links.count) links",
                      systemImage: "link")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Text(capture.createdAt, format: .dateTime.month().day().hour().minute())
                .font(.caption).foregroundStyle(.secondary)
            EntryWeatherText(weather: capture.entryWeather)
            Text(captureStatus(capture)).font(.caption)
        }
    }
}

private struct LocalThumbnail: View {
    let url: URL
    @State private var image: UIImage?
    var body: some View {
        Group {
            if let image { Image(uiImage: image).resizable().scaledToFit() }
            else { Color.secondary.opacity(0.15).aspectRatio(1, contentMode: .fit) }
        }
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .task(id: url) { image = await Thumbnails.load(url, size: 240) }
    }
}

enum Thumbnails {
    /// A picture scaled down off the main thread: a phone photo is 12 MP.
    static func load(_ url: URL, size: CGFloat) async -> UIImage? {
        await Task.detached(priority: .userInitiated) {
            guard let image = UIImage(contentsOfFile: url.path) else { return nil }
            return await image.byPreparingThumbnail(ofSize: fitted(image.size, size)) ?? image
        }.value
    }

    private static func fitted(_ size: CGSize, _ longest: CGFloat) -> CGSize {
        let scale = min(1, longest * 2 / max(size.width, size.height, 1))
        return CGSize(width: size.width * scale, height: size.height * scale)
    }
}

/// One server entry: what was written, then everything hung off it.
private struct EntryCard: View {
    @ObservedObject var model: CaptureModel
    let record: SyncChange
    @State private var sharing: SharePayload?

    private var attachments: [JournalAttachmentItem] { model.journalAttachments[record.id] ?? [] }
    private var created: Date? { JournalTimestamp.parse(record.data?["createdAt"]?.string) }
    private var content: String { record.data?["content"]?.string ?? "" }
    private var title: String? {
        guard let title = record.data?["title"]?.string, !title.isEmpty else { return nil }
        return title
    }

    var body: some View {
        FeedCard {
            NavigationLink { JournalRecordView(model: model, record: record) } label: {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .firstTextBaseline) {
                        Group {
                            if let title = record.authored("title", fallback: .ai) {
                                AuthoredTextView(text: title)
                            } else {
                                Text(content.isEmpty ? "Entry" : "Untitled")
                            }
                        }
                        .font(.headline).lineLimit(2)
                        Spacer()
                        if let created {
                            Text(created, format: .dateTime.month(.abbreviated).day().hour().minute())
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    ForEach(model.journalFicLabels[record.id] ?? [], id: \.self) { label in
                        Label(label, systemImage: "books.vertical").font(.subheadline).foregroundStyle(.secondary).lineLimit(2)
                            .accessibilityIdentifier("journal-entry-fic")
                    }
                    EntryWeatherText(weather: EntryWeather.parse(record.data?["weather"]?.string))
                    if let content = record.authored("content", fallback: record.journalContentFallback) {
                        AuthoredTextView(text: content).font(.body).lineLimit(10).multilineTextAlignment(.leading)
                    }
                    PendingAdditionsRow(additions: model.pendingAdditions(to: record.id))
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("journal-entry")
            .contextMenu { EntryShareButtons(model: model, record: record, sharing: $sharing) }
            .sheet(item: $sharing) { ShareSheet(payload: $0) }

            let photos = attachments.filter { $0.media == .image }
            if !photos.isEmpty { PhotoStrip(model: model, photos: photos, entryDate: created) }
            ForEach(attachments.filter { $0.media == .youtube || $0.media == .video }) { item in
                VideoCard(model: model, item: item, entryDate: created)
            }
            ForEach(attachments.filter { $0.media == .webpage }) { item in
                WebPageCard(model: model, item: item)
            }
            ForEach(attachments.filter { $0.media == .audio }) { item in
                AudioRow(model: model, item: item)
            }
            ForEach(attachments.filter { $0.media == .file }) { item in
                NavigationLink {
                    DownloadedMediaView(model: model, collection: "journal_attachments", id: item.id,
                                        mime: item.mime, title: item.name.isEmpty ? "Attachment" : item.name)
                } label: { Label(item.name.isEmpty ? "Attachment" : item.name, systemImage: "doc") }
                .font(.subheadline)
            }
        }
    }
}

// MARK: Meals

/// One meal from the food log: what was eaten, where, and its photos and clips.
private struct FoodEntryCard: View {
    @ObservedObject var model: CaptureModel
    let record: SyncChange

    private var meal: FoodEntryRecord? { FoodEntryRecord(record: record) }
    private var media: [JournalAttachmentItem] { model.foodMedia[record.id] ?? [] }

    var body: some View {
        FeedCard {
            NavigationLink { FoodRecordView(model: model, record: record) } label: {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .firstTextBaseline) {
                        Label(meal?.heading ?? "Meal", systemImage: "fork.knife").font(.headline).lineLimit(2)
                        Spacer()
                        if let created = meal?.createdAt {
                            Text(created, format: .dateTime.month(.abbreviated).day().hour().minute())
                                .font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    if let place = meal?.place { Text(place).font(.subheadline).foregroundStyle(.secondary) }
                    EntryWeatherText(weather: EntryWeather.parse(meal?.weather))
                    if let body = meal?.authoredBody {
                        AuthoredTextView(text: body).font(.body).lineLimit(6).multilineTextAlignment(.leading)
                    }
                    PendingAdditionsRow(additions: model.pendingAdditions(to: record.id))
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("food-entry")
            MealMedia(model: model, media: media)
        }
    }
}

private struct MealMedia: View {
    @ObservedObject var model: CaptureModel
    let media: [JournalAttachmentItem]

    var body: some View {
        let photos = media.filter { $0.media == .image }
        if !photos.isEmpty { PhotoStrip(model: model, photos: photos) }
        ForEach(media.filter { $0.media == .video }) { item in VideoCard(model: model, item: item) }
        ForEach(media.filter { $0.media == .audio }) { item in AudioRow(model: model, item: item) }
    }
}

/// A meal opened from the Journal: read it, or edit its dish, place and notes
/// and add photos, videos and recordings with the Capture tab's own buttons.
/// Everything is saved on the device first and sent when it can be.
struct FoodRecordView: View {
    @ObservedObject var model: CaptureModel
    let record: SyncChange
    @State private var editing = false
    @State private var dish = ""
    @State private var place = ""
    @State private var notes = ""
    @FocusState private var typing: Bool
    @Environment(\.dismiss) private var dismiss

    private var meal: FoodEntryRecord? { FoodEntryRecord(record: record) }
    private var staged: CaptureDraft { model.entryDrafts[record.id] ?? CaptureDraft() }
    private var changes: [String: JSONValue] {
        var out: [String: JSONValue] = [:]
        if dish != meal?.dish ?? "" { out["dish"] = .string(dish) }
        if place != meal?.place ?? "" { out["place"] = .string(place) }
        if notes != meal?.notes ?? "" { out["notes"] = .string(notes) }
        return out
    }

    var body: some View {
        Form {
            if editing {
                Section {
                    TextField("Dish", text: $dish).focused($typing)
                    TextField("Place", text: $place).focused($typing)
                    TextEditor(text: $notes).frame(minHeight: 160).focused($typing)
                        .accessibilityLabel("Meal notes")
                    AttachmentButtons(model: model, recorder: model.recorder, entryID: record.id,
                                      kind: .food) { typing = false }
                }
                if !staged.isEmpty {
                    Section("Adding") { StagedAttachmentRows(model: model, recorder: model.recorder, draft: staged) }
                }
                Section {
                    Button("Save edit on this device") {
                        if model.saveEdit(record, changes: changes) { dismiss() }
                    }
                    .disabled(changes.isEmpty && staged.isEmpty)
                    Button("Cancel", role: .cancel) { model.discardEdit(record.id); editing = false }
                }
            } else {
                Section {
                    if let place = meal?.place { LabeledContent("Place", value: place) }
                    if let rating = meal?.rating {
                        LabeledContent("Rating", value: String(repeating: "★", count: rating))
                    }
                    if let created = meal?.createdAt { LabeledContent("Eaten", value: created.formatted()) }
                    if let notes = meal?.authoredNotes { AuthoredTextView(text: notes).textSelection(.enabled) }
                    if let raw = meal?.authoredRaw, raw.text != meal?.notes {
                        DisclosureGroup("What was written and said") {
                            AuthoredTextView(text: raw).textSelection(.enabled)
                        }
                    }
                    PendingAdditionsRow(additions: model.pendingAdditions(to: record.id))
                }
                let media = model.foodMedia[record.id] ?? []
                if !media.isEmpty {
                    Section("Photos and recordings") { MealMedia(model: model, media: media) }
                }
            }
        }
        .navigationTitle(meal?.heading ?? "Meal").navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if !editing { ToolbarItem(placement: .primaryAction) { Button("Edit") { startEditing() } } }
        }
        .onAppear { if !editing && !staged.isEmpty { startEditing() } }
    }

    private func startEditing() {
        dish = meal?.dish ?? ""; place = meal?.place ?? ""; notes = meal?.notes ?? ""
        editing = true
    }
}

// MARK: Purchases

/// One purchase: where, what for and how much, with its receipt and any clip.
/// A line typed on the Daily page has nothing else, and is just that row.
private struct SpendingEntryCard: View {
    @ObservedObject var model: CaptureModel
    let record: SyncChange

    private var purchase: SpendingEntryRecord? { SpendingEntryRecord(record: record) }
    private var media: [JournalAttachmentItem] { model.spendingMedia[record.id] ?? [] }

    var body: some View {
        FeedCard {
            NavigationLink { SpendingRecordView(model: model, record: record) } label: {
                VStack(alignment: .leading, spacing: 6) {
                    HStack(alignment: .firstTextBaseline) {
                        Label(purchase?.heading ?? "Purchase", systemImage: "banknote").font(.headline).lineLimit(2)
                        Spacer()
                        SpendingAmountText(cents: purchase?.amountCents).font(.headline)
                    }
                    if let created = purchase?.createdAt {
                        Text(created, format: .dateTime.month(.abbreviated).day().hour().minute())
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    if let body = purchase?.authoredBody {
                        AuthoredTextView(text: body).font(.body).lineLimit(4).multilineTextAlignment(.leading)
                    }
                    PendingAdditionsRow(additions: model.pendingAdditions(to: record.id))
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("spending-entry")
            MealMedia(model: model, media: media)
        }
    }
}

/// An amount in CAD, or a dash while the receipt has not been read — never $0.
private struct SpendingAmountText: View {
    let cents: Int?

    var body: some View {
        if let cents {
            Text((Decimal(cents) / 100).formatted(.currency(code: "CAD"))).monospacedDigit()
        } else {
            Text("—").foregroundStyle(.secondary).accessibilityLabel("Amount not read yet")
        }
    }
}

/// A purchase opened from the Journal: read it, or correct what was read out
/// of the receipt and add photos and recordings. Saved on the device first.
struct SpendingRecordView: View {
    @ObservedObject var model: CaptureModel
    let record: SyncChange
    @State private var editing = false
    @State private var merchant = ""
    @State private var category = ""
    @State private var amount = ""
    @State private var notes = ""
    @State private var amountError: String?
    @FocusState private var typing: Bool
    @Environment(\.dismiss) private var dismiss

    private var purchase: SpendingEntryRecord? { SpendingEntryRecord(record: record) }
    private var staged: CaptureDraft { model.entryDrafts[record.id] ?? CaptureDraft() }
    private var shownAmount: String {
        purchase?.amountCents.map { String(format: "%d.%02d", $0 / 100, $0 % 100) } ?? ""
    }
    private var changes: [String: JSONValue] {
        var out: [String: JSONValue] = [:]
        if merchant != purchase?.merchant ?? "" { out["merchant"] = .string(merchant) }
        if category != purchase?.category ?? "" { out["category"] = .string(category) }
        if notes != purchase?.notes ?? "" { out["notes"] = .string(notes) }
        if amount != shownAmount, let cents = SpendingAmount.cents(amount) { out["amountCents"] = .number(Double(cents)) }
        return out
    }

    var body: some View {
        Form {
            if editing {
                Section {
                    TextField("Merchant", text: $merchant).focused($typing)
                    TextField("Category", text: $category).focused($typing)
                    TextField("Amount (CAD)", text: $amount).keyboardType(.decimalPad).focused($typing)
                        .accessibilityLabel("Spending amount")
                    if let amountError { Text(amountError).font(.footnote).foregroundStyle(.red) }
                    TextEditor(text: $notes).frame(minHeight: 120).focused($typing)
                        .accessibilityLabel("Purchase notes")
                    AttachmentButtons(model: model, recorder: model.recorder, entryID: record.id,
                                      kind: .spending) { typing = false }
                }
                if !staged.isEmpty {
                    Section("Adding") { StagedAttachmentRows(model: model, recorder: model.recorder, draft: staged) }
                }
                Section {
                    Button("Save edit on this device") { save() }
                        .disabled(changes.isEmpty && staged.isEmpty && amount == shownAmount)
                    Button("Cancel", role: .cancel) { model.discardEdit(record.id); editing = false }
                }
            } else {
                Section {
                    LabeledContent("Amount") { SpendingAmountText(cents: purchase?.amountCents) }
                    if let merchant = purchase?.merchant { LabeledContent("Merchant", value: merchant) }
                    if let category = purchase?.category { LabeledContent("Category", value: category) }
                    if let created = purchase?.createdAt { LabeledContent("Spent", value: created.formatted()) }
                    if let notes = purchase?.authoredNotes { AuthoredTextView(text: notes).textSelection(.enabled) }
                    if let raw = purchase?.authoredRaw, raw.text != purchase?.notes {
                        DisclosureGroup("What was written and said") {
                            AuthoredTextView(text: raw).textSelection(.enabled)
                        }
                    }
                    PendingAdditionsRow(additions: model.pendingAdditions(to: record.id))
                }
                let media = model.spendingMedia[record.id] ?? []
                if !media.isEmpty {
                    Section("Receipt and recordings") { MealMedia(model: model, media: media) }
                }
            }
        }
        .navigationTitle(purchase?.heading ?? "Purchase").navigationBarTitleDisplayMode(.inline)
        .toolbar {
            if !editing { ToolbarItem(placement: .primaryAction) { Button("Edit") { startEditing() } } }
        }
        .onAppear { if !editing && !staged.isEmpty { startEditing() } }
        .onChange(of: amount) { _, _ in amountError = nil }
    }

    private func save() {
        // An amount can be corrected but not cleared, and never rounded.
        if amount != shownAmount, SpendingAmount.cents(amount) == nil {
            amountError = DailyError.invalidAmount.localizedDescription
            return
        }
        if model.saveEdit(record, changes: changes) { dismiss() }
    }

    private func startEditing() {
        merchant = purchase?.merchant ?? ""; category = purchase?.category ?? ""
        notes = purchase?.notes ?? ""; amount = shownAmount
        editing = true
    }
}

// MARK: Where the day went

/// The web's map card: where the phone went that day, time at Home and Work,
/// and each commute with how it was made. The picture is the server's, named
/// by version, so a cached copy is never stale.
private struct LocationDayCard: View {
    @ObservedObject var model: CaptureModel
    let day: LocationDay
    @State private var image: UIImage?
    @State private var missing = false
    @State private var enlarged = false

    private var summary: String { day.summary }

    var body: some View {
        FeedCard {
            Label(dayTitle, systemImage: "map").font(.subheadline.weight(.semibold))
            if !summary.isEmpty {
                Text(summary).font(.caption).foregroundStyle(.secondary)
                    .accessibilityIdentifier("day-pin-summary")
            }
            if let line = Whereabouts.line(day.whereabouts) {
                Text(line).font(.subheadline).foregroundStyle(.secondary)
                    .accessibilityIdentifier("day-whereabouts")
            }
            ForEach(Array((day.commutes ?? []).enumerated()), id: \.offset) { _, trip in
                Label(Whereabouts.commuteLine(trip), systemImage: Whereabouts.modeSymbol(trip.mode))
                    .font(.footnote).foregroundStyle(.secondary)
            }
            // Opens the day on a real map, where it can be drawn on.
            Button { enlarged = true } label: {
                Group {
                    if let image {
                        Image(uiImage: image).resizable().scaledToFit()
                    } else {
                        ZStack {
                            Color.secondary.opacity(0.15)
                            if missing { Image(systemName: "map").foregroundStyle(.secondary) } else { ProgressView() }
                        }
                        .aspectRatio(1.5, contentMode: .fit)
                    }
                }
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Map of \(dayTitle)")
        }
        .task(id: day.imageUrl) {
            if let data = await model.dayMap(day) { image = UIImage(data: data) }
            missing = image == nil
        }
        .fullScreenCover(isPresented: $enlarged) {
            DayMapView(model: model, day: day, fallback: image)
        }
    }

    private var dayTitle: String {
        guard let date = DayKey.date(day.date) else { return day.date }
        return date.formatted(.dateTime.weekday(.wide).month(.abbreviated).day())
    }
}

// MARK: A month in motion

/// A finished month's movement as a video, streamed from the server.
private struct TimelapseCard: View {
    @ObservedObject var model: CaptureModel
    let timelapse: MonthTimelapse
    @State private var poster: UIImage?
    @State private var player: AVPlayer?
    @State private var failed = false

    var body: some View {
        FeedCard {
            Label("Where you went — \(timelapse.title())", systemImage: "film")
                .font(.subheadline.weight(.semibold))
            Button(action: open) {
                ZStack {
                    if let poster {
                        Image(uiImage: poster).resizable().scaledToFit()
                    } else {
                        Color.secondary.opacity(0.15).aspectRatio(16 / 9, contentMode: .fit)
                    }
                    Image(systemName: "play.fill").font(.title2).foregroundStyle(.white)
                        .padding(14).background(.black.opacity(0.6), in: Circle())
                }
                .clipShape(RoundedRectangle(cornerRadius: 8))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("Play timelapse of \(timelapse.title())")
            .accessibilityIdentifier("journal-timelapse")
            if failed {
                Text("This video needs the server.").font(.caption).foregroundStyle(.orange)
            }
        }
        .task(id: timelapse.posterUrl) {
            if let data = await model.timelapsePoster(timelapse) { poster = UIImage(data: data) }
        }
        .fullScreenCover(isPresented: Binding(get: { player != nil }, set: { if !$0 { player?.pause(); player = nil } })) {
            if let player {
                VideoPlayer(player: player)
                    .ignoresSafeArea()
                    .overlay(alignment: .topLeading) {
                        Button("Done") { self.player?.pause(); self.player = nil }
                            .buttonStyle(.borderedProminent).padding()
                    }
                    .onAppear { player.play() }
            }
        }
    }

    private func open() {
        try? AVAudioSession.sharedInstance().setCategory(.playback)
        player = model.timelapsePlayer(timelapse)
        failed = player == nil
    }
}

// MARK: Photos

/// A strip of fixed-height pictures, each width following its photo, blown
/// up full screen on a tap: the web's journal photo strip.
struct PhotoStrip: View {
    @ObservedObject var model: CaptureModel
    let photos: [JournalAttachmentItem]
    /// The entry's own time, so a photo taken on another day can say so.
    var entryDate: Date? = nil
    @State private var shown: JournalAttachmentItem?
    @State private var sharing: SharePayload?

    var body: some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(photos) { photo in
                    Button { shown = photo } label: {
                        RemoteThumbnail(model: model, item: photo, height: 120)
                            .overlay(alignment: .topLeading) { if photo.isLivePhoto { LiveBadge() } }
                    }
                        .buttonStyle(.plain)
                        .accessibilityLabel(photo.description ?? (photo.name.isEmpty ? "Photo" : photo.name))
                        .accessibilityValue(photo.isLivePhoto ? "Live Photo" : "")
                        .accessibilityIdentifier("journal-photo")
                        .contextMenu { PhotoShareButtons(model: model, photo: photo, sharing: $sharing) }
                }
            }
        }
        .fullScreenCover(item: $shown) { photo in PhotoViewer(model: model, item: photo, entryDate: entryDate) }
        .sheet(item: $sharing) { ShareSheet(payload: $0) }
    }
}

/// A Live Photo, played the way Photos plays one: press and hold.
private struct LivePhotoPlayer: UIViewRepresentable {
    let photo: PHLivePhoto

    func makeUIView(context: Context) -> PHLivePhotoView {
        let view = PHLivePhotoView()
        view.contentMode = .scaleAspectFit
        view.livePhoto = photo
        return view
    }

    func updateUIView(_ view: PHLivePhotoView, context: Context) {
        if view.livePhoto !== photo { view.livePhoto = photo }
    }
}

private struct RemoteThumbnail: View {
    @ObservedObject var model: CaptureModel
    let item: JournalAttachmentItem
    var poster = false
    let height: CGFloat
    @State private var image: UIImage?
    @State private var missing = false

    var body: some View {
        Group {
            if let image {
                Image(uiImage: image).resizable().scaledToFit()
            } else {
                ZStack {
                    Color.secondary.opacity(0.15)
                    if missing { Image(systemName: "photo").foregroundStyle(.secondary) } else { ProgressView() }
                }
                .aspectRatio(poster ? 16 / 9 : 1, contentMode: .fit)
            }
        }
        .frame(height: height)
        .clipShape(RoundedRectangle(cornerRadius: 8))
        .task(id: item.cacheName) {
            if let file = await model.journalMediaFile(item, thumbnail: poster) {
                image = await Thumbnails.load(file, size: height * 2)
            }
            missing = image == nil
        }
    }
}

private struct PhotoViewer: View {
    @ObservedObject var model: CaptureModel
    let item: JournalAttachmentItem
    var entryDate: Date? = nil
    @Environment(\.dismiss) private var dismiss
    @State private var image: UIImage?
    @State private var live: PHLivePhoto?
    @State private var missing = false
    @State private var shareURL: URL?
    @State private var copied = false
    /// Why Undo did not work. Shown here: the app-wide alert sits behind this
    /// cover, and presenting it would close the photo out from under the user.
    @State private var undoProblem: String?
    @State private var zoom: CGFloat = 1
    @GestureState private var pinch: CGFloat = 1

    var body: some View {
        NavigationStack {
            ZStack {
                Color.black.ignoresSafeArea()
                if let live {
                    LivePhotoPlayer(photo: live)
                        .accessibilityIdentifier("journal-live-photo")
                } else if let image {
                    GeometryReader { space in
                        ScrollView([.horizontal, .vertical], showsIndicators: false) {
                            Image(uiImage: image).resizable().scaledToFit()
                                .frame(width: space.size.width * zoom * pinch,
                                       height: space.size.height * zoom * pinch)
                        }
                    }
                    .gesture(MagnifyGesture().updating($pinch) { value, state, _ in state = value.magnification }
                        .onEnded { zoom = min(6, max(1, zoom * $0.magnification)) })
                    .onTapGesture(count: 2) { withAnimation { zoom = zoom > 1 ? 1 : 2.5 } }
                } else if missing {
                    ContentUnavailableView("Photo unavailable offline", systemImage: "wifi.slash",
                                           description: Text("Download the library, or open this again when connected."))
                } else {
                    ProgressView().tint(.white)
                }
            }
            .safeAreaInset(edge: .bottom) {
                let taken = entryDate.flatMap { item.takenLabel(entryDate: $0) }
                let text = [taken.map { $0.prefix(1).uppercased() + $0.dropFirst() }, item.description ?? item.transcript]
                    .compactMap { $0 }.joined(separator: "\n")
                if !text.isEmpty {
                    Text(text).font(.footnote).foregroundStyle(.white).padding()
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(.black.opacity(0.6))
                }
            }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { Button("Done") { dismiss() } }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    if item.autoRotation != 0 {
                        // Closes on success: the strip behind shows the result.
                        Button {
                            Task {
                                if let problem = await model.undoRotation(item) { undoProblem = problem } else { dismiss() }
                            }
                        } label: { Label("Undo auto-rotate", systemImage: "arrow.uturn.backward") }
                            .accessibilityIdentifier("photo-undo-rotation")
                    }
                    Button {
                        Task { copied = await model.copyPhoto(item) }
                    } label: { Label(copied ? "Copied" : "Copy Photo", systemImage: copied ? "checkmark" : "doc.on.doc") }
                        .disabled(image == nil)
                        .accessibilityIdentifier("photo-copy")
                    if let shareURL {
                        ShareLink(item: shareURL) { Label("Share", systemImage: "square.and.arrow.up") }
                            .accessibilityIdentifier("photo-share")
                    }
                }
            }
            .toolbarBackground(.black, for: .navigationBar)
            .toolbarColorScheme(.dark, for: .navigationBar)
            .navigationTitle(item.name).navigationBarTitleDisplayMode(.inline)
            .alert("Lunaschal", isPresented: Binding(get: { undoProblem != nil }, set: { if !$0 { undoProblem = nil } })) {
                Button("OK") { undoProblem = nil }
            } message: { Text(undoProblem ?? "") }
        }
        .task {
            if let file = await model.journalMediaFile(item) {
                image = await Task.detached { UIImage(contentsOfFile: file.path) }.value
            }
            missing = image == nil
            if image != nil { shareURL = await model.shareableFile(item) }
            // The still shows at once; the clip, when it arrives, turns it into
            // a Live Photo. Offline with no clip fetched, the still is all there is.
            if item.isLivePhoto, let still = await model.journalMediaFile(item),
               let motion = await model.journalMotionFile(item) {
                live = await Self.livePhoto(still: still, motion: motion, mime: item.mime)
            }
        }
    }

    /// PhotoKit pairs the two by their file extensions, which the cached
    /// copies do not have, so they are linked under names that say what they are.
    private static func livePhoto(still: URL, motion: URL, mime: String) async -> PHLivePhoto? {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("live-" + still.lastPathComponent,
                                                                                    isDirectory: true)
        let ext = UTType(mimeType: mime)?.preferredFilenameExtension ?? "jpg"
        let named = (folder.appendingPathComponent("still").appendingPathExtension(ext),
                     folder.appendingPathComponent("motion.mov"))
        do {
            try? FileManager.default.removeItem(at: folder)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            for (source, name) in [(still, named.0), (motion, named.1)] {
                if (try? FileManager.default.linkItem(at: source, to: name)) == nil {
                    try FileManager.default.copyItem(at: source, to: name)
                }
            }
        } catch { return nil }
        return await withCheckedContinuation { done in
            var resumed = false
            PHLivePhoto.request(withResourceFileURLs: [named.0, named.1], placeholderImage: nil,
                                targetSize: .zero, contentMode: .aspectFit) { photo, info in
                // Called more than once: a degraded version first, then the full one.
                let degraded = (info[PHLivePhotoInfoIsDegradedKey] as? Bool) == true
                guard !resumed, photo == nil || !degraded else { return }
                resumed = true
                done.resume(returning: photo)
            }
        }
    }
}

// MARK: Audio

/// A clip played in place, with its transcript and what was heard in it
/// folded underneath.
struct AudioRow: View {
    @ObservedObject var model: CaptureModel
    let item: JournalAttachmentItem
    @State private var player: AVPlayer?
    @State private var playing = false
    @State private var loading = false
    @State private var failed = false
    @State private var elapsed: Double = 0
    @State private var duration: Double = 0
    @State private var observer: Any?

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 10) {
                Button(action: toggle) {
                    ZStack {
                        if loading { ProgressView() }
                        else { Image(systemName: playing ? "pause.fill" : "play.fill").font(.body) }
                    }
                    .frame(width: 36, height: 36)
                    .background(Color.accentColor.opacity(0.15), in: Circle())
                }
                .buttonStyle(.plain)
                .disabled(loading || model.recorder.activeID != nil)
                .accessibilityLabel(playing ? "Pause" : "Play")
                .accessibilityIdentifier("journal-audio-play")
                VStack(alignment: .leading, spacing: 4) {
                    Text(item.name.isEmpty ? "Voice clip" : item.name).font(.subheadline).lineLimit(1)
                    if duration > 0 {
                        ProgressView(value: min(elapsed, duration), total: duration)
                        Text("\(clock(elapsed)) / \(clock(duration))").font(.caption2.monospacedDigit())
                            .foregroundStyle(.secondary)
                    } else if failed {
                        Text("Unavailable offline").font(.caption).foregroundStyle(.orange)
                    }
                }
            }
            if let transcript = item.transcript {
                DisclosureGroup("Transcript") {
                    // Speech-to-text of the user's own recording; a YouTube video's is not theirs.
                    Text(transcript).font(.subheadline).authored(item.media == .youtube ? .ai : .speech)
                        .textSelection(.enabled)
                }
                    .font(.caption)
            }
            if let description = item.description {
                DisclosureGroup("What was heard") {
                    Text(description).font(.subheadline).authored(.ai).textSelection(.enabled)
                }
                    .font(.caption)
            }
        }
        .onDisappear { stop() }
    }

    private func toggle() {
        if let player {
            if playing { player.pause() } else { player.play() }
            playing.toggle()
            return
        }
        loading = true
        Task {
            defer { loading = false }
            guard let made = await model.journalPlayer(item) else { failed = true; return }
            try? AVAudioSession.sharedInstance().setCategory(.playback)
            try? AVAudioSession.sharedInstance().setActive(true)
            observer = made.addPeriodicTimeObserver(forInterval: CMTime(seconds: 0.25, preferredTimescale: 600),
                                                    queue: .main) { time in
                MainActor.assumeIsolated {
                    elapsed = time.seconds
                    if let length = made.currentItem?.duration.seconds, length.isFinite { duration = length }
                    if duration > 0, elapsed >= duration - 0.05 { playing = false; made.seek(to: .zero); elapsed = 0 }
                }
            }
            player = made
            made.play()
            playing = true
            failed = false
        }
    }

    private func stop() {
        player?.pause()
        if let observer { player?.removeTimeObserver(observer) }
        observer = nil
        player = nil
        playing = false
    }

    private func clock(_ seconds: Double) -> String {
        guard seconds.isFinite else { return "0:00" }
        let total = Int(seconds)
        return String(format: "%d:%02d", total / 60, total % 60)
    }
}

// MARK: Video

/// A video's poster, opened full screen on a tap rather than played inline:
/// an entry can carry several, as on the web. A watched YouTube video plays
/// the server's archived copy and links to where it came from.
/// A web page shared into the entry, printed to PDF by the archiving browser
/// (the extension's archive tab). Archived, it opens in PDFKit like any other
/// downloaded PDF; refused, it keeps the link and offers Retry, which is the
/// fix for a login wall once the site has been signed in to on that browser.
private struct WebPageCard: View {
    @ObservedObject var model: CaptureModel
    let item: JournalAttachmentItem
    @State private var retrying = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            switch item.pageState {
            case .waiting:
                Label("Waiting for the browser to archive this page…", systemImage: "hourglass")
                    .font(.caption).foregroundStyle(.secondary)
            case .needsLogin, .failed:
                HStack {
                    Label(item.pageState == .needsLogin ? "Needs login — not archived" : "Could not archive this page.",
                          systemImage: item.pageState == .needsLogin ? "lock" : "exclamationmark.triangle")
                        .font(.caption).foregroundStyle(.orange)
                    Spacer()
                    Button(retrying ? "Retrying…" : "Retry") {
                        retrying = true
                        Task { _ = await model.retryLink(item); retrying = false }
                    }
                    .font(.caption).disabled(retrying)
                    .accessibilityIdentifier("journal-webpage-retry")
                }
            default:
                NavigationLink {
                    DownloadedMediaView(model: model, collection: "journal_attachments", id: item.id,
                                        mime: "application/pdf", title: item.name.isEmpty ? "Web page" : item.name)
                } label: {
                    RemoteThumbnail(model: model, item: item, poster: true, height: 180)
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("Read \(item.name.isEmpty ? "web page" : item.name)")
                .accessibilityIdentifier("journal-webpage")
            }
            if !item.name.isEmpty, item.name != item.sourceURL {
                Text(item.name).font(.subheadline).lineLimit(2)
            }
            if let source = item.sourceURL, let url = URL(string: source) {
                Link(item.sourceHost ?? source, destination: url).font(.caption).lineLimit(1)
            }
            if let transcript = item.transcript {
                DisclosureGroup("Page text") { Text(transcript).font(.subheadline).textSelection(.enabled) }
                    .font(.caption)
            }
        }
    }
}

private struct VideoCard: View {
    @ObservedObject var model: CaptureModel
    let item: JournalAttachmentItem
    var entryDate: Date? = nil
    @State private var player: AVPlayer?
    @State private var opening = false
    @State private var failed = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            switch item.importStatus {
            case "importing":
                Label("Downloading the video…", systemImage: "hourglass").font(.caption).foregroundStyle(.secondary)
            case "error":
                Label("Could not download this video.", systemImage: "exclamationmark.triangle")
                    .font(.caption).foregroundStyle(.orange)
            default:
                Button(action: open) {
                    ZStack {
                        // An uploaded video has a poster once ffmpeg has read
                        // one off it; a YouTube video always does.
                        if item.media == .youtube || item.hasThumb {
                            RemoteThumbnail(model: model, item: item, poster: true, height: 180)
                        } else {
                            Color.black.frame(height: 180).clipShape(RoundedRectangle(cornerRadius: 8))
                        }
                        Image(systemName: opening ? "hourglass" : "play.fill")
                            .font(.title2).foregroundStyle(.white)
                            .padding(14).background(.black.opacity(0.6), in: Circle())
                    }
                    .frame(maxWidth: .infinity)
                    .overlay(alignment: .bottomTrailing) {
                        if item.media == .video, let seconds = item.durationSeconds, seconds > 0 {
                            Text(String(format: "%d:%02d", seconds / 60, seconds % 60))
                                .font(.caption2.monospacedDigit()).foregroundStyle(.white)
                                .padding(.horizontal, 6).padding(.vertical, 2)
                                .background(.black.opacity(0.6), in: Capsule()).padding(8)
                        }
                    }
                }
                .buttonStyle(.plain)
                .disabled(opening)
                .accessibilityLabel("Play \(item.name.isEmpty ? "video" : item.name)")
                .accessibilityValue(item.durationSeconds.map { String(format: "%d:%02d", $0 / 60, $0 % 60) } ?? "")
                .accessibilityIdentifier("journal-video")
                if failed {
                    Text("This video needs the server.").font(.caption).foregroundStyle(.orange)
                }
            }
            if !item.name.isEmpty { Text(item.name).font(.subheadline).lineLimit(2) }
            if let entryDate, let taken = item.takenLabel(entryDate: entryDate) {
                Text(taken).font(.caption).foregroundStyle(.secondary)
            }
            if let source = item.sourceURL, let url = URL(string: source) {
                Link("Open on YouTube", destination: url).font(.caption)
            }
            // The one account of a video that may never be rewatched, so it is
            // shown open, as on the web.
            if item.media == .youtube, let description = item.description {
                Text(description).font(.subheadline).textSelection(.enabled)
            }
            if let transcript = item.transcript {
                DisclosureGroup("Transcript") {
                    // Speech-to-text of the user's own recording; a YouTube video's is not theirs.
                    Text(transcript).font(.subheadline).authored(item.media == .youtube ? .ai : .speech)
                        .textSelection(.enabled)
                }
                    .font(.caption)
            }
        }
        .fullScreenCover(isPresented: Binding(get: { player != nil }, set: { if !$0 { player?.pause(); player = nil } })) {
            if let player {
                VideoPlayer(player: player)
                    .ignoresSafeArea()
                    .overlay(alignment: .topLeading) {
                        Button("Done") { self.player?.pause(); self.player = nil }
                            .buttonStyle(.borderedProminent).padding()
                    }
                    .onAppear { player.play() }
            }
        }
    }

    private func open() {
        opening = true
        Task {
            defer { opening = false }
            try? AVAudioSession.sharedInstance().setCategory(.playback)
            player = await model.journalPlayer(item)
            failed = player == nil
        }
    }
}

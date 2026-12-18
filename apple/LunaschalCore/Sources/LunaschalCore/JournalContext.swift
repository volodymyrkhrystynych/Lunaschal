import Foundation

/// The server owns yesterday/backlog selection and permanent dismissal, shared
/// by every client. Captions and titles are previews, not user context.
public struct JournalContextPrompt: Decodable, Identifiable, Equatable {
    public let id: String
    public let title: String?
    public let createdAt: String?
    public let attachments: [Attachment]
    /// A screenshot run's calendar event: the context screen offers its
    /// categories for confirming. Nil for every other entry.
    public let calendarEvent: LinkedEvent?

    public struct LinkedEvent: Decodable, Equatable {
        public let id: String
        public let categoryTags: [String]
    }

    public struct Attachment: Decodable, Equatable {
        public let id: String
        public let kind: String
        public let name: String
        public let mime: String?
        public let position: Int
        public let transcript: String?
        public let description: String?
    }

    public var displayTitle: String {
        let value = title?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return value.isEmpty ? "Untitled media entry" : value
    }

    public var media: [JournalAttachmentItem] {
        attachments.map {
            JournalAttachmentItem(id: $0.id, entryID: id, kind: $0.kind, name: $0.name,
                                  mime: $0.mime ?? "", position: $0.position,
                                  transcript: $0.transcript, description: $0.description)
        }.sorted { ($0.position, $0.id) < ($1.position, $1.id) }
    }
}

public enum JournalContextAction: String, Encodable { case save, dismiss }

public struct JournalContextResolution: Encodable {
    public let action: JournalContextAction
    public let content: String?
    /// The run's categories as the person confirmed them. Nil, or none
    /// ticked, leaves the event to the server's classifier, which reads the
    /// context — an empty list would instead stamp it as having no category.
    public let categories: [String]?

    public init(action: JournalContextAction, content: String? = nil, categories: [String]? = nil) {
        self.action = action
        self.content = action == .save ? content?.trimmingCharacters(in: .whitespacesAndNewlines) : nil
        let confirmed = action == .save ? categories.map(JournalContextCategories.confirmed) : nil
        self.categories = confirmed?.isEmpty == false ? confirmed : nil
    }
}

/// One page of everything waiting for context, from the Context feed's route.
public struct JournalContextBacklogPage: Decodable, Equatable {
    public let items: [JournalContextPrompt]
    /// The cursor for the next page; nil once there is none.
    public let next: String?

    public init(items: [JournalContextPrompt], next: String?) {
        self.items = items
        self.next = next
    }
}

public protocol JournalContextTransport {
    func journalContextPrompts() async throws -> [JournalContextPrompt]
    func resolveJournalContext(_ id: String, resolution: JournalContextResolution) async throws
    func journalContextBacklog(before: String?) async throws -> JournalContextBacklogPage
    func suggestJournalContextCategories(_ id: String, content: String) async throws -> [String]
}

public extension JournalContextTransport {
    /// A transport with no feed of its own answers with its daily batch.
    func journalContextBacklog(before: String?) async throws -> JournalContextBacklogPage {
        before == nil ? JournalContextBacklogPage(items: try await journalContextPrompts(), next: nil)
                      : JournalContextBacklogPage(items: [], next: nil)
    }
    func suggestJournalContextCategories(_ id: String, content: String) async throws -> [String] { [] }
}

/// The chips on a screenshot run's context card: what the model suggested
/// and what the person ticked, kept apart so a suggestion that arrives late
/// never undoes a tick.
public struct JournalContextCategories: Equatable {
    public private(set) var selected: [String]
    /// The person has ticked or unticked one; suggestions stop applying.
    public private(set) var touched = false
    /// The words the shown suggestion was made from.
    public private(set) var suggestedFor: String?

    public init(existing: [String] = []) {
        selected = Self.confirmed(existing)
    }

    public var isSuggested: Bool { suggestedFor != nil && !touched && !selected.isEmpty }

    public func contains(_ category: String) -> Bool { selected.contains(category) }

    /// Whether this tick is allowed: three at most, as the server keeps.
    public func canToggle(_ category: String) -> Bool { contains(category) || selected.count < 3 }

    public mutating func toggle(_ category: String) {
        guard CalendarCategory.all.contains(category), canToggle(category) else { return }
        touched = true
        if let at = selected.firstIndex(of: category) { selected.remove(at: at) } else { selected.append(category) }
    }

    /// Whether `content` is worth asking about: there are words, they are new,
    /// and nothing has been ticked by hand.
    public func wantsSuggestion(for content: String) -> Bool {
        let words = content.trimmingCharacters(in: .whitespacesAndNewlines)
        return !touched && !words.isEmpty && words != suggestedFor
    }

    public mutating func suggest(_ categories: [String], for content: String) {
        suggestedFor = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !touched else { return }
        selected = Self.confirmed(categories)
    }

    /// Whether the chips show a suggestion made from words that have changed
    /// since — untouched by hand, so they say nothing about the new words.
    public func isStale(for content: String) -> Bool {
        !touched && suggestedFor != nil
            && suggestedFor != content.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// What to save as confirmed with `content`. A stale suggestion is not
    /// confirmed: it would mark the run decided, and the classifier would
    /// never read what was actually written.
    public func toSave(for content: String) -> [String] {
        isStale(for: content) ? [] : selected
    }

    /// Valid, de-duplicated, capped at three, in the server's vocabulary.
    public static func confirmed(_ categories: [String]) -> [String] {
        var out: [String] = []
        for category in categories where CalendarCategory.all.contains(category) && !out.contains(category) {
            out.append(category)
        }
        return Array(out.prefix(3))
    }
}

/// The Context page's endless list: pages appended as the end scrolls into
/// view, answered cards removed for good — a page that was already on its way
/// cannot bring one back.
public struct JournalContextFeed: Equatable {
    public private(set) var items: [JournalContextPrompt] = []
    public private(set) var cursor: String?
    /// False until the first page, and again once a page says there is no next.
    public private(set) var hasMore = true
    private var removed: Set<String> = []

    public init() {}

    public var isEmpty: Bool { items.isEmpty }

    /// Starts over from the newest. What was answered stays answered.
    @discardableResult
    public mutating func reset(with page: JournalContextBacklogPage) -> Int {
        items = []
        cursor = nil
        hasMore = true
        return append(page)
    }

    /// Returns how many cards the page added: none means the next one has to
    /// be fetched without waiting for a scroll, which can no longer happen.
    @discardableResult
    public mutating func append(_ page: JournalContextBacklogPage) -> Int {
        let known = Set(items.map(\.id)).union(removed)
        let fresh = page.items.filter { !known.contains($0.id) }
        items += fresh
        cursor = page.next
        hasMore = page.next != nil
        return fresh.count
    }

    public mutating func remove(_ id: String) {
        removed.insert(id)
        items.removeAll { $0.id == id }
    }
}

extension JournalAPI: JournalContextTransport {
    /// The backlog, after today's waiting entries: the phone asks for today's
    /// (Daily lists them), which the web's Chat cards leave out.
    public func journalContextPrompts() async throws -> [JournalContextPrompt] {
        try JSONDecoder().decode([JournalContextPrompt].self,
            from: await postJSON("api/journal/context-prompts/prepare", ["includeToday": true]))
    }

    public func resolveJournalContext(_ id: String, resolution: JournalContextResolution) async throws {
        _ = try await postJSON("api/journal/\(try Self.pathID(id))/context-prompt", resolution)
    }

    public func journalContextBacklog(before: String?) async throws -> JournalContextBacklogPage {
        try JSONDecoder().decode(JournalContextBacklogPage.self,
            from: await get("api/journal/context-prompts/backlog", before.map { ["before": $0] } ?? [:]))
    }

    public func suggestJournalContextCategories(_ id: String, content: String) async throws -> [String] {
        struct Answer: Decodable { let categories: [String] }
        return try JSONDecoder().decode(Answer.self, from: await postJSON(
            "api/journal/\(try Self.pathID(id))/context-prompt/suggest-categories", ["content": content])).categories
    }
}

/// Today's half of the context prompts: what the Daily page lists and counts
/// in its badge, while the day is still remembered. The server's list covers
/// what has uploaded; a capture still on this device is judged here, so a
/// photo taken offline asks for its words at once rather than after a sync.
public enum JournalContextToday {
    /// The server lists one of today's entries only once it has sat this long
    /// (`TODAY_SETTLE_SECONDS` in `backend/journal/context_prompts.py`), so a
    /// capture this device has just uploaded is still listed from its own
    /// judgement until then, rather than vanishing for two minutes.
    public static let settleSeconds: TimeInterval = 120

    public enum Item: Identifiable, Equatable {
        /// On the server, answerable now.
        case prompt(JournalContextPrompt)
        /// Still on this device, or just uploaded and not yet listed by the
        /// server; answerable once the server lists it.
        case local(Capture)

        public var id: String {
            switch self {
            case .prompt(let prompt): return prompt.id
            case .local(let capture): return capture.targetID
            }
        }

        /// Uploaded, waiting only for the server to list it: worth asking again.
        public var awaitingServer: Bool {
            if case .local(let capture) = self { return capture.state == .synced }
            return false
        }

        public var createdAt: Date? {
            switch self {
            case .prompt(let prompt): return JournalTimestamp.parse(prompt.createdAt)
            case .local(let capture): return capture.createdAt
            }
        }

        public var photoCount: Int {
            switch self {
            case .prompt(let prompt): return prompt.attachments.filter { $0.kind == "image" }.count
            case .local(let capture): return capture.files.filter(\.isImage).count
            }
        }

        public var clipCount: Int {
            switch self {
            case .prompt(let prompt): return prompt.attachments.filter { $0.kind == "audio" }.count
            case .local(let capture):
                return capture.clips.count + capture.files.filter(JournalContextToday.isAudio).count
                    + (capture.mode == .record ? 1 : 0)
            }
        }
    }

    /// Whether a capture not yet on the server will arrive as an entry with
    /// nothing but photos and wordless clips — the server's eligibility rule
    /// (`backend/journal/context_prompts.py`), judged before upload. A
    /// Transcribe clip is words on the way, so it never counts; if it turns out
    /// silent, the server lists the entry once the transcript is in.
    public static func needsContext(_ capture: Capture) -> Bool {
        (capture.state == .pending || capture.state == .failed) && isWordless(capture)
    }

    /// Just uploaded, wordless, and still inside the server's settle time.
    static func awaitingServer(_ capture: Capture, now: Date) -> Bool {
        capture.state == .synced && now.timeIntervalSince(capture.createdAt) < settleSeconds && isWordless(capture)
    }

    static func isWordless(_ capture: Capture) -> Bool {
        // A Capture-tab Save may yet be filed as a meal or a purchase; the
        // server lists it once it has stayed a journal entry.
        guard capture.kind == .journal, capture.entryID == nil, !capture.asTodo, !capture.autoFile,
              capture.mode != .transcribe,
              capture.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              capture.links.isEmpty,
              capture.clips.allSatisfy({ !$0.transcribe }),
              capture.files.allSatisfy({ $0.isImage || isAudio($0) }) else { return false }
        return !capture.files.isEmpty || !capture.clips.isEmpty || capture.mode == .record
    }

    /// Today's waiting entries, newest first. A server prompt for an entry this
    /// device still holds unsent defers to the device's verdict: the server
    /// may have its photo but not yet the words that go with it.
    public static func items(prompts: [JournalContextPrompt], captures: [Capture], day: String,
                             now: Date = Date(), calendar: Calendar = .current) -> [Item] {
        let unsent = Dictionary(captures.filter { $0.entryID == nil && $0.state != .synced }.map { ($0.id, $0) },
                                uniquingKeysWith: { first, _ in first })
        let served = prompts.filter { prompt in
            guard let at = JournalTimestamp.parse(prompt.createdAt), DayKey.of(at, calendar: calendar) == day
            else { return false }
            return unsent[prompt.id].map(needsContext) ?? true
        }
        let ids = Set(served.map(\.id))
        let local = captures.filter {
            (needsContext($0) || awaitingServer($0, now: now)) && !ids.contains($0.id)
                && DayKey.of($0.createdAt, calendar: calendar) == day
        }
        return (served.map(Item.prompt) + local.map(Item.local))
            .sorted { ($0.createdAt ?? .distantPast, $0.id) > ($1.createdAt ?? .distantPast, $1.id) }
    }

    static func isAudio(_ file: CaptureFile) -> Bool { file.contentType?.hasPrefix("audio/") == true }
}

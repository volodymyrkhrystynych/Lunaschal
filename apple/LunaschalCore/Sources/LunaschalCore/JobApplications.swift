import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// Applications — a posting you queued, its tailored resume, and whether it
/// has been sent — as `/api/jobs/applications` returns them, plus the two
/// judgements the phone makes about them on its own: which list each one
/// belongs in, and which words in a reworded bullet are new claims.
public struct JobApplication: Codable, Equatable, Identifiable {
    public var id: String
    public var jobID: String
    /// The server's status word: draft, ready, submitted, acknowledged,
    /// interview, offer, rejected, withdrawn, ghosted. Kept as a string so a
    /// status added later reads as "other" rather than failing the list.
    public var status: String
    public var title: String
    public var company: String
    public var location: String
    public var jobURL: String
    /// When the resume finished — what "ready for N days" counts from.
    public var readyAt: String?
    public var appliedAt: String?
    /// Queued from the feed and still waiting for the resume worker.
    public var queuedAt: String?
    /// Why the worker gave up on it; it is not retried until re-queued.
    public var queueError: String?
    public var archived: Bool
    public var createdAt: String?

    enum CodingKeys: String, CodingKey {
        case id, jobID = "jobId", status, title, company, location, jobURL = "jobUrl", readyAt, appliedAt,
             queuedAt, queueError, archived, createdAt
    }

    public init(id: String, jobID: String = "", status: String, title: String, company: String = "",
                location: String = "", jobURL: String = "", readyAt: String? = nil, appliedAt: String? = nil,
                queuedAt: String? = nil, queueError: String? = nil, archived: Bool = false, createdAt: String? = nil) {
        self.id = id; self.jobID = jobID; self.status = status; self.title = title; self.company = company
        self.location = location; self.jobURL = jobURL; self.readyAt = readyAt; self.appliedAt = appliedAt
        self.queuedAt = queuedAt; self.queueError = queueError; self.archived = archived; self.createdAt = createdAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        jobID = c.text(.jobID); status = c.text(.status); title = c.text(.title); company = c.text(.company)
        location = c.text(.location); jobURL = c.text(.jobURL)
        readyAt = c.optionalText(.readyAt); appliedAt = c.optionalText(.appliedAt)
        queuedAt = c.optionalText(.queuedAt); queueError = c.optionalText(.queueError)
        createdAt = c.optionalText(.createdAt)
        archived = c.flag(.archived)
    }

    public var readyDate: Date? { readyAt.flatMap(JobProfile.parseDate) }
    public var appliedDate: Date? { appliedAt.flatMap(JobProfile.parseDate) }
}

/// One application with its resumes, as `GET /applications/<id>` returns it.
/// Filesystem paths the server includes are deliberately not decoded; only
/// whether a PDF exists is kept.
public struct JobApplicationDetail: Codable, Equatable {
    public var application: JobApplication
    public var steer: String
    public var coverLetter: String
    public var coverLetterRequired: Bool
    public var resumes: [ResumeVersion]

    enum CodingKeys: String, CodingKey { case steer, coverLetter, coverLetterRequired, resumes }

    public init(application: JobApplication, steer: String = "", coverLetter: String = "",
                coverLetterRequired: Bool = false, resumes: [ResumeVersion] = []) {
        self.application = application; self.steer = steer; self.coverLetter = coverLetter
        self.coverLetterRequired = coverLetterRequired; self.resumes = resumes
    }

    public init(from decoder: Decoder) throws {
        application = try JobApplication(from: decoder)
        let c = try decoder.container(keyedBy: CodingKeys.self)
        steer = c.text(.steer); coverLetter = c.text(.coverLetter)
        coverLetterRequired = c.flag(.coverLetterRequired)
        resumes = (try? c.decodeIfPresent([ResumeVersion].self, forKey: .resumes)) ?? []
    }

    public func encode(to encoder: Encoder) throws {
        try application.encode(to: encoder)
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(steer, forKey: .steer)
        try c.encode(coverLetter, forKey: .coverLetter)
        try c.encode(coverLetterRequired, forKey: .coverLetterRequired)
        try c.encode(resumes, forKey: .resumes)
    }

    /// The newest resume, which is the one that gets sent.
    public var latest: ResumeVersion? { resumes.first }

    /// Once sent, the resume is the record of what the employer received and
    /// the server refuses edits (409); the screen says so instead of offering them.
    public var isSent: Bool { application.appliedAt != nil }
}

public struct ResumeVersion: Codable, Equatable, Identifiable {
    public var id: String
    public var label: String
    public var content: TailoredContent
    public var hasPDF: Bool
    public var purged: Bool
    public var issues: [String]
    public var createdAt: String?

    enum CodingKeys: String, CodingKey { case id, label, content, hasPDF, pdfPath, purged, purgedAt, issues, review, createdAt }
    struct Review: Decodable { var issues: [String]? }

    public init(id: String, label: String = "", content: TailoredContent, hasPDF: Bool = true,
                purged: Bool = false, issues: [String] = [], createdAt: String? = nil) {
        self.id = id; self.label = label; self.content = content; self.hasPDF = hasPDF
        self.purged = purged; self.issues = issues; self.createdAt = createdAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        label = c.text(.label)
        content = (try? c.decodeIfPresent(TailoredContent.self, forKey: .content)) ?? TailoredContent()
        // The server sends a path; the phone keeps only whether there is one.
        // The cached copy (which never has the path) carries the flag itself.
        hasPDF = c.bool(.hasPDF) ?? (c.optionalText(.pdfPath) != nil)
        purged = c.bool(.purged) ?? (c.optionalText(.purgedAt) != nil)
        if let cached = (try? c.decodeIfPresent([String].self, forKey: .issues)) ?? nil { issues = cached }
        else { issues = ((try? c.decodeIfPresent(Review.self, forKey: .review)) ?? nil)?.issues ?? [] }
        createdAt = c.optionalText(.createdAt)
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        try c.encode(label, forKey: .label)
        try c.encode(content, forKey: .content)
        try c.encode(hasPDF, forKey: .hasPDF)
        try c.encode(purged, forKey: .purged)
        try c.encode(issues, forKey: .issues)
        try c.encodeIfPresent(createdAt, forKey: .createdAt)
    }
}

/// What the model produced for one posting, and what it started from.
public struct TailoredContent: Codable, Equatable {
    public var summary: String
    public var selectedBullets: [TailoredBullet]
    public var emphasis: [String]
    public var matched: [String]
    public var missing: [String]
    /// The reviewer pass's notes on the first draft.
    public var draftReview: [String]

    enum CodingKeys: String, CodingKey { case summary, selectedBullets, emphasis, keywords, draftReview }
    struct Keywords: Codable { var matched: [String]?; var missing: [String]? }

    public init(summary: String = "", selectedBullets: [TailoredBullet] = [], emphasis: [String] = [],
                matched: [String] = [], missing: [String] = [], draftReview: [String] = []) {
        self.summary = summary; self.selectedBullets = selectedBullets; self.emphasis = emphasis
        self.matched = matched; self.missing = missing; self.draftReview = draftReview
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        summary = c.text(.summary)
        selectedBullets = (try? c.decodeIfPresent([TailoredBullet].self, forKey: .selectedBullets)) ?? []
        emphasis = (try? c.decodeIfPresent([String].self, forKey: .emphasis)) ?? []
        let keywords = (try? c.decodeIfPresent(Keywords.self, forKey: .keywords)) ?? nil
        matched = keywords?.matched ?? []
        missing = keywords?.missing ?? []
        draftReview = (try? c.decodeIfPresent([String].self, forKey: .draftReview)) ?? []
    }

    public func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(summary, forKey: .summary)
        try c.encode(selectedBullets, forKey: .selectedBullets)
        try c.encode(emphasis, forKey: .emphasis)
        try c.encode(Keywords(matched: matched, missing: missing), forKey: .keywords)
        try c.encode(draftReview, forKey: .draftReview)
    }

    /// The bullets whose wording the model changed, in resume order.
    public var reworded: [TailoredBullet] { selectedBullets.filter(\.rewritten) }
}

public struct TailoredBullet: Codable, Equatable, Identifiable {
    public var bulletID: String
    public var company: String
    public var roleTitle: String
    /// Your own wording, from the profile.
    public var original: String
    /// What goes on the resume.
    public var text: String
    public var rewritten: Bool

    public var id: String { bulletID }

    enum CodingKeys: String, CodingKey { case bulletID = "bulletId", company, roleTitle, original, text, rewritten }

    public init(bulletID: String, company: String = "", roleTitle: String = "", original: String, text: String,
                rewritten: Bool? = nil) {
        self.bulletID = bulletID; self.company = company; self.roleTitle = roleTitle
        self.original = original; self.text = text; self.rewritten = rewritten ?? (text != original)
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        bulletID = c.text(.bulletID); company = c.text(.company); roleTitle = c.text(.roleTitle)
        original = c.text(.original); text = c.text(.text)
        rewritten = c.bool(.rewritten) ?? (text != original)
    }

    /// Words in the rewrite that your original never said — see `NewClaims`.
    public var newClaims: [String] { rewritten ? NewClaims.added(original: original, rewritten: text) : [] }
}

// MARK: Which list an application belongs in

public enum ApplicationGroups {
    /// Statuses that mean it went out and is still alive.
    static let sentStatuses: Set<String> = ["submitted", "acknowledged", "interview", "offer"]

    /// Ready to send (newest first), still being built, and sent. Archived
    /// and closed (rejected, withdrawn, ghosted) applications are left to the
    /// web's Archive: this screen is for what still needs doing.
    public static func split(_ applications: [JobApplication])
        -> (ready: [JobApplication], building: [JobApplication], sent: [JobApplication]) {
        let live = applications.filter { !$0.archived }
        let ready = live.filter { $0.status == "ready" }
            .sorted { ($0.readyDate ?? .distantPast) > ($1.readyDate ?? .distantPast) }
        let building = live.filter { $0.status == "draft" }
        let sent = live.filter { sentStatuses.contains($0.status) }
            .sorted { ($0.appliedDate ?? .distantPast) > ($1.appliedDate ?? .distantPast) }
        return (ready, building, sent)
    }
}

// MARK: New claims in a rewrite

/// The deterministic check behind "check the flagged ones" — not a model.
///
/// Tailoring may reword one of your accomplishments but is told never to add
/// scope, numbers or technologies; nothing in code enforces that. This finds
/// what would most likely be such an addition: a number, a capitalised or
/// symbol-bearing term (a product or technology name), or one of the verbs
/// that quietly inflate a role — whenever it appears in the rewrite and not
/// in your original. It over-flags rather than under-flags: a false flag
/// costs a glance, a missed one goes out under your name.
public enum NewClaims {
    /// Verbs that turn "helped with" into ownership.
    static let scopeVerbs: Set<String> = [
        "led", "lead", "leading", "owned", "own", "owning", "managed", "manage", "managing", "headed",
        "directed", "spearheaded", "architected", "founded", "drove", "launched", "mentored", "supervised",
    ]

    public static func added(original: String, rewritten: String) -> [String] {
        let before = tokens(original)
        // Whole words only: a substring test let "Led" through because the
        // original said "handled", and "own" because it said "known".
        let known = Set(before.map { $0.lowercased() })
        var seen = Set<String>()
        var out: [String] = []
        for (index, token) in tokens(rewritten).enumerated() {
            let lower = token.lowercased()
            guard notable(token, isFirst: index == 0), !known.contains(lower),
                  seen.insert(lower).inserted else { continue }
            out.append(token)
        }
        return out
    }

    /// Words with the punctuation around them removed, keeping what belongs
    /// to a name: C++, C#, Node.js, CI/CD, 40%, $2M.
    static func tokens(_ text: String) -> [String] {
        text.split(whereSeparator: { $0.isWhitespace }).compactMap { raw in
            var word = Substring(raw)
            while let first = word.first, !(first.isLetter || first.isNumber || first == "$") { word = word.dropFirst() }
            while let last = word.last, !(last.isLetter || last.isNumber || "+#%".contains(last)) { word = word.dropLast() }
            return word.isEmpty ? nil : String(word)
        }
    }

    static func notable(_ token: String, isFirst: Bool) -> Bool {
        if token.contains(where: \.isNumber) { return true }
        if scopeVerbs.contains(token.lowercased()) { return true }
        if token.contains(where: { "+#./".contains($0) }) { return true }
        // A capital anywhere but the start of the sentence: a product or a
        // technology. The first word is capitalised by grammar, not meaning.
        let capitals = token.filter(\.isUppercase).count
        if capitals > 1 { return true }
        if capitals == 1, !isFirst, token.first?.isUppercase == true { return true }
        return false
    }
}

// MARK: The Answer Kit

/// One form question answered, and where the answer came from.
public struct KitAnswer: Codable, Equatable, Identifiable {
    public var label: String
    public var answer: String
    /// profile and bank cost no model call; generated was written for this
    /// job; unanswered needs you.
    public var source: String

    public var id: String { label }

    public init(label: String, answer: String, source: String) {
        self.label = label; self.answer = answer; self.source = source
    }
}

public enum AnswerKit {
    /// The form's questions, one per line, with list markers stripped —
    /// the web's `parseQuestionList`, so a paste works the same on both.
    public static func questions(_ text: String) -> [String] {
        text.split(separator: "\n", omittingEmptySubsequences: false).compactMap { line in
            var trimmed = line.drop(while: { $0.isWhitespace })
            if let first = trimmed.first, "-*•".contains(first) {
                trimmed = trimmed.dropFirst()
            } else {
                let digits = trimmed.prefix(while: \.isNumber)
                if !digits.isEmpty, let marker = trimmed.dropFirst(digits.count).first, ".)".contains(marker) {
                    trimmed = trimmed.dropFirst(digits.count + 1)
                }
            }
            let label = trimmed.trimmingCharacters(in: .whitespaces)
            return label.count > 1 ? label : nil
        }
    }

    public static func sourceLabel(_ source: String) -> String {
        switch source {
        case "profile": return "From your profile"
        case "bank": return "Saved answer"
        case "generated": return "Written for this job"
        default: return "Needs you"
        }
    }
}

// MARK: The last copies, for offline reading

extension JobStore {
    private var applicationsFile: URL { root.appendingPathComponent("applications.json") }
    private func detailFile(_ id: String) -> URL { root.appendingPathComponent("application-\(id).json") }

    public func cachedApplications() -> [JobApplication] {
        guard let data = try? Data(contentsOf: applicationsFile) else { return [] }
        return (try? JSONDecoder().decode([JobApplication].self, from: data)) ?? []
    }

    public func saveApplications(_ applications: [JobApplication]) throws {
        try JSONEncoder().encode(applications).write(to: applicationsFile, options: .atomic)
    }

    public func cachedApplication(_ id: String) -> JobApplicationDetail? {
        guard (try? JournalAPI.pathID(id)) != nil, let data = try? Data(contentsOf: detailFile(id)) else { return nil }
        return try? JSONDecoder().decode(JobApplicationDetail.self, from: data)
    }

    public func saveApplication(_ detail: JobApplicationDetail) throws {
        _ = try JournalAPI.pathID(detail.application.id)
        try JSONEncoder().encode(detail).write(to: detailFile(detail.application.id), options: .atomic)
    }
}

// MARK: The /api/jobs/applications routes

extension JournalAPI {
    public func jobApplications() async throws -> [JobApplication] {
        try JSONDecoder().decode([JobApplication].self, from: await get("api/jobs/applications", [:]))
    }

    public func jobApplication(_ id: String) async throws -> JobApplicationDetail {
        try JSONDecoder().decode(JobApplicationDetail.self,
                                 from: await get("api/jobs/applications/\(try Self.pathID(id))", [:]))
    }

    /// Your corrections to a resume; the server re-renders it in place. A
    /// bullet left out of `bullets` is removed from the resume.
    public func editResume(_ versionID: String, summary: String,
                           bullets: [(id: String, text: String)]) async throws -> TailoredContent {
        struct Body: Encodable { let summary: String; let bullets: [Item] }
        struct Item: Encodable { let bulletId: String; let text: String }
        struct Reply: Decodable { let content: TailoredContent }
        var req = request("api/jobs/resumes/\(try Self.pathID(versionID))", method: "PATCH")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(Body(summary: summary,
                                                     bullets: bullets.map { Item(bulletId: $0.id, text: $0.text) }))
        let (data, response) = try await session.data(for: req)
        try checkChat(data, response)
        return try JSONDecoder().decode(Reply.self, from: data).content
    }

    /// Mark it sent: starts the retention clock and locks the resume.
    public func submitApplication(_ id: String) async throws {
        _ = try await chatJSON("api/jobs/applications/\(try Self.pathID(id))/submit", [String: String]())
    }

    public func answerKit(_ applicationID: String, questions: [String]) async throws -> [KitAnswer] {
        struct Body: Encodable { let questions: [Question] }
        struct Question: Encodable { let label: String }
        struct Reply: Decodable { let answers: [KitAnswer] }
        return try JSONDecoder().decode(Reply.self, from: await chatJSON(
            "api/jobs/applications/\(try Self.pathID(applicationID))/answers",
            Body(questions: questions.map(Question.init(label:))))).answers
    }

    /// Downloads the resume PDF into `directory`, under the name the server
    /// gives it ("Your Name Resume.pdf") — the name an employer sees once a
    /// job site's upload button has picked it from Files.
    public func downloadResumePDF(_ versionID: String, into directory: URL) async throws -> URL {
        var req = request("api/jobs/resumes/\(try Self.pathID(versionID))/download.pdf")
        req.setValue("application/pdf", forHTTPHeaderField: "Accept")
        let (file, response) = try await session.download(for: req)
        defer { try? FileManager.default.removeItem(at: file) }
        try check(Data(), response)
        let name = ResumeFile.name(suggested: response.suggestedFilename)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let destination = directory.appendingPathComponent(name)
        if FileManager.default.fileExists(atPath: destination.path) { try FileManager.default.removeItem(at: destination) }
        try FileManager.default.moveItem(at: file, to: destination)
        return destination
    }
}

public enum ResumeFile {
    /// The server's filename, reduced to something safe to write; "Resume.pdf"
    /// when it sent none.
    public static func name(suggested: String?) -> String {
        let allowed = CharacterSet.alphanumerics.union(CharacterSet(charactersIn: " ._-'"))
        let cleaned = String((suggested ?? "").unicodeScalars.filter { allowed.contains($0) })
            .trimmingCharacters(in: CharacterSet(charactersIn: " ."))
        guard !cleaned.isEmpty else { return "Resume.pdf" }
        return cleaned.lowercased().hasSuffix(".pdf") ? cleaned : cleaned + ".pdf"
    }
}

private extension KeyedDecodingContainer {
    func text(_ key: Key) -> String { ((try? decodeIfPresent(String.self, forKey: key)) ?? nil) ?? "" }
    func optionalText(_ key: Key) -> String? {
        guard let value = (try? decodeIfPresent(String.self, forKey: key)) ?? nil, !value.isEmpty else { return nil }
        return value
    }
    /// A boolean that SQLite may hand back as 0/1; nil when absent or null.
    func bool(_ key: Key) -> Bool? {
        if let value = (try? decodeIfPresent(Bool.self, forKey: key)) ?? nil { return value }
        if let value = (try? decodeIfPresent(Int.self, forKey: key)) ?? nil { return value != 0 }
        return nil
    }
    func flag(_ key: Key) -> Bool { bool(key) ?? false }
}

import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// The jobs master profile — what every tailored resume is built from — as
/// `GET /api/jobs/profile` returns it, and the rule for when the phone reminds
/// you it has gone a month without an edit.
///
/// Edits go straight to the server rather than through an outbox: the profile
/// is one shared document the desktop edits too, and a queued phone edit
/// replayed hours later would silently undo whatever was typed there since.
public struct JobProfile: Codable, Equatable {
    public var contact: Contact
    public var roles: [Role]
    public var skills: [Skill]
    public var education: [Education]
    public var answers: [SavedAnswer]

    enum CodingKeys: String, CodingKey {
        case contact = "profile", roles, skills, education, answers
    }

    public init(contact: Contact = Contact(), roles: [Role] = [], skills: [Skill] = [],
                education: [Education] = [], answers: [SavedAnswer] = []) {
        self.contact = contact; self.roles = roles; self.skills = skills
        self.education = education; self.answers = answers
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        contact = try c.decodeIfPresent(Contact.self, forKey: .contact) ?? Contact()
        roles = try c.decodeIfPresent([Role].self, forKey: .roles) ?? []
        skills = try c.decodeIfPresent([Skill].self, forKey: .skills) ?? []
        education = try c.decodeIfPresent([Education].self, forKey: .education) ?? []
        answers = try c.decodeIfPresent([SavedAnswer].self, forKey: .answers) ?? []
    }

    /// When the resume half of the profile last changed; nil if never.
    public var editedAt: Date? { contact.editedAt.flatMap(JobProfile.parseDate) }

    /// True when there is nothing to tailor from — no role has a bullet.
    public var isEmpty: Bool { roles.allSatisfy { $0.bullets.isEmpty } }

    static func parseDate(_ iso: String) -> Date? {
        let plain = ISO8601DateFormatter()
        if let date = plain.date(from: iso) { return date }
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return fractional.date(from: iso)
    }

    /// The contact block and the standard answers, one row on the server.
    /// Feed preferences live on the same row but are not part of this: they
    /// filter the feed rather than describe the person, and stay on the web.
    public struct Contact: Codable, Equatable {
        public var fullName = ""
        public var email = ""
        public var phone = ""
        public var location = ""
        public var streetAddress = ""
        public var city = ""
        public var region = ""
        public var postalCode = ""
        public var country = ""
        public var headline = ""
        public var summary = ""
        public var links: [Link] = []
        public var workAuthorization = ""
        public var salaryExpectation = ""
        public var noticePeriod = ""
        public var availabilityDate = ""
        public var relocationWillingness = ""
        public var securityClearance = ""
        public var eeoAnswers = ""
        public var editedAt: String?

        public init() {}

        enum CodingKeys: String, CodingKey {
            case fullName, email, phone, location, streetAddress, city, region, postalCode, country,
                 headline, summary, links, workAuthorization,
                 salaryExpectation, noticePeriod, availabilityDate, relocationWillingness,
                 securityClearance, eeoAnswers, editedAt
        }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            fullName = c.text(.fullName); email = c.text(.email); phone = c.text(.phone)
            location = c.text(.location); headline = c.text(.headline); summary = c.text(.summary)
            streetAddress = c.text(.streetAddress); city = c.text(.city); region = c.text(.region)
            postalCode = c.text(.postalCode); country = c.text(.country)
            links = (try? c.decodeIfPresent([Link].self, forKey: .links)) ?? []
            workAuthorization = c.text(.workAuthorization)
            salaryExpectation = c.text(.salaryExpectation)
            noticePeriod = c.text(.noticePeriod)
            availabilityDate = c.text(.availabilityDate)
            relocationWillingness = c.text(.relocationWillingness)
            securityClearance = c.text(.securityClearance)
            eeoAnswers = c.text(.eeoAnswers)
            editedAt = (try? c.decodeIfPresent(String.self, forKey: .editedAt)) ?? nil
        }

        /// The fields this screen edits, in the PATCH body's names. Only what
        /// differs from `original` is sent, so saving the contact block can
        /// never overwrite a field the desktop changed in the meantime.
        public func changes(from original: Contact) -> [String: Any] {
            var out: [String: Any] = [:]
            let pairs: [(String, KeyPath<Contact, String>)] = [
                ("fullName", \.fullName), ("email", \.email), ("phone", \.phone),
                ("location", \.location), ("headline", \.headline), ("summary", \.summary),
                ("streetAddress", \.streetAddress), ("city", \.city), ("region", \.region),
                ("postalCode", \.postalCode), ("country", \.country),
                ("workAuthorization", \.workAuthorization), ("salaryExpectation", \.salaryExpectation),
                ("noticePeriod", \.noticePeriod), ("availabilityDate", \.availabilityDate),
                ("relocationWillingness", \.relocationWillingness),
                ("securityClearance", \.securityClearance), ("eeoAnswers", \.eeoAnswers),
            ]
            for (key, path) in pairs where self[keyPath: path] != original[keyPath: path] {
                out[key] = self[keyPath: path]
            }
            if links != original.links {
                out["links"] = links.map { ["label": $0.label, "url": $0.url] }
            }
            return out
        }
    }

    /// A profile link. Older rows store a bare URL string instead of an
    /// object, so both are read; it is always written back as an object.
    public struct Link: Codable, Equatable, Hashable {
        public var label: String
        public var url: String

        public init(label: String, url: String) { self.label = label; self.url = url }

        enum CodingKeys: String, CodingKey { case label, url }

        public init(from decoder: Decoder) throws {
            if let bare = try? decoder.singleValueContainer().decode(String.self) {
                url = bare
                label = URL(string: bare)?.host?.replacingOccurrences(of: "www.", with: "") ?? bare
                return
            }
            let c = try decoder.container(keyedBy: CodingKeys.self)
            url = c.text(.url)
            label = c.text(.label)
        }
    }

    public struct Role: Codable, Equatable, Identifiable {
        public var id: String
        public var company = ""
        public var title = ""
        public var location = ""
        public var startLabel = ""
        public var endLabel = ""
        public var ord = 0
        public var bullets: [Bullet] = []

        public init(id: String, company: String = "", title: String = "", location: String = "",
                    startLabel: String = "", endLabel: String = "", ord: Int = 0, bullets: [Bullet] = []) {
            self.id = id; self.company = company; self.title = title; self.location = location
            self.startLabel = startLabel; self.endLabel = endLabel; self.ord = ord; self.bullets = bullets
        }

        enum CodingKeys: String, CodingKey { case id, company, title, location, startLabel, endLabel, ord, bullets }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            company = c.text(.company); title = c.text(.title); location = c.text(.location)
            startLabel = c.text(.startLabel); endLabel = c.text(.endLabel)
            ord = c.number(.ord)
            bullets = (try? c.decodeIfPresent([Bullet].self, forKey: .bullets)) ?? []
        }

        /// "2021 – Present", or whichever half exists.
        public var dates: String {
            [startLabel, endLabel].filter { !$0.isEmpty }.joined(separator: " – ")
        }

        public func changes(from original: Role) -> [String: Any] {
            var out: [String: Any] = [:]
            let pairs: [(String, KeyPath<Role, String>)] = [
                ("company", \.company), ("title", \.title), ("location", \.location),
                ("startLabel", \.startLabel), ("endLabel", \.endLabel),
            ]
            for (key, path) in pairs where self[keyPath: path] != original[keyPath: path] {
                out[key] = self[keyPath: path]
            }
            return out
        }
    }

    public struct Bullet: Codable, Equatable, Identifiable {
        public var id: String
        public var roleId: String
        public var text: String
        public var ord: Int

        public init(id: String, roleId: String, text: String, ord: Int = 0) {
            self.id = id; self.roleId = roleId; self.text = text; self.ord = ord
        }

        enum CodingKeys: String, CodingKey { case id, roleId, text, ord }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            roleId = c.text(.roleId); text = c.text(.text); ord = c.number(.ord)
        }
    }

    public struct Skill: Codable, Equatable, Identifiable {
        public var id: String
        public var name: String
        public var category: String
        public var years: Double?
        public var ord: Int

        public init(id: String, name: String, category: String = "", years: Double? = nil, ord: Int = 0) {
            self.id = id; self.name = name; self.category = category; self.years = years; self.ord = ord
        }

        enum CodingKeys: String, CodingKey { case id, name, category, years, ord }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            name = c.text(.name); category = c.text(.category)
            years = (try? c.decodeIfPresent(Double.self, forKey: .years)) ?? nil
            ord = c.number(.ord)
        }
    }

    public struct Education: Codable, Equatable, Identifiable {
        public var id: String
        public var institution = ""
        public var credential = ""
        public var field = ""
        public var startLabel = ""
        public var endLabel = ""
        public var notes = ""
        public var ord = 0

        public init(id: String, institution: String = "", credential: String = "", field: String = "",
                    startLabel: String = "", endLabel: String = "", notes: String = "", ord: Int = 0) {
            self.id = id; self.institution = institution; self.credential = credential; self.field = field
            self.startLabel = startLabel; self.endLabel = endLabel; self.notes = notes; self.ord = ord
        }

        enum CodingKeys: String, CodingKey { case id, institution, credential, field, startLabel, endLabel, notes, ord }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            institution = c.text(.institution); credential = c.text(.credential); field = c.text(.field)
            startLabel = c.text(.startLabel); endLabel = c.text(.endLabel); notes = c.text(.notes)
            ord = c.number(.ord)
        }

        public func changes(from original: Education) -> [String: Any] {
            var out: [String: Any] = [:]
            let pairs: [(String, KeyPath<Education, String>)] = [
                ("institution", \.institution), ("credential", \.credential), ("field", \.field),
                ("startLabel", \.startLabel), ("endLabel", \.endLabel), ("notes", \.notes),
            ]
            for (key, path) in pairs where self[keyPath: path] != original[keyPath: path] {
                out[key] = self[keyPath: path]
            }
            return out
        }
    }

    /// A question you keep being asked, with your answer. Autofill answers it
    /// verbatim, with no model call.
    public struct SavedAnswer: Codable, Equatable, Identifiable {
        public var id: String
        public var slug: String?
        public var question: String
        public var answer: String
        public var ord: Int

        public init(id: String, slug: String? = nil, question: String, answer: String, ord: Int = 0) {
            self.id = id; self.slug = slug; self.question = question; self.answer = answer; self.ord = ord
        }

        enum CodingKeys: String, CodingKey { case id, slug, question, answer, ord }

        public init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            slug = (try? c.decodeIfPresent(String.self, forKey: .slug)) ?? nil
            question = c.text(.question); answer = c.text(.answer); ord = c.number(.ord)
        }
    }
}

/// The child tables the server edits one row at a time, by their path segment.
public enum ProfileSection: String, CaseIterable {
    case roles, bullets, skills, education, answers
}

private extension KeyedDecodingContainer {
    /// A string column, with null and missing both reading as "".
    func text(_ key: Key) -> String { ((try? decodeIfPresent(String.self, forKey: key)) ?? nil) ?? "" }

    /// An integer column SQLite may hand back as 0/1, 2.0, or null.
    func number(_ key: Key) -> Int {
        if let value = try? decodeIfPresent(Int.self, forKey: key) { return value }
        if let value = try? decodeIfPresent(Double.self, forKey: key) { return Int(value) }
        return 0
    }
}

// MARK: The monthly reminder

/// When to remind you the profile needs a look. Pure, so it is tested here
/// rather than on a simulator: the app only schedules whatever this returns.
///
/// Everything is derived from the last edit, with no "last reminded" state to
/// keep: the first reminder is the morning thirty days after the edit, then
/// once a week after that until something is edited. A reminder the phone
/// already showed simply falls in the past and the next weekly one is chosen.
public enum ProfileReminder {
    public static let staleAfterDays = 30
    public static let repeatEveryDays = 7
    /// Morning, local time — a reminder to edit a resume is wasted at 3 a.m.
    public static let hour = 10
    public static let notificationID = "job-profile-stale"
    public static let userInfoKind = "jobProfile"

    /// Whole days since the last edit, nil if never edited.
    public static func daysSince(_ edited: Date?, now: Date = Date(), calendar: Calendar = .current) -> Int? {
        guard let edited else { return nil }
        let from = calendar.startOfDay(for: edited), to = calendar.startOfDay(for: now)
        return max(0, calendar.dateComponents([.day], from: from, to: to).day ?? 0)
    }

    /// True once the profile has gone `staleAfterDays` without an edit.
    public static func isStale(_ edited: Date?, now: Date = Date(), calendar: Calendar = .current) -> Bool {
        guard let days = daysSince(edited, now: now, calendar: calendar) else { return false }
        return days >= staleAfterDays
    }

    /// The next moment to remind, or nil for no reminder at all: never edited
    /// (an empty profile is a different problem, and the Jobs screen says so)
    /// or the job search is paused.
    public static func next(edited: Date?, paused: Bool, now: Date = Date(),
                            calendar: Calendar = .current) -> Date? {
        guard let edited, !paused else { return nil }
        let editedDay = calendar.startOfDay(for: edited)
        guard let dueDay = calendar.date(byAdding: .day, value: staleAfterDays, to: editedDay),
              var candidate = calendar.date(bySettingHour: hour, minute: 0, second: 0, of: dueDay)
        else { return nil }
        while candidate <= now {
            guard let later = calendar.date(byAdding: .day, value: repeatEveryDays, to: candidate) else { return nil }
            candidate = later
        }
        return candidate
    }

    /// The notification's wording, given how long it has been.
    public static func message(daysSince days: Int) -> (title: String, body: String) {
        ("Your job profile is \(days) days old",
         "Add what you've done since, so your next tailored resume has it to pick from.")
    }
}

// MARK: The last copy, for offline viewing and the reminder

extension JobStore {
    private var profileFile: URL { root.appendingPathComponent("profile.json") }

    public func cachedProfile() -> JobProfile? {
        guard let data = try? Data(contentsOf: profileFile) else { return nil }
        return try? JSONDecoder().decode(JobProfile.self, from: data)
    }

    public func saveProfile(_ profile: JobProfile) throws {
        try JSONEncoder().encode(profile).write(to: profileFile, options: .atomic)
    }
}

// MARK: The /api/jobs/profile routes

extension JournalAPI {
    public func jobProfile() async throws -> JobProfile {
        try JSONDecoder().decode(JobProfile.self, from: await get("api/jobs/profile", [:]))
    }

    /// Saves the given contact-block fields; the server answers with the
    /// whole profile, which replaces the copy on screen.
    public func updateJobProfile(_ changes: [String: Any]) async throws -> JobProfile {
        try JSONDecoder().decode(JobProfile.self, from: await profileSend("api/jobs/profile", "PATCH", changes))
    }

    /// Adds one row and returns its id.
    public func createProfileItem(_ section: ProfileSection, _ fields: [String: Any]) async throws -> String {
        struct Reply: Decodable { let id: String }
        return try JSONDecoder().decode(Reply.self, from: await profileSend(
            "api/jobs/profile/\(section.rawValue)", "POST", fields)).id
    }

    public func updateProfileItem(_ section: ProfileSection, id: String, _ fields: [String: Any]) async throws {
        _ = try await profileSend("api/jobs/profile/\(section.rawValue)/\(try Self.pathID(id))", "PATCH", fields)
    }

    public func deleteProfileItem(_ section: ProfileSection, id: String) async throws {
        try await send("api/jobs/profile/\(section.rawValue)/\(try Self.pathID(id))", method: "DELETE")
    }

    /// Whether the job search is paused — no reminder while it is.
    public func jobsPaused() async throws -> Bool {
        struct Reply: Decodable { let paused: Bool }
        return try JSONDecoder().decode(Reply.self, from: await get("api/jobs/pause", [:])).paused
    }

    private func profileSend(_ path: String, _ method: String, _ body: [String: Any]) async throws -> Data {
        var req = request(path, method: method)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (data, response) = try await session.data(for: req)
        try checkChat(data, response)
        return data
    }
}

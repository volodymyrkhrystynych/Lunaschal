import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// The gaming lock (backend/gaming/lock.py): the server keeps game launchers
// closed until a session is opened, and closes them again when it ends. On a
// workday the session is opened by telling the chat you're done with work
// (an `unlock_gaming` card), on any other day by a `start_gaming` card; both
// ask when you'll stop, and the unlock also wants one to-do finished from a
// list of five. A session runs on a play budget — two hours, then an hour per
// to-do finished (`extend_gaming`), up to five hours on a workday or ten on a
// day off. The override here is the way round all of that: it takes a reason,
// counts as a missed item in that day's review, and has no time limit.

/// One to-do on offer: finishing it buys the next step. A card lists any
/// already finished toward that step first, ticked (`done`).
/// `kind` is "chat_todo" (today's chat bar), "habit" (a habit not yet ticked
/// today) or "todo" (the Todos list — only ones judged important). The card
/// offers the bar and habits first, quickest first.
public struct GamingChoice: Codable, Equatable, Identifiable, Hashable {
    public var kind: String
    public var id: String
    public var title: String
    /// Already finished toward this step when the card was staged, so the card
    /// can be accepted as it is. Absent (nil) on an open to-do.
    public var done: Bool?
    /// Roughly how long it takes, when it has been sized up.
    public var minutes: Int?

    public init(kind: String, id: String, title: String, done: Bool? = nil, minutes: Int? = nil) {
        self.kind = kind
        self.id = id
        self.title = title
        self.done = done
        self.minutes = minutes
    }

    /// Whether it was finished before the card appeared.
    public var isDone: Bool { done == true }

    /// "Stretch · ~5 m", as the card lists it.
    public var label: String {
        minutes.map { "\(title) · ~\(TodoEstimate.duration($0))" } ?? title
    }

    /// The choices on a gaming card's `data.choices`.
    public static func list(_ value: JSONValue?) -> [GamingChoice] {
        (value?.array ?? []).compactMap { item in
            guard let kind = item["kind"]?.string, let id = item["id"]?.string else { return nil }
            return GamingChoice(kind: kind, id: id, title: item["title"]?.string ?? "",
                                done: item["done"]?.bool == true ? true : nil,
                                minutes: item["minutes"]?.int)
        }
    }
}

/// The session a review or start unlock opened (backend/gaming/session.py).
public struct GamingSession: Codable, Equatable {
    public var stopAt: String?
    public var playedMinutes: Int
    public var budgetMinutes: Int
    public var capMinutes: Int
    public var remainingMinutes: Int
    /// "stop" when the stop time comes before the budget runs out, else "time".
    public var limitedBy: String
    public var over: Bool
    /// "time" or "stop" once over.
    public var overReason: String?
    public var canExtend: Bool
    public var extensions: Int

    /// "1 h 20 m" — how a span of minutes reads on the screen.
    public static func duration(_ minutes: Int) -> String {
        let h = minutes / 60, m = minutes % 60
        if h == 0 { return "\(m) m" }
        return m == 0 ? "\(h) h" : "\(h) h \(m) m"
    }

    /// "1 h 20 m left · stop at 23:00", or why it ended.
    public var summary: String {
        if over {
            return overReason == "stop" ? "Stopped at \(stopAt ?? "the stop time")"
                : "Game time used up (\(GamingSession.duration(budgetMinutes)))"
        }
        var text = "\(GamingSession.duration(remainingMinutes)) left"
        if let stopAt { text += " · stop at \(stopAt)" }
        return text
    }
}

/// One exercise a step of game time costs, with the reps logged toward it.
public struct GamingExerciseItem: Codable, Equatable, Hashable, Identifiable {
    public var name: String
    public var label: String
    public var target: Int
    public var done: Int
    public var met: Bool
    /// How to do it: the diagram and form cues. Nil for an exercise outside
    /// the server's library, or from a server that doesn't send one.
    public var guide: ExerciseGuide?
    /// The reps that count as done: 80% of the target, rounded up. Absent
    /// from a server that predates it, which wanted the whole target.
    public var needed: Int?
    /// What the card itself logged toward it (its tick or its reps field), so
    /// the card shows it ticked and can untick it. Nil when it logged nothing.
    public var logged: Int?

    public var id: String { name }

    public init(name: String, label: String, target: Int, done: Int, met: Bool, guide: ExerciseGuide? = nil,
                needed: Int? = nil, logged: Int? = nil) {
        self.name = name
        self.label = label
        self.target = target
        self.done = done
        self.met = met
        self.guide = guide
        self.needed = needed
        self.logged = logged
    }

    /// The reps that count as done, as the server judges it.
    public var repsNeeded: Int { needed ?? target }

    /// The reps the card sends when its box is ticked: only what is missing to
    /// reach the target, on top of what the card already logged. Reps from the
    /// workout log count toward the target rather than being logged again, so
    /// a tick never makes `done` (and the next target) overshoot. The server
    /// takes the number as what the card logged in all, so its own earlier
    /// reps are kept in it. `exerciseTickReps` in src/lib/gamingLock.ts.
    public var tickReps: Int { (logged ?? 0) + max(0, target - done) }

    /// What tapping the box sends, matching what the box shows: an open box
    /// ticks (`tickReps`), a ticked one takes back what the card logged (0),
    /// and nil when it can do neither — ticked by the workout log alone.
    /// `exerciseBoxReps` in src/lib/gamingLock.ts.
    public var boxReps: Int? {
        if !met { return tickReps }
        return logged != nil ? 0 : nil
    }

    /// What the reps field should say: what the card logged, else empty.
    public var repsFieldText: String { logged.map(String.init) ?? "" }

    /// A typed rep count, or nil when it isn't one (blank, negative, letters,
    /// over 1000). `exercise.set_reps` on the server takes 0 to 1000.
    public static func reps(from text: String) -> Int? {
        let trimmed = text.trimmingCharacters(in: .whitespaces)
        guard !trimmed.isEmpty, trimmed.allSatisfy(\.isNumber), let value = Int(trimmed),
              (0...1000).contains(value) else { return nil }
        return value
    }

    /// The hint under a typed number: how it compares with what counts.
    /// `exerciseRepsHint` in src/lib/gamingLock.ts, word for word.
    public static func hint(reps: Int, target: Int, needed: Int) -> String {
        if reps >= target { return reps > target ? "\(reps - target) over the target" : "Right on target" }
        if reps >= needed { return "Counts — \(needed) of \(target) is enough" }
        return "\(needed - reps) short — \(needed) of \(target) counts"
    }

    /// "Squat 12/20". Reps past the target show ("Push up 14/10"): more is
    /// better. `exerciseLine` in src/lib/gamingLock.ts, word for word.
    public var line: String { "\(label) \(done)/\(target)" }
}

/// The exercise the next unlock or hour costs: three exercises counted from
/// the workout log (backend/gaming/exercise.py). `step` is 0 for the unlock,
/// N for the Nth hour bought.
public struct GamingExercise: Codable, Equatable {
    public var step: Int
    public var items: [GamingExerciseItem]
    public var met: Bool

    public init(step: Int, items: [GamingExerciseItem], met: Bool) {
        self.step = step
        self.items = items
        self.met = met
    }

    /// The exercise on a gaming card's `data.exercise`, nil when the server
    /// sent none (exercise is switched off).
    public static func from(_ value: JSONValue?) -> GamingExercise? {
        guard let value, let items = value["items"]?.array else { return nil }
        let parsed = items.compactMap { item -> GamingExerciseItem? in
            guard let name = item["name"]?.string, let target = item["target"]?.int else { return nil }
            return GamingExerciseItem(name: name, label: item["label"]?.string ?? name, target: target,
                                      done: item["done"]?.int ?? 0, met: item["met"]?.bool == true,
                                      guide: ExerciseGuide.from(item["guide"]),
                                      needed: item["needed"]?.int, logged: item["logged"]?.int)
        }
        guard !parsed.isEmpty else { return nil }
        return GamingExercise(step: value["step"]?.int ?? 0, items: parsed,
                              met: value["met"]?.bool == true)
    }
}

/// The week's skip points (backend/gaming/skips.py): spending one on a gaming
/// card buys that step without its to-do, exercise or required habits. The
/// agent sets the allowance from how they are used; the user can only spend them.
public struct GamingSkips: Codable, Equatable {
    public struct Week: Codable, Equatable {
        /// The Monday of the week, a 4am day key.
        public var week: String
        public var allowance: Int
        public var used: Int
    }

    public var week: String
    public var allowance: Int
    public var used: Int
    public var left: Int
    /// This week and the four before it, newest first.
    public var history: [Week]
    /// The agent's reason for its latest change, nil until it made one.
    public var reason: String?

    public init(week: String, allowance: Int, used: Int, left: Int, history: [Week] = [], reason: String? = nil) {
        self.week = week; self.allowance = allowance; self.used = used; self.left = left
        self.history = history; self.reason = reason
    }

    /// "2 of 3 skip points left this week". `skipsLine` in src/lib/gamingLock.ts.
    public var line: String { GamingCardSkips(left: left, allowance: allowance).line }
}

/// What a gaming card carries of the week's skip points (`data.skips`).
public struct GamingCardSkips: Equatable {
    public var left: Int
    public var allowance: Int

    public init(left: Int, allowance: Int) { self.left = left; self.allowance = allowance }

    public static func from(_ value: JSONValue?) -> GamingCardSkips? {
        guard let left = value?["left"]?.int, let allowance = value?["allowance"]?.int else { return nil }
        return GamingCardSkips(left: left, allowance: allowance)
    }

    public var canSkip: Bool { left > 0 }

    /// "2 of 3 skip points left this week". `skipsLine` in src/lib/gamingLock.ts.
    public var line: String {
        if allowance == 0 { return "No skip points this week" }
        return "\(left) of \(allowance) skip point\(allowance == 1 ? "" : "s") left this week"
    }
}

/// `GET /api/gaming`, and what every gaming route answers with.
public struct GamingStatus: Codable, Equatable {
    public struct Settings: Codable, Equatable {
        public var enabled: Bool
        /// Workdays, unlocked by the review rather than a start card;
        /// 0 = Monday … 6 = Sunday (Python's weekday()).
        public var days: [Int]
        public var patterns: [String]
        /// Whether every unlock and extra hour also costs exercise; absent
        /// from a server that predates it.
        public var exercise: Bool?
    }

    public var day: String
    public var applies: Bool
    /// Whether today is one of the workdays in `settings.days`.
    public var workday: Bool?
    public var locked: Bool
    public var unlockedAt: Double?
    public var method: String?
    public var reason: String?
    public var ratingAtUnlock: Int?
    public var workEnd: String?
    public var session: GamingSession?
    /// The to-dos on offer for the next step, while there is one to buy.
    public var choices: [GamingChoice]?
    /// Habits marked required before gaming that are still open today: the
    /// unlock or start card is refused until every one is ticked or excused.
    public var requiredHabits: [GamingChoice]?
    /// The exercise the next step costs, with progress; nil when switched off.
    public var exercise: GamingExercise?
    /// The week's skip points; nil when the lock is off or the server predates them.
    public var skips: GamingSkips?
    public var settings: Settings

    /// Shortest an override reason may be; the server enforces the same.
    public static let minimumReason = 10

    /// The weekday labels in the server's order, Monday first.
    public static let weekdayLabels = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

    /// One line for the settings screen: where today stands.
    public func summary(timeZone: TimeZone = .current) -> String {
        if !settings.enabled { return "Off" }
        if !applies { return "Games are open" }
        if let session, session.over { return session.summary }
        if locked {
            if let required = requiredHabits, !required.isEmpty {
                return "Locked until you tick " + required.map(\.title).joined(separator: ", ")
            }
            if workday == false { return "Locked until you tell the chat you want to play" }
            return "Locked until you tell the chat you're done with work"
                + (workEnd.map { " (work ends \($0))" } ?? "")
        }
        if let session { return session.summary }
        var text = method == "override" ? "Unlocked without the review"
            : method == "start" ? "Unlocked" : "Unlocked after the review"
        if let unlockedAt {
            let formatter = DateFormatter()
            formatter.dateFormat = "HH:mm"
            formatter.timeZone = timeZone
            text += " at \(formatter.string(from: Date(timeIntervalSince1970: unlockedAt)))"
        }
        if let workEnd { text += " · work ended \(workEnd)" }
        return text
    }

    /// Whether `reason` is long enough to send as an override.
    public static func acceptableReason(_ reason: String) -> Bool {
        reason.trimmingCharacters(in: .whitespacesAndNewlines).count >= minimumReason
    }
}

/// The server's own words for why it refused ("Say why, in at least 10
/// characters", "Games are not locked today"), so the screen can show them.
public struct GamingLockRefusal: LocalizedError, Equatable {
    public let message: String
    public var errorDescription: String? { message }

    /// The `error` field of a refusal body, if it has one.
    public static func message(from data: Data) -> String? {
        guard let reply = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let message = reply["error"] as? String, !message.isEmpty else { return nil }
        return message
    }
}

extension JournalAPI {
    public func gamingStatus() async throws -> GamingStatus {
        try JSONDecoder().decode(GamingStatus.self, from: await get("api/gaming", [:]))
    }

    public func updateGamingSettings(_ changes: [String: Any]) async throws -> GamingStatus {
        try await sendGaming("api/gaming/settings", method: "PATCH", body: changes)
    }

    /// Unlock today without the end-of-work review. The reason is kept and
    /// shown in tomorrow's review.
    public func overrideGamingLock(reason: String, pauseInference: Bool) async throws -> GamingStatus {
        try await sendGaming("api/gaming/override", method: "POST",
                             body: ["reason": reason, "pauseInference": pauseInference])
    }

    /// An hour more for a to-do finished since the session last grew; with
    /// no choice, the hour the server gives when no to-do is open.
    /// Log one of the next step's exercises from a card: makes what the card
    /// logged for it exactly `reps` (0 takes it back out). The sets are real
    /// workout sets. Answers with the step's exercise as it now stands.
    public func logGamingExercise(_ name: String, reps: Int, step: Int?) async throws -> GamingExercise {
        var body: [String: Any] = ["name": name, "reps": reps]
        if let step { body["step"] = step }
        var req = request("api/gaming/exercise", method: "PUT")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (data, response) = try await session.data(for: req)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            if (400..<500).contains(status), let message = GamingLockRefusal.message(from: data) {
                throw GamingLockRefusal(message: message)
            }
            throw HTTPFailure(status: status)
        }
        guard let exercise = GamingExercise.from(JSONValue.parse(String(decoding: data, as: UTF8.self))) else {
            throw HTTPFailure(status: http.statusCode)
        }
        return exercise
    }

    /// An hour more for a skip point: no to-do, no exercise.
    public func skipForGamingHour() async throws -> GamingStatus {
        try await sendGaming("api/gaming/extend", method: "POST", body: ["skip": true])
    }

    public func extendGaming(with choice: GamingChoice?) async throws -> GamingStatus {
        try await sendGaming("api/gaming/extend", method: "POST",
                             body: choice.map { ["kind": $0.kind, "id": $0.id] } ?? [:])
    }

    private func sendGaming(_ path: String, method: String, body: [String: Any]) async throws -> GamingStatus {
        var req = request(path, method: method)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONSerialization.data(withJSONObject: body)
        let (data, response) = try await session.data(for: req)
        guard let http = response as? HTTPURLResponse, (200..<300).contains(http.statusCode) else {
            let status = (response as? HTTPURLResponse)?.statusCode ?? 0
            if (400..<500).contains(status), let message = GamingLockRefusal.message(from: data) {
                throw GamingLockRefusal(message: message)
            }
            throw HTTPFailure(status: status)
        }
        return try JSONDecoder().decode(GamingStatus.self, from: data)
    }
}

import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// The one writing goal across every book (backend/writing/goal.py): words or
// minutes a day, and the clock behind the minutes.

public enum WritingGoalUnit: String, Codable, CaseIterable, Sendable {
    case words, minutes
}

public struct WritingGoalState: Codable, Equatable, Sendable {
    public struct Day: Codable, Equatable, Sendable {
        public let day: String
        public let words: Int
        public let seconds: Int
        public let met: Bool
        public init(day: String, words: Int, seconds: Int, met: Bool) {
            self.day = day; self.words = words; self.seconds = seconds; self.met = met
        }
    }
    public let unit: WritingGoalUnit?
    public let amount: Int?
    public let today: String
    public let todayWords: Int
    public let todaySeconds: Int
    public let streak: Int
    public let days: [Day]

    public init(unit: WritingGoalUnit?, amount: Int?, today: String, todayWords: Int = 0,
                todaySeconds: Int = 0, streak: Int = 0, days: [Day] = []) {
        self.unit = unit; self.amount = amount; self.today = today; self.todayWords = todayWords
        self.todaySeconds = todaySeconds; self.streak = streak; self.days = days
    }

    /// Today as the screen shows it: the server's count plus what it hasn't
    /// seen. A copy left over from an earlier day counts for nothing today.
    public func today(_ day: String, unsyncedWords: Int, unsentSeconds: Int) -> WritingGoalToday {
        let fresh = day == today
        let words = max(0, (fresh ? todayWords : 0) + unsyncedWords)
        let minutes = ((fresh ? todaySeconds : 0) + unsentSeconds) / 60
        let done = unit == .minutes ? minutes : words
        let met = amount.map { $0 > 0 && done >= $0 } ?? false
        // The server's streak already counts today if it saw today met.
        let counted = fresh && days.last?.met == true
        var run = streak
        if !fresh, days.last?.met != true, today < day { run = 0 }
        if met && !counted { run += 1 }
        return WritingGoalToday(done: done, amount: amount, unit: unit ?? .words, streak: run)
    }
}

public struct WritingGoalToday: Equatable, Sendable {
    public let done: Int
    public let amount: Int?
    public let unit: WritingGoalUnit
    public let streak: Int
    public var progress: Double? { WritingStats.goalProgress(words: done, goal: amount) }
    public var summary: String {
        guard let amount else { return "\(done.formatted()) words" }
        return "\(done.formatted()) of \(amount.formatted()) \(unit.rawValue)"
    }
}

public struct WritingTimeSession: Codable, Equatable, Sendable {
    public let id: String
    public let day: String
    public let startedAt: Date
    public var seconds: Int
    public var sent: Int
}

/// Time spent writing, kept on the phone until the server has it. A report
/// carries a session's running total, so sending it twice changes nothing.
public final class WritingTimeStore: @unchecked Sendable {
    /// Time stops counting this long after the last keystroke or touch.
    public static let idleAfter: TimeInterval = 120

    private let file: URL
    private let lock = NSRecursiveLock()
    private var sessions: [WritingTimeSession]

    public init(file: URL) {
        self.file = file
        sessions = (try? Data(contentsOf: file))
            .flatMap { try? JSONDecoder().decode([WritingTimeSession].self, from: $0) } ?? []
    }

    public func all() -> [WritingTimeSession] {
        lock.lock(); defer { lock.unlock() }
        return sessions
    }

    /// One second of writing. Returns the session it went to: `current`, or a
    /// new one when there was none or the 4am day turned over.
    @discardableResult
    public func count(into current: String?, now: Date = Date(), calendar: Calendar = .current) -> String {
        lock.lock(); defer { lock.unlock() }
        let day = DayKey.of(now, calendar: calendar)
        if let current, let index = sessions.firstIndex(where: { $0.id == current && $0.day == day }) {
            sessions[index].seconds += 1
            return current
        }
        let session = WritingTimeSession(id: ULID.make(now: now), day: day, startedAt: now, seconds: 1, sent: 0)
        sessions.append(session)
        return session.id
    }

    public func unsentSeconds(day: String) -> Int {
        all().filter { $0.day == day }.reduce(0) { $0 + $1.seconds - $1.sent }
    }

    public func save() {
        lock.lock(); defer { lock.unlock() }
        try? JSONEncoder().encode(sessions).write(to: file, options: .atomic)
    }

    private func sent(_ id: String, seconds: Int, today: String) {
        lock.lock(); defer { lock.unlock() }
        if let index = sessions.firstIndex(where: { $0.id == id }) {
            sessions[index].sent = max(sessions[index].sent, seconds)
        }
        sessions.removeAll { $0.day != today && $0.sent >= $0.seconds }
        save()
    }

    /// A network failure throws with everything kept; a session the server
    /// refuses is given up on rather than sent for ever.
    public func push(using transport: WritingTimeTransport, now: Date = Date()) async throws {
        for session in all() where session.seconds > session.sent {
            do {
                try await transport.reportWritingSession(session.id, seconds: session.seconds,
                                                         startedAt: session.startedAt)
            } catch is WritingSaveRefusal {}
            sent(session.id, seconds: session.seconds, today: DayKey.of(now))
        }
    }
}

public protocol WritingTimeTransport {
    func reportWritingSession(_ id: String, seconds: Int, startedAt: Date) async throws
}

extension JournalAPI: WritingTimeTransport {
    public func reportWritingSession(_ id: String, seconds: Int, startedAt: Date) async throws {
        struct Body: Encodable { let seconds: Int; let startedAt: Int }
        var req = request("api/writing/sessions/\(try Self.pathID(id))", method: "PUT")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(Body(seconds: seconds,
                                                     startedAt: Int(startedAt.timeIntervalSince1970)))
        let (data, response) = try await session.data(for: req)
        guard let http = response as? HTTPURLResponse else { throw CaptureError.invalidResponse }
        try Self.checkWritingStatus(http.statusCode, data: data)
    }

    public func writingGoal() async throws -> WritingGoalState {
        try JSONDecoder().decode(WritingGoalState.self, from: await get("api/writing/goal", [:]))
    }

    /// nil clears the goal, so both fields are always sent.
    public func setOverallWritingGoal(unit: WritingGoalUnit?, amount: Int?) async throws -> WritingGoalState {
        struct Body: Encodable {
            let unit: WritingGoalUnit?
            let amount: Int?
            enum CodingKeys: String, CodingKey { case unit, amount }
            func encode(to encoder: Encoder) throws {
                var c = encoder.container(keyedBy: CodingKeys.self)
                try c.encode(unit, forKey: .unit)
                try c.encode(amount, forKey: .amount)
            }
        }
        var req = request("api/writing/goal", method: "PUT")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = try JSONEncoder().encode(Body(unit: unit, amount: amount))
        let (data, response) = try await session.data(for: req)
        try checkChat(data, response)
        return try JSONDecoder().decode(WritingGoalState.self, from: data)
    }
}

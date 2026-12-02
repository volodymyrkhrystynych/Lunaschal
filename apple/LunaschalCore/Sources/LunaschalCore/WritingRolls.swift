import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// The Chaos Gacha and the Celestial Grimoire: two author-directed ways to roll
// what a story's protagonist gets (backend/writing/rolls.py, gacha.py). The
// server makes every roll and keeps the one ledger, so the phone reads and asks
// over the network, like canon — a book open on two devices sees one history.

/// One roll on either system. A rerolled one keeps its row and leaves the kept
/// list: `rerolledAt` is when, `replacedBy` the roll that took its place.
public struct WritingRoll: Codable, Equatable, Identifiable, Hashable {
    public let id: String
    /// gacha | grimoire
    public let system: String
    /// Gacha: ability, item, familiar, trait or skill. Grimoire: the entry's domain.
    public let category: String
    /// What was asked for — "random", or the grimoire domain filter — so a reroll repeats it.
    public let requestedCategory: String?
    /// The gacha ticket the roll was made with.
    public let tier: String?
    public let name: String
    public let rarity: Double?
    public let rarityName: String?
    /// "#rrggbb", the original app's colour for the rarity.
    public let colour: String?
    public let cost: Int?
    public let description: String
    public let entryId: String?
    public var note: String
    public let rerolledAt: Int?
    public let replacedBy: String?

    public init(id: String, system: String, category: String, requestedCategory: String? = nil,
                tier: String? = nil, name: String, rarity: Double? = nil, rarityName: String? = nil,
                colour: String? = nil, cost: Int? = nil, description: String = "", entryId: String? = nil,
                note: String = "", rerolledAt: Int? = nil, replacedBy: String? = nil) {
        self.id = id; self.system = system; self.category = category
        self.requestedCategory = requestedCategory; self.tier = tier; self.name = name
        self.rarity = rarity; self.rarityName = rarityName; self.colour = colour; self.cost = cost
        self.description = description; self.entryId = entryId; self.note = note
        self.rerolledAt = rerolledAt; self.replacedBy = replacedBy
    }

    enum CodingKeys: String, CodingKey {
        case id, system, category, requestedCategory, tier, name, rarity, rarityName, colour, cost
        case description, entryId, note, rerolledAt, replacedBy
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        system = try c.decodeIfPresent(String.self, forKey: .system) ?? "gacha"
        category = try c.decodeIfPresent(String.self, forKey: .category) ?? ""
        requestedCategory = try c.decodeIfPresent(String.self, forKey: .requestedCategory)
        tier = try c.decodeIfPresent(String.self, forKey: .tier)
        name = try c.decode(String.self, forKey: .name)
        rarity = try c.decodeIfPresent(Double.self, forKey: .rarity)
        rarityName = try c.decodeIfPresent(String.self, forKey: .rarityName)
        colour = try c.decodeIfPresent(String.self, forKey: .colour)
        cost = try c.decodeIfPresent(Int.self, forKey: .cost)
        description = try c.decodeIfPresent(String.self, forKey: .description) ?? ""
        entryId = try c.decodeIfPresent(String.self, forKey: .entryId)
        note = try c.decodeIfPresent(String.self, forKey: .note) ?? ""
        rerolledAt = try c.decodeIfPresent(Int.self, forKey: .rerolledAt)
        replacedBy = try c.decodeIfPresent(String.self, forKey: .replacedBy)
    }

    public var isKept: Bool { rerolledAt == nil }

    /// "Rare Skill" for a gacha roll; "Water · 50 pts" for a grimoire one.
    public var headline: String {
        if system == "grimoire" {
            return [category, "\(cost ?? 0) pts"].filter { !$0.isEmpty }.joined(separator: " · ")
        }
        return [rarityName ?? "", WritingRolls.categoryLabel(category)]
            .filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// What Copy puts on the clipboard, in the original Chaos Gacha's shape.
    public var copyText: String {
        let line = system == "grimoire" ? "|\(headline)|" : "|Rarity: \(headline)|"
        return "[\(name)]\n\(line)\n\(description)".trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

public struct GachaTier: Codable, Equatable, Identifiable, Hashable {
    public let name: String
    public let min: Double
    public let avg: Double
    public let max: Double
    public let colour: String
    public var id: String { name }
    public var label: String { name.prefix(1).uppercased() + name.dropFirst() }

    public init(name: String, min: Double, avg: Double, max: Double, colour: String) {
        self.name = name; self.min = min; self.avg = avg; self.max = max; self.colour = colour
    }
}

public struct GachaFilters: Codable, Equatable, Hashable {
    public var noNsfw: Bool
    public var noTech: Bool
    public var noCharacterFamiliars: Bool

    public init(noNsfw: Bool = false, noTech: Bool = false, noCharacterFamiliars: Bool = false) {
        self.noNsfw = noNsfw; self.noTech = noTech; self.noCharacterFamiliars = noCharacterFamiliars
    }

    enum CodingKeys: String, CodingKey { case noNsfw, noTech, noCharacterFamiliars }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        noNsfw = try c.decodeIfPresent(Bool.self, forKey: .noNsfw) ?? false
        noTech = try c.decodeIfPresent(Bool.self, forKey: .noTech) ?? false
        noCharacterFamiliars = try c.decodeIfPresent(Bool.self, forKey: .noCharacterFamiliars) ?? false
    }
}

public struct GachaState: Codable, Equatable {
    public var enabled: Bool
    public var filters: GachaFilters
    public var tiers: [GachaTier]
    public var categories: [String]
    public var counts: [String: Int]
    public var credit: String
    public var kept: [WritingRoll]
    public var rerolled: [WritingRoll]

    public init(enabled: Bool = false, filters: GachaFilters = GachaFilters(), tiers: [GachaTier] = [],
                categories: [String] = [], counts: [String: Int] = [:], credit: String = "",
                kept: [WritingRoll] = [], rerolled: [WritingRoll] = []) {
        self.enabled = enabled; self.filters = filters; self.tiers = tiers; self.categories = categories
        self.counts = counts; self.credit = credit; self.kept = kept; self.rerolled = rerolled
    }
}

public struct GrimoireEntry: Codable, Equatable, Identifiable, Hashable {
    public let id: String
    public var name: String
    public var domain: String
    public var cost: Int
    public var description: String
    public var position: Int

    public init(id: String, name: String, domain: String = "", cost: Int = 0, description: String = "",
                position: Int = 0) {
        self.id = id; self.name = name; self.domain = domain; self.cost = cost
        self.description = description; self.position = position
    }
}

public struct GrimoirePoints: Codable, Equatable {
    public var words: Int
    public var rate: Int
    public var bonus: Int
    public var earned: Int
    public var spent: Int
    public var available: Int

    public init(words: Int = 0, rate: Int = 100, bonus: Int = 0, earned: Int = 0, spent: Int = 0,
                available: Int = 0) {
        self.words = words; self.rate = rate; self.bonus = bonus; self.earned = earned
        self.spent = spent; self.available = available
    }
}

public struct GrimoireState: Codable, Equatable {
    public var enabled: Bool
    public var points: GrimoirePoints
    public var entries: [GrimoireEntry]
    public var kept: [WritingRoll]
    public var rerolled: [WritingRoll]

    public init(enabled: Bool = false, points: GrimoirePoints = GrimoirePoints(),
                entries: [GrimoireEntry] = [], kept: [WritingRoll] = [], rerolled: [WritingRoll] = []) {
        self.enabled = enabled; self.points = points; self.entries = entries
        self.kept = kept; self.rerolled = rerolled
    }
}

/// The pure rules the phone needs between server answers.
public enum WritingRolls {
    public static let categoryLabels = ["ability": "Ability", "item": "Item", "familiar": "Familiar",
                                        "trait": "Trait", "skill": "Skill", "random": "Random"]

    public static func categoryLabel(_ category: String) -> String {
        categoryLabels[category] ?? (category.prefix(1).uppercased() + category.dropFirst())
    }

    /// The server's points formula: `floor(words × rate / 1000) + bonus`, words
    /// being the story as it stands. The phone uses it to show what a draft not
    /// yet on the server will be worth.
    public static func pointsEarned(words: Int, rate: Int, bonus: Int = 0) -> Int {
        Swift.max(0, words) * Swift.max(0, rate) / 1000 + bonus
    }

    /// Distinct non-empty domains, in first-seen order.
    public static func domains(_ entries: [GrimoireEntry]) -> [String] {
        var seen = Set<String>()
        return entries.compactMap { entry in
            let domain = entry.domain.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !domain.isEmpty, seen.insert(domain).inserted else { return nil }
            return domain
        }
    }

    /// "#rrggbb" as 0...1 components, or nil.
    public static func rgb(_ hex: String?) -> (red: Double, green: Double, blue: Double)? {
        guard var hex = hex?.trimmingCharacters(in: .whitespaces), hex.hasPrefix("#") else { return nil }
        hex.removeFirst()
        guard hex.count == 6, let value = Int(hex, radix: 16) else { return nil }
        return (Double((value >> 16) & 0xff) / 255, Double((value >> 8) & 0xff) / 255, Double(value & 0xff) / 255)
    }
}

/// The book settings that turn the two systems on and tune them. Only the
/// fields that are set are sent.
public struct WritingRollSettings: Encodable, Equatable {
    public var gachaEnabled: Bool?
    public var gachaFilters: GachaFilters?
    public var grimoireEnabled: Bool?
    public var grimoirePointsPer1000: Int?
    public var grimoireBonusPoints: Int?

    public init(gachaEnabled: Bool? = nil, gachaFilters: GachaFilters? = nil, grimoireEnabled: Bool? = nil,
                grimoirePointsPer1000: Int? = nil, grimoireBonusPoints: Int? = nil) {
        self.gachaEnabled = gachaEnabled; self.gachaFilters = gachaFilters
        self.grimoireEnabled = grimoireEnabled; self.grimoirePointsPer1000 = grimoirePointsPer1000
        self.grimoireBonusPoints = grimoireBonusPoints
    }
}

extension JournalAPI {
    private func projectPath(_ projectID: String) throws -> String {
        "api/writing/projects/\(try Self.pathID(projectID))"
    }

    public func setWritingRollSettings(projectID: String, _ settings: WritingRollSettings) async throws {
        try await writingPatch(try projectPath(projectID), settings)
    }

    public func writingGacha(projectID: String) async throws -> GachaState {
        try JSONDecoder().decode(GachaState.self, from: await get("\(try projectPath(projectID))/gacha", [:]))
    }

    public func rollWritingGacha(projectID: String, tier: String, category: String) async throws -> WritingRoll {
        try JSONDecoder().decode(WritingRoll.self, from: await chatJSON(
            "\(try projectPath(projectID))/gacha/roll", ["tier": tier, "category": category]))
    }

    public func writingGrimoire(projectID: String) async throws -> GrimoireState {
        try JSONDecoder().decode(GrimoireState.self, from: await get("\(try projectPath(projectID))/grimoire", [:]))
    }

    /// `domain` nil or empty rolls across every domain.
    public func rollWritingGrimoire(projectID: String, domain: String?) async throws -> WritingRoll {
        struct Body: Encodable { let domain: String? }
        let domain = domain?.isEmpty == false ? domain : nil
        return try JSONDecoder().decode(WritingRoll.self, from: await chatJSON(
            "\(try projectPath(projectID))/grimoire/roll", Body(domain: domain)))
    }

    public func createGrimoireEntry(projectID: String, name: String, domain: String, cost: Int,
                                    description: String) async throws -> GrimoireEntry {
        struct Body: Encodable { let name: String; let domain: String; let cost: Int; let description: String }
        return try JSONDecoder().decode(GrimoireEntry.self, from: await chatJSON(
            "\(try projectPath(projectID))/grimoire/entries",
            Body(name: name, domain: domain, cost: cost, description: description)))
    }

    public func updateGrimoireEntry(projectID: String, _ entry: GrimoireEntry) async throws {
        struct Body: Encodable { let name: String; let domain: String; let cost: Int; let description: String }
        try await writingPatch("\(try projectPath(projectID))/grimoire/entries/\(try Self.pathID(entry.id))",
                               Body(name: entry.name, domain: entry.domain, cost: entry.cost,
                                    description: entry.description))
    }

    public func deleteGrimoireEntry(projectID: String, entryID: String) async throws {
        try await send("\(try projectPath(projectID))/grimoire/entries/\(try Self.pathID(entryID))",
                       method: "DELETE")
    }

    /// Retires a kept roll and draws again with the same ticket, category or domain.
    public func rerollWriting(projectID: String, rollID: String) async throws -> WritingRoll {
        try JSONDecoder().decode(WritingRoll.self, from: await chatJSON(
            "\(try projectPath(projectID))/rolls/\(try Self.pathID(rollID))/reroll", [String: String]()))
    }

    public func noteWritingRoll(projectID: String, rollID: String, note: String) async throws {
        try await writingPatch("\(try projectPath(projectID))/rolls/\(try Self.pathID(rollID))", ["note": note])
    }
}

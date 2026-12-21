import Foundation

/// A point in an exercise diagram's 100 x 100 box, y down. The server sends
/// it as a two-number array, `[x, y]`.
public struct ExercisePoint: Codable, Equatable, Hashable {
    public var x: Double
    public var y: Double

    public init(x: Double, y: Double) {
        self.x = x
        self.y = y
    }

    public init(from decoder: Decoder) throws {
        var values = try decoder.unkeyedContainer()
        x = try values.decode(Double.self)
        y = try values.decode(Double.self)
    }

    public func encode(to encoder: Encoder) throws {
        var values = encoder.unkeyedContainer()
        try values.encode(x)
        try values.encode(y)
    }
}

/// The far leg of a pose, for the exercises where the two legs differ.
public struct ExerciseLeg: Codable, Equatable, Hashable {
    public var knee: ExercisePoint
    public var ankle: ExercisePoint
    public var toe: ExercisePoint
}

/// One pose of the stick figure, seen from the side and facing right.
public struct ExerciseFrame: Codable, Equatable, Hashable {
    public var label: String
    public var head: ExercisePoint
    public var neck: ExercisePoint
    public var hip: ExercisePoint
    public var knee: ExercisePoint
    public var ankle: ExercisePoint
    public var toe: ExercisePoint
    public var elbow: ExercisePoint
    public var wrist: ExercisePoint
    public var leg2: ExerciseLeg?
    /// The dumbbell, at the wrist; nil for a bodyweight pose.
    public var bell: ExercisePoint?
}

/// How to do one exercise: a start and a finish pose and the form cues
/// (backend/gaming/library.py, which also draws the figure from bone angles so
/// a limb is the same length in both). Coordinates are already in the box, so a
/// client only draws lines.
public struct ExerciseGuide: Codable, Equatable, Hashable, Identifiable {
    public var id: String
    public var label: String
    /// "dumbbells" or "none".
    public var equipment: String
    /// "legs", "push", "pull" or "core".
    public var group: String
    public var muscles: String
    public var cues: [String]
    public var frames: [ExerciseFrame]
    public var headR: Double
    public var bellR: Double
    /// The floor's y in the box.
    public var ground: Double

    /// "Dumbbells · Quads, glutes".
    public var equipmentLine: String {
        "\(equipment == "dumbbells" ? "Dumbbells" : "No equipment") · \(muscles)"
    }

    /// For VoiceOver: "Goblet squat: start and down positions".
    public var spokenLabel: String {
        "\(label): \(frames.map { $0.label.lowercased() }.joined(separator: " and ")) positions"
    }

    /// The guide on an exercise item's `guide`, nil when absent, null or not
    /// the shape this build knows (an older app must keep the card working).
    public static func from(_ value: JSONValue?) -> ExerciseGuide? {
        guard let value, case .object = value,
              let data = try? JSONEncoder().encode(value) else { return nil }
        return try? JSONDecoder().decode(ExerciseGuide.self, from: data)
    }
}

import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// The day map as data (`GET /api/location/days/<day>/geo`, backend/location/days.py)
// and what the user draws on it (backend/location/drawing.py).
//
// Strokes are stored in latitude/longitude, so a ring drawn around a park
// stays around the park however the map is panned or zoomed, and the server
// can paint the same drawing into the feed card's picture. The app converts
// screen points to coordinates when a stroke ends; everything here is pure
// and runs on Linux.

/// One line of the day's trail: a recorded `track` (mode `fine` on foot or a
/// bike, `transit` in a vehicle) or a dashed `jump` nobody recorded.
public struct GeoLine: Codable, Equatable, Sendable {
    public let style: String
    public let mode: String?
    /// [lat, lon, ts]
    public let coords: [[Double]]
}

/// A stay long enough to count, with the Home/Work role of where it was.
public struct GeoStay: Codable, Equatable, Sendable {
    public let lat: Double
    public let lon: Double
    public let arrived: Double
    public let departed: Double?
    public let role: String?
}

/// Something recorded that day, placed where the phone was (backend/location/pins.py).
public struct GeoPin: Codable, Equatable, Identifiable, Sendable {
    public let kind: String  // journal | food | spending | calendar
    public let id: String
    public let ts: Double
    public let lat: Double
    public let lon: Double
    public let label: String

    public init(kind: String, id: String, ts: Double, lat: Double, lon: Double, label: String) {
        self.kind = kind; self.id = id; self.ts = ts; self.lat = lat; self.lon = lon; self.label = label
    }
}

public struct MapStroke: Codable, Equatable, Identifiable, Sendable {
    public enum Tool: String, Codable, Sendable { case pen, highlight }
    public let id: String
    public let tool: Tool
    /// "#rrggbb"
    public let color: String
    /// Screen points, as drawn.
    public let width: Double
    /// [lat, lon] or [lat, lon, pressure 0...1]
    public let points: [[Double]]

    public init(id: String = MapStroke.newID(), tool: Tool, color: String, width: Double, points: [[Double]]) {
        self.id = id; self.tool = tool; self.color = color; self.width = width; self.points = points
    }

    /// Server ids are 8–64 of [A-Za-z0-9_-].
    public static func newID() -> String {
        "s" + UUID().uuidString.replacingOccurrences(of: "-", with: "").lowercased()
    }
}

public struct MapDrawing: Codable, Equatable, Sendable {
    public var revision: Int
    public var strokes: [MapStroke]

    public init(revision: Int = 0, strokes: [MapStroke] = []) {
        self.revision = revision; self.strokes = strokes
    }
}

public struct DayGeo: Codable, Equatable, Sendable {
    public let date: String
    public let lines: [GeoLine]
    /// [lat, lon, ts] for a day whose fixes make no line.
    public let points: [[Double]]
    public let stays: [GeoStay]
    public let pins: [GeoPin]
    public private(set) var drawing: MapDrawing

    /// The same day with a drawing the server has since confirmed, for the
    /// copy kept on the phone. An older drawing never replaces a newer one.
    public func confirming(_ newer: MapDrawing) -> DayGeo {
        guard newer.revision > drawing.revision else { return self }
        var day = self
        day.drawing = newer
        return day
    }

    /// Every coordinate on the map, for framing it.
    public var coordinates: [(lat: Double, lon: Double)] {
        lines.flatMap { $0.coords }.map { ($0[0], $0[1]) } + points.map { ($0[0], $0[1]) }
            + stays.map { ($0.lat, $0.lon) } + pins.map { ($0.lat, $0.lon) }
            + drawing.strokes.flatMap { $0.points }.map { ($0[0], $0[1]) }
    }
}

// MARK: Editing

/// One sitting's edits on top of the last drawing the server confirmed.
///
/// Kept as *what this sitting did* — strokes added, stroke ids removed —
/// rather than as a finished list, so a save refused because another device
/// saved first can be replayed onto that device's drawing (`rebase`) instead
/// of overwriting it. Codable, so an edit made offline survives the app.
public struct MapDrawingSession: Codable, Equatable, Sendable {
    public private(set) var base: MapDrawing
    public private(set) var added: [MapStroke] = []
    public private(set) var removed: Set<String> = []
    private var undoStack: [Edit] = []
    private var redoStack: [Edit] = []

    enum Edit: Codable, Equatable, Sendable {
        case add(MapStroke)
        case remove([MapStroke])
    }

    public init(base: MapDrawing) { self.base = base }

    /// What the map shows now.
    public var strokes: [MapStroke] {
        let addedIDs = Set(added.map(\.id))
        return base.strokes.filter { !removed.contains($0.id) && !addedIDs.contains($0.id) }
            + added.filter { !removed.contains($0.id) }
    }

    public var hasChanges: Bool { !added.isEmpty || !removed.isEmpty }
    public var canUndo: Bool { !undoStack.isEmpty }
    public var canRedo: Bool { !redoStack.isEmpty }

    public mutating func add(_ stroke: MapStroke) {
        apply(.add(stroke))
        undoStack.append(.add(stroke))
        redoStack.removeAll()
    }

    public mutating func erase(_ ids: Set<String>) {
        let gone = strokes.filter { ids.contains($0.id) }
        guard !gone.isEmpty else { return }
        apply(.remove(gone))
        undoStack.append(.remove(gone))
        redoStack.removeAll()
    }

    public mutating func undo() {
        guard let edit = undoStack.popLast() else { return }
        switch edit {
        case .add(let stroke):
            added.removeAll { $0.id == stroke.id }
            // Already saved: taking it back is an erase the server must hear of.
            if base.strokes.contains(where: { $0.id == stroke.id }) { removed.insert(stroke.id) }
        case .remove(let strokes):
            for stroke in strokes {
                removed.remove(stroke.id)
                // A stroke that came from the server needs nothing more; one
                // added and erased in this sitting comes back as an addition.
                if !base.strokes.contains(where: { $0.id == stroke.id }),
                   !added.contains(where: { $0.id == stroke.id }) {
                    added.append(stroke)
                }
            }
        }
        redoStack.append(edit)
    }

    public mutating func redo() {
        guard let edit = redoStack.popLast() else { return }
        apply(edit)
        undoStack.append(edit)
    }

    private mutating func apply(_ edit: Edit) {
        switch edit {
        case .add(let stroke):
            removed.remove(stroke.id)
            added.removeAll { $0.id == stroke.id }
            if !base.strokes.contains(where: { $0.id == stroke.id }) { added.append(stroke) }
        case .remove(let strokes):
            for stroke in strokes { removed.insert(stroke.id) }
        }
    }

    /// The server now holds `drawing` (a save landed, or another device's did):
    /// this sitting's edits are replayed on top of it. `saved` says the server's
    /// copy already contains them, so there is nothing left to send.
    public mutating func rebase(onto drawing: MapDrawing, saved: Bool = false) {
        base = drawing
        if saved {
            added.removeAll()
            removed.removeAll()
        } else {
            // A stroke the other device already erased stays erased; one this
            // sitting erased that the server no longer has needs no removal.
            let serverIDs = Set(drawing.strokes.map(\.id))
            let addedIDs = Set(added.map(\.id))
            removed = removed.filter { serverIDs.contains($0) || addedIDs.contains($0) }
            added.removeAll { serverIDs.contains($0.id) && !removed.contains($0.id) }
        }
    }

    /// A save of `sent`, an earlier copy of this session, landed as `saved`.
    /// Whatever was drawn, erased or undone while it was in flight is what is
    /// left to send, and the undo history stays.
    public mutating func settle(sent: MapDrawingSession, saved: MapDrawing) {
        let now = strokes
        let nowIDs = Set(now.map(\.id))
        let sentIDs = Set(sent.strokes.map(\.id))
        let savedIDs = Set(saved.strokes.map(\.id))
        base = saved
        // Only strokes this sitting could see: one another device added in
        // the meantime is missing here without having been erased here.
        removed = sentIDs.subtracting(nowIDs).intersection(savedIDs)
        // One that was already here when the save left and isn't in the result
        // was erased by another device, and stays erased.
        added = now.filter { !savedIDs.contains($0.id) && !sentIDs.contains($0.id) }
    }

    /// The session to open a day with: an edit left unsent last time, replayed
    /// onto what the server has now. `server` can be the copy kept for offline,
    /// which may be older than the drawing the edit was made on; replaying onto
    /// that would drop an erase of a stroke it doesn't have yet.
    public static func resume(_ draft: MapDrawingSession?, server: MapDrawing) -> MapDrawingSession {
        guard var draft else { return MapDrawingSession(base: server) }
        if draft.base.revision <= server.revision, draft.base != server { draft.rebase(onto: server) }
        return draft
    }
}

// MARK: Geometry

public enum MapStrokeGeometry {
    /// Ramer–Douglas–Peucker over screen points, so a slow stroke doesn't
    /// store a point per touch sample. The first and last points always stay.
    public static func simplify(_ points: [(x: Double, y: Double, p: Double)], tolerance: Double)
        -> [(x: Double, y: Double, p: Double)] {
        guard points.count > 2 else { return points }
        var keep = [Bool](repeating: false, count: points.count)
        keep[0] = true; keep[points.count - 1] = true
        var stack = [(0, points.count - 1)]
        while let (lo, hi) = stack.popLast() {
            guard hi - lo > 1 else { continue }
            var worst = 0.0, index = lo
            for i in (lo + 1)..<hi {
                let d = distance(points[i], toSegment: points[lo], points[hi])
                if d > worst { worst = d; index = i }
            }
            if worst > tolerance {
                keep[index] = true
                stack.append((lo, index)); stack.append((index, hi))
            }
        }
        return points.indices.filter { keep[$0] }.map { points[$0] }
    }

    /// Distance from `p` to the segment a–b, in the points' own units.
    public static func distance(_ p: (x: Double, y: Double, p: Double),
                                toSegment a: (x: Double, y: Double, p: Double),
                                _ b: (x: Double, y: Double, p: Double)) -> Double {
        let dx = b.x - a.x, dy = b.y - a.y
        let length2 = dx * dx + dy * dy
        var t = length2 == 0 ? 0 : ((p.x - a.x) * dx + (p.y - a.y) * dy) / length2
        t = max(0, min(1, t))
        let cx = a.x + t * dx - p.x, cy = a.y + t * dy - p.y
        return (cx * cx + cy * cy).squareRoot()
    }

    /// Whether a screen point is within `radius` of a stroke drawn through
    /// `line` (already projected to the screen): what the eraser hits.
    public static func hits(_ point: (x: Double, y: Double), line: [(x: Double, y: Double)], radius: Double) -> Bool {
        let p = (x: point.x, y: point.y, p: 0.0)
        if line.count == 1 {
            return hypot(line[0].x - point.x, line[0].y - point.y) <= radius
        }
        for (a, b) in zip(line, line.dropFirst())
        where distance(p, toSegment: (a.x, a.y, 0), (b.x, b.y, 0)) <= radius {
            return true
        }
        return false
    }
}

// MARK: Persistence of unsaved edits

/// An edit not yet confirmed by the server, kept on disk per day so a drawing
/// made with no connection is sent the next time the map is opened.
public struct MapDrawingDrafts: Sendable {
    public let root: URL

    public init(root: URL) { self.root = root }

    private func url(_ day: String) -> URL { root.appendingPathComponent("\(day).json") }

    public func load(_ day: String) -> MapDrawingSession? {
        guard let data = try? Data(contentsOf: url(day)) else { return nil }
        return try? JSONDecoder().decode(MapDrawingSession.self, from: data)
    }

    public func store(_ session: MapDrawingSession, day: String) throws {
        if !session.hasChanges {
            try? FileManager.default.removeItem(at: url(day))
            return
        }
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        try JSONEncoder().encode(session).write(to: url(day), options: .atomic)
    }
}

// MARK: Saving

public enum DrawingSaveResult: Equatable, Sendable {
    case saved(revision: Int, imageUrl: String?)
    /// Another device saved first; this is what the server holds now.
    case conflict(MapDrawing)
}

public protocol MapDrawingAPI {
    func saveDrawing(day: String, revision: Int, strokes: [MapStroke]) async throws -> DrawingSaveResult
}

public enum MapDrawingSync {
    /// Send the sitting's edits, replaying them onto another device's drawing
    /// when the save is refused. Returns the card's new picture URL.
    @discardableResult
    public static func save(_ session: inout MapDrawingSession, day: String, api: MapDrawingAPI,
                            attempts: Int = 3) async throws -> String? {
        guard session.hasChanges else { return nil }
        for _ in 0..<attempts {
            let strokes = session.strokes
            switch try await api.saveDrawing(day: day, revision: session.base.revision, strokes: strokes) {
            case .saved(let revision, let imageUrl):
                session.rebase(onto: MapDrawing(revision: revision, strokes: strokes), saved: true)
                return imageUrl
            case .conflict(let current):
                session.rebase(onto: current)
            }
        }
        throw CaptureError.invalidResponse
    }
}

extension JournalAPI: MapDrawingAPI {
    public func dayGeo(_ day: String) async throws -> DayGeo {
        try JSONDecoder().decode(DayGeo.self, from: await get("api/location/days/\(try Self.dayPath(day))/geo", [:]))
    }

    public func saveDrawing(day: String, revision: Int, strokes: [MapStroke]) async throws -> DrawingSaveResult {
        var req = request("api/location/days/\(try Self.dayPath(day))/drawing", method: "PUT")
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        struct Body: Encodable { let revision: Int; let strokes: [MapStroke] }
        req.httpBody = try JSONEncoder().encode(Body(revision: revision, strokes: strokes))
        let (data, response) = try await session.data(for: req)
        if let http = response as? HTTPURLResponse, http.statusCode == 409 {
            struct Conflict: Decodable { let current: MapDrawing }
            return .conflict(try JSONDecoder().decode(Conflict.self, from: data).current)
        }
        try check(data, response)
        struct Saved: Decodable { let revision: Int; let imageUrl: String? }
        let saved = try JSONDecoder().decode(Saved.self, from: data)
        return .saved(revision: saved.revision, imageUrl: saved.imageUrl)
    }

    static func dayPath(_ day: String) throws -> String {
        let parts = day.split(separator: "-")
        guard day.count == 10, parts.count == 3, parts.allSatisfy({ $0.allSatisfy(\.isNumber) }) else {
            throw CaptureError.invalidID
        }
        return day
    }
}

import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

// Photos inside a chapter or note. The text holds `![](photo:<id>)` where the
// picture sits (backend/writing/photos.py). The editor shows each marker as one
// character with the picture attached, so positions are translated both ways.

public enum WritingPhotos {
    /// What stands for a picture in an editor's text.
    public static let placeholder = "\u{FFFC}"

    public static func marker(_ id: String) -> String { "![](photo:\(id))" }

    /// One marker in a text, in UTF-16 units.
    public struct Found: Equatable, Sendable {
        public let id: String
        public let location: Int
        public let length: Int
    }

    public static func find(_ text: String) -> [Found] {
        guard let pattern = try? NSRegularExpression(pattern: #"!\[\]\(photo:([0-9A-Za-z_-]+)\)"#) else { return [] }
        let source = text as NSString
        return pattern.matches(in: text, range: NSRange(location: 0, length: source.length)).map {
            Found(id: source.substring(with: $0.range(at: 1)), location: $0.range.location, length: $0.range.length)
        }
    }

    /// The text for showing somewhere that can't draw the pictures.
    public static func readable(_ text: String, as word: String = "[photo]") -> String {
        find(text).reversed().reduce(text) { out, photo in
            (out as NSString).replacingCharacters(in: NSRange(location: photo.location, length: photo.length),
                                                  with: word)
        }
    }

    /// Where a position in the stored text is in the editor's.
    public static func displayOffset(_ offset: Int, in text: String) -> Int {
        var removed = 0
        for photo in find(text) {
            if offset >= photo.location + photo.length { removed += photo.length - 1 }
            // Inside a marker: just after its picture.
            else if offset > photo.location { return photo.location - removed + 1 }
            else { break }
        }
        return offset - removed
    }

    /// Where a position in the editor is in the stored text.
    public static func storedOffset(_ offset: Int, in text: String) -> Int {
        var added = 0
        for photo in find(text) {
            if offset <= photo.location - added { break }
            added += photo.length - 1
        }
        return offset + added
    }

    /// Photos put at `offset` of the stored text, each on its own line. Returns
    /// the inserted string and whether the caller's cursor goes after it.
    public static func insertion(_ ids: [String], at offset: Int, in text: String) -> String {
        let source = text as NSString
        let at = min(max(0, offset), source.length)
        let newline: unichar = 10
        let before = at > 0 && source.character(at: at - 1) != newline ? "\n" : ""
        let after = at >= source.length || source.character(at: at) != newline ? "\n" : ""
        return before + ids.map(marker).joined(separator: "\n") + after
    }
}

/// The pictures kept on this phone: new ones until the server has them, and
/// downloaded ones so a chapter shows offline.
public final class WritingPhotoStore: @unchecked Sendable {
    public let root: URL
    private let lock = NSRecursiveLock()

    public init(root: URL) throws {
        self.root = root
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
    }

    public func file(_ id: String) -> URL? {
        WritingStore.isSafe(id) ? root.appendingPathComponent("\(id).jpg") : nil
    }

    public func data(_ id: String) -> Data? { file(id).flatMap { try? Data(contentsOf: $0) } }

    public func keep(_ data: Data, id: String) throws {
        guard let url = file(id) else { throw WritingStoreError.invalidID }
        try data.write(to: url, options: .atomic)
    }

    private func mark(_ id: String) -> URL { root.appendingPathComponent("\(id).upload") }

    /// A picture added here, waiting to go up. Returns its id.
    public func add(_ jpeg: Data, project: String, id: String = ULID.make()) throws -> String {
        lock.lock(); defer { lock.unlock() }
        try keep(jpeg, id: id)
        try Data(project.utf8).write(to: mark(id), options: .atomic)
        return id
    }

    public struct Pending: Equatable, Sendable {
        public let id: String
        public let project: String
    }

    public func pending() -> [Pending] {
        lock.lock(); defer { lock.unlock() }
        let names = (try? FileManager.default.contentsOfDirectory(atPath: root.path)) ?? []
        return names.filter { $0.hasSuffix(".upload") }.sorted().compactMap { name in
            let id = String(name.dropLast(".upload".count))
            guard let data = try? Data(contentsOf: mark(id)), let project = String(data: data, encoding: .utf8)
            else { return nil }
            return Pending(id: id, project: project)
        }
    }

    public func uploaded(_ id: String) {
        lock.lock(); defer { lock.unlock() }
        try? FileManager.default.removeItem(at: mark(id))
    }

    /// Sends what is waiting. A picture the server refuses stays on the phone
    /// but stops being sent; a network failure stops the pass.
    public func push(using transport: WritingPhotoTransport) async throws -> [String] {
        var refused: [String] = []
        for photo in pending() {
            guard let url = file(photo.id), FileManager.default.fileExists(atPath: url.path) else {
                uploaded(photo.id); continue
            }
            do {
                try await transport.uploadWritingPhoto(photo.id, project: photo.project, file: url)
                uploaded(photo.id)
            } catch let refusal as WritingSaveRefusal {
                uploaded(photo.id)
                if case let .refused(message) = refusal { refused.append("A photo couldn't be uploaded: \(message)") }
            }
        }
        return refused
    }
}

public protocol WritingPhotoTransport {
    func uploadWritingPhoto(_ id: String, project: String, file: URL) async throws
}

extension JournalAPI: WritingPhotoTransport {
    public func uploadWritingPhoto(_ id: String, project: String, file: URL) async throws {
        let (body, boundary) = try writeMultipart(fields: [("id", id)], files: [
            MultipartFile(field: "file", filename: "\(id).jpg", contentType: "image/jpeg", source: file)
        ])
        defer { try? FileManager.default.removeItem(at: body) }
        var req = request("api/writing/projects/\(try Self.pathID(project))/photos", method: "POST")
        req.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
        let (data, response) = try await session.upload(for: req, fromFile: body)
        guard let http = response as? HTTPURLResponse else { throw CaptureError.invalidResponse }
        try Self.checkWritingStatus(http.statusCode, data: data)
    }

    public func writingPhoto(_ id: String) async throws -> Data {
        try await get("api/writing/photos/\(try Self.pathID(id))", [:])
    }
}

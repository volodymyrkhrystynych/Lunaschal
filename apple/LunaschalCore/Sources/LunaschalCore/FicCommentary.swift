import Foundation

/// The fic and chapter a journal entry is commentary on, so a saved commentary
/// says where it came from. The server sends ids only (`ficRefs` on the entry);
/// the titles come from the phone's own copy of the library, so a rename never
/// leaves a stale label behind.
public struct FicCommentaryRef: Equatable, Sendable {
    public let ficID: String
    public let chapterID: String?

    public init(ficID: String, chapterID: String?) {
        self.ficID = ficID
        self.chapterID = chapterID
    }

    /// The refs on an entry's replica data, in the order they were made.
    public static func refs(in data: [String: JSONValue]?) -> [FicCommentaryRef] {
        (data?["ficRefs"]?.array ?? []).compactMap { item in
            guard let ficID = item["ficId"]?.string, !ficID.isEmpty else { return nil }
            let chapter = item["chapterId"]?.string
            return FicCommentaryRef(ficID: ficID, chapterID: chapter?.isEmpty == false ? chapter : nil)
        }
    }

    /// The labels for one entry's refs, in order, each once: two chapters of a
    /// fic that isn't downloaded both come out as just the fic's title.
    public static func labels(for refs: [FicCommentaryRef], ficTitles: [String: String],
                              chapterTitles: [String: String]) -> [String] {
        var seen = Set<String>()
        return refs.compactMap { ref in
            label(ficTitle: ficTitles[ref.ficID], chapterTitle: ref.chapterID.flatMap { chapterTitles[$0] })
        }.filter { seen.insert($0).inserted }
    }

    /// "Fic › Chapter", or just the fic when the commentary was on the whole
    /// story or the chapter isn't on this phone. Nil when neither is known.
    public static func label(ficTitle: String?, chapterTitle: String?) -> String? {
        let fic = ficTitle.flatMap { $0.isEmpty ? nil : $0 }
        let chapter = chapterTitle.flatMap { $0.isEmpty ? nil : $0 }
        switch (fic, chapter) {
        case let (fic?, chapter?): return "\(fic) › \(chapter)"
        case let (fic?, nil): return fic
        case let (nil, chapter?): return chapter
        case (nil, nil): return nil
        }
    }
}

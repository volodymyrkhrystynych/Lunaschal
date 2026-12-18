import Foundation
import CSQLite

/// Confine each connection to its owner; a page and its cursor commit together.
/// The library worker uses a separate WAL connection so UI reads remain available.
/// The outbox is independent of the server projection, including during resets.
public final class ReplicaStore {
    private var db: OpaquePointer?
    private let encoder = JSONEncoder()
    private let decoder = JSONDecoder()
    private let transient = unsafeBitCast(-1, to: sqlite3_destructor_type.self)

    public init(url: URL) throws {
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        guard sqlite3_open_v2(url.path, &db, SQLITE_OPEN_READWRITE | SQLITE_OPEN_CREATE | SQLITE_OPEN_FULLMUTEX, nil) == SQLITE_OK else {
            let message = db.map { String(cString: sqlite3_errmsg($0)) } ?? "Could not open database"
            sqlite3_close(db); db = nil
            throw ReplicaError.database(message)
        }
        sqlite3_busy_timeout(db, 5000)
        do {
            try execute("PRAGMA journal_mode=WAL")
            try execute("PRAGMA synchronous=FULL")
            // Only a database that needs migrating takes the write lock: one
            // opened while another connection is writing (a sync page, the
            // library download) would otherwise wait out the busy timeout and
            // fail with "database is locked" just to find nothing to do.
            let opened = Int(try rows("PRAGMA user_version").first?.first ?? "0") ?? 0
            guard opened <= 4 else { throw ReplicaError.database("This database needs a newer app.") }
            if opened < 4 { try transaction {
                // Read under the write lock: three connections open this file,
                // and two that both saw version 3 would both rebuild the index.
                let version = Int(try rows("PRAGMA user_version").first?.first ?? "0") ?? 0
                guard version <= 4 else { throw ReplicaError.database("This database needs a newer app.") }
                try execute("CREATE TABLE IF NOT EXISTS replica_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                try execute("CREATE TABLE IF NOT EXISTS replica_records(collection TEXT NOT NULL,id TEXT NOT NULL,revision INTEGER NOT NULL,deleted INTEGER NOT NULL,payload TEXT,body TEXT,PRIMARY KEY(collection,id))")
                try execute("CREATE TABLE IF NOT EXISTS replica_outbox(id TEXT PRIMARY KEY,operation TEXT NOT NULL,original TEXT NOT NULL,state TEXT NOT NULL DEFAULT 'pending',error TEXT,conflict TEXT)")
                try execute("CREATE TABLE IF NOT EXISTS replica_sweep(collection TEXT NOT NULL,id TEXT NOT NULL,PRIMARY KEY(collection,id))")
                if !(try rows("PRAGMA table_info(replica_records)").contains { $0[1] == "body" }) {
                    try execute("ALTER TABLE replica_records ADD COLUMN body TEXT")
                }
                try execute(Self.createSearch)
                if version < 4 {
                    // Rebuilt from the records rather than copied from the old
                    // `replica_search`, which `maintain` drops off the UI thread.
                    let marks = Array(repeating: "?", count: Self.searchable.count).joined(separator: ",")
                    for row in try rows("SELECT rowid,collection,id,revision,COALESCE(payload,'') FROM replica_records WHERE deleted=0 AND collection IN (\(marks))",
                                        Self.searchable.sorted()) where !row[4].isEmpty {
                        try index(row[0], SyncChange(revision: Int64(row[3])!, collection: row[1], id: row[2], deleted: false,
                                                     data: try decode([String: JSONValue].self, row[4])))
                    }
                }
                // The lookup indexes are not built here: see `buildIndexes`.
                try execute("PRAGMA user_version=4")
            } }
        } catch { sqlite3_close(db); db = nil; throw error }
    }

    deinit { sqlite3_close(db) }

    /// The collections a search box reads through the index: the Journal's
    /// entries and meals, and Study's four lists. The Library's books are matched by
    /// substring in `books` instead. Nothing else is indexed: the old index
    /// held every chapter's text, which no search ever read.
    static let searchable: Set<String> = ["journal_entries", "food_entries", "study_sources", "papers",
                                          "newspaper_frontpages", "wiki_articles"]

    /// Fields kept in `body` rather than `payload`: a chapter's text is most
    /// of its size, and every lookup into the payload (`json_extract`, the
    /// outline, the lookup indexes) would otherwise parse it. `record` puts
    /// them back, so a caller sees the same record either way.
    static let bodyFields: [String: [String]] = ["fic_chapters": ["contentHtml", "contentText"]]

    /// The search index holds no copy of the text, only the index, and its
    /// rows are the records' own rowids, so a record's entry is found
    /// directly. The old one was looked up by `collection` and `id`, columns
    /// FTS5 can't index, so every record a sync page wrote scanned the whole
    /// index: every chapter's text, a hundred times a page. That held the
    /// write lock long enough for the other connections to give up with
    /// "database is locked". `contentless_delete` needs SQLite 3.43; on an
    /// older one (CI's Linux image) the index keeps its own copy of the text,
    /// which is small now that chapters are out of it.
    static var createSearch: String {
        let contentless = sqlite3_libversion_number() >= 3_043_000 ? ",content='',contentless_delete=1" : ""
        return "CREATE VIRTUAL TABLE IF NOT EXISTS replica_find USING fts5(title,body\(contentless))"
    }

    public var epoch: String? { get throws { try value("epoch") } }

    public func cursor(collections: [String]) throws -> String? { try value(scope(collections)) }

    public func isBootstrapped(collections: [String]) throws -> Bool {
        try value("ready:" + scope(collections)) == "1"
    }

    public func resetCursor(collections: [String]) throws {
        try transaction {
            try execute("DELETE FROM replica_meta WHERE key IN (?,?)",
                        [scope(collections), "ready:" + scope(collections)])
        }
    }

    public func resetCursors() throws {
        // Existing records remain readable while a replacement bootstrap runs.
        // Pending edits keep their old epoch and are surfaced as conflicts.
        try execute("DELETE FROM replica_meta WHERE key LIKE 'cursor:%'")
        try execute("DELETE FROM replica_meta WHERE key LIKE 'ready:%'")
    }

    /// Applies one page and returns the collections whose records it changed:
    /// a page of versions this device already holds changes nothing, and the
    /// screens showing those collections need not reload.
    @discardableResult
    public func apply(_ page: SyncPage, startingBootstrap: Bool, expectedCursor: String? = nil) throws -> Set<String> {
        guard page.protocolVersion == 1, ULID.isValid(page.epoch),
              ["bootstrap", "delta"].contains(page.mode), !page.cursor.isEmpty,
              !page.collections.isEmpty, Set(page.collections).count == page.collections.count,
              page.changes.allSatisfy({ page.collections.contains($0.collection) && $0.revision > 0 &&
                  !$0.id.isEmpty && ($0.deleted ? $0.data == nil : $0.data?["id"]?.string == $0.id) }) else {
            throw ReplicaError.invalidPage
        }
        var changed: Set<String> = []
        try transaction {
            // Another connection can reset history while a request is in flight.
            // Validate under the same write transaction as the page commit.
            let previousEpoch = try epoch
            if previousEpoch != page.epoch && !startingBootstrap { throw ReplicaError.needsBootstrap }
            if let expectedCursor, try cursor(collections: page.collections) != expectedCursor {
                throw ReplicaError.needsBootstrap
            }
            if previousEpoch != page.epoch {
                try execute("DELETE FROM replica_meta WHERE key LIKE 'cursor:%'")
                try execute("DELETE FROM replica_meta WHERE key LIKE 'ready:%'")
                try execute("DELETE FROM replica_records")
                try execute("DELETE FROM replica_find")
                try execute("DELETE FROM replica_sweep")
                try execute("UPDATE replica_outbox SET state='conflict',error='Server history changed. Review this saved edit.' WHERE state='pending'")
                try set("epoch", page.epoch)
                changed.formUnion(page.collections)
            } else if startingBootstrap {
                try execute("DELETE FROM replica_meta WHERE key=?", ["ready:" + scope(page.collections)])
                // A complete bootstrap is a replacement for its chosen scope;
                // no unselected records or pending edits are removed. What it
                // replaces is swept when it finishes, not deleted as it starts:
                // a 5 GB library bootstrap used to empty every downloaded fic
                // for the hours it took to reach them again.
                for collection in page.collections {
                    try execute("INSERT OR IGNORE INTO replica_sweep(collection,id) SELECT collection,id FROM replica_records WHERE collection=?", [collection])
                }
            }
            for change in page.changes {
                if try put(change) { changed.insert(change.collection) }
                try repointContinue(after: change)
            }
            try set(scope(page.collections), page.cursor)
            if !page.hasMore {
                try set("ready:" + scope(page.collections), "1")
                for collection in page.collections {
                    if Self.searchable.contains(collection) {
                        for row in try rows("SELECT r.rowid FROM replica_records r JOIN replica_sweep s ON s.collection=r.collection AND s.id=r.id WHERE r.collection=?", [collection]) {
                            try execute("DELETE FROM replica_find WHERE rowid=CAST(? AS INTEGER)", [row[0]])
                        }
                    }
                    try execute("DELETE FROM replica_records WHERE collection=? AND id IN (SELECT id FROM replica_sweep WHERE collection=?)", [collection, collection])
                    if sqlite3_changes(db) > 0 { changed.insert(collection) }
                    try execute("DELETE FROM replica_sweep WHERE collection=?", [collection])
                }
            }
        }
        return changed
    }

    /// Records fetched outside any cursor — one fic, ahead of the library
    /// download. Each is the server's latest revision of that record, so the
    /// bootstrap or delta that reaches it later is a no-op (`put` keeps the
    /// newer revision). A page from another epoch is dropped: those revisions
    /// mean nothing against this replica's history.
    @discardableResult
    public func storePrefetched(_ changes: [SyncChange], epoch: String) throws -> Bool {
        guard changes.allSatisfy({ $0.revision > 0 && !$0.id.isEmpty &&
            ($0.deleted ? $0.data == nil : $0.data?["id"]?.string == $0.id) }) else { throw ReplicaError.invalidPage }
        var stored = false
        try transaction {
            guard try self.epoch == epoch else { return }
            for change in changes { try put(change) }
            stored = true
        }
        return stored
    }

    public func record(collection: String, id: String) throws -> SyncChange? {
        try recordsQuery("WHERE collection=? AND id=?", [collection, id]).first
    }

    public func records(collection: String, query: String = "", limit: Int = 200) throws -> [SyncChange] {
        guard limit > 0 else { throw ReplicaError.invalidPage }
        let (filter, parameters) = recordFilter(collection: collection, query: query)
        return try recordsQuery(filter + " ORDER BY revision DESC,id ASC LIMIT ?", parameters + [String(limit)])
    }

    /// Newest first by when each record was made, rather than by when the
    /// server last changed it: the Journal feed reads as a timeline, and an old
    /// entry edited today belongs where it was written.
    public func newestRecords(collection: String, query: String = "", limit: Int = 200) throws -> [SyncChange] {
        guard limit > 0 else { throw ReplicaError.invalidPage }
        let (filter, parameters) = recordFilter(collection: collection, query: query)
        return try recordsQuery(filter + " ORDER BY \(Self.newestOrder) LIMIT ?", parameters + [String(limit)])
    }

    public func count(collection: String, query: String = "") throws -> Int {
        let (filter, parameters) = recordFilter(collection: collection, query: query)
        return Int(try rows("SELECT COUNT(*) FROM replica_records " + filter, parameters).first?[0] ?? "0") ?? 0
    }

    private func recordFilter(collection: String, query: String) -> (String, [String]) {
        let filter = "WHERE collection=? AND deleted=0"
        guard let terms = Self.matchTerms(query) else { return (filter, [collection]) }
        return (filter + " AND " + Self.matching, [collection, terms])
    }

    /// Every word, as a prefix, quoted so FTS5 reads none of it as syntax.
    static func matchTerms(_ query: String) -> String? {
        let words = query.split(whereSeparator: { $0.isWhitespace })
        guard !words.isEmpty else { return nil }
        return words.map { "\"" + $0.replacingOccurrences(of: "\"", with: "\"\"") + "\"*" }.joined(separator: " AND ")
    }

    /// The records the bound `MATCH` terms find.
    static let matching = "rowid IN (SELECT rowid FROM replica_find WHERE replica_find MATCH ?)"

    /// `relatedRecords(...).count` without reading every payload: a long fic's
    /// chapters are megabytes of text, and this is asked on every book opened.
    /// The payload fields a child record names its parent by, each indexed.
    static let relatedFields = ["ficId", "paperId", "pageId", "entryId", "conversationId"]

    /// The indexed expression for `field`. The path is written into the SQL
    /// rather than bound, because SQLite only uses an expression index for the
    /// identical expression; `field` only ever comes from `relatedFields`.
    static func extract(_ field: String) -> String { "json_extract(payload,'$.\(field)')" }

    private func relatedFilter(_ field: String) throws -> String {
        guard Self.relatedFields.contains(field) else { throw ReplicaError.invalidPage }
        return Self.extract(field)
    }

    /// The journal's timeline order, indexed so the newest entries are read
    /// first rather than every entry sorted on each refresh. Written exactly as
    /// `newestRecords` writes it, or SQLite won't use it.
    static let newestOrder = "\(extract("createdAt")) DESC,id DESC"

    /// Every lookup index `buildIndexes` makes: one per related field, and the
    /// journal's sort.
    static var indexes: [(name: String, columns: String)] {
        relatedFields.map { ("replica_by_\($0)", "collection,\(extract($0))") }
            + [("replica_by_createdAt", "collection,\(extract("createdAt")),id")]
    }

    /// The lookup indexes not yet built, by name.
    public func missingIndexes() throws -> [String] {
        let present = Set(try rows("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='replica_records'").map { $0[0] })
        return Self.indexes.map(\.name).filter { !present.contains($0) }
    }

    /// A record's children (a fic's chapters, an entry's attachments) are
    /// found by a field inside the JSON payload, and these indexes, matching
    /// `relatedFilter` exactly, find them without parsing every record. Building
    /// one reads every record, a whole library's chapter text, so it never runs
    /// when the database opens: build 6 did, at launch, and on an iPad with a
    /// large library the launch watchdog killed the app before it finished,
    /// rolling the index back to be started again on the next launch. Queries
    /// work without them, only slower. One index per statement, so each one
    /// built is kept even if the app is stopped partway through the rest.
    /// No version bump: an older build reads a database with them fine.
    public func buildIndexes(while shouldContinue: () -> Bool = { true }) throws {
        for index in Self.indexes where try missingIndexes().contains(index.name) {
            guard shouldContinue() else { return }
            try execute("CREATE INDEX IF NOT EXISTS \(index.name) ON replica_records(\(index.columns))")
        }
    }

    /// The one-time work an upgraded database still owes, in steps short
    /// enough that no write from the UI waits long on one, and never at launch
    /// (see `buildIndexes`): the old search index is dropped, each chapter's
    /// text moves out of its payload into `body`, then the lookup indexes are
    /// built, over payloads that no longer carry the text. Stops between steps
    /// when `shouldContinue` says so and picks up where it left off next time.
    public func maintain(while shouldContinue: () -> Bool = { true }) throws {
        if shouldContinue(), !(try rows("SELECT 1 FROM sqlite_master WHERE name='replica_search'")).isEmpty {
            try execute("DROP TABLE replica_search")
        }
        var after = "0"
        while shouldContinue() {
            // By rowid from where the last batch ended, so the whole pass reads
            // each record once. `body IS NULL` is answered from the row header.
            let batch = try rows("""
                SELECT rowid,payload FROM replica_records WHERE rowid>CAST(? AS INTEGER) AND collection='fic_chapters'
                AND deleted=0 AND body IS NULL AND payload IS NOT NULL ORDER BY rowid LIMIT 25
                """, [after])
            guard let last = batch.last else { break }
            try transaction {
                for row in batch {
                    let (payload, body) = Self.split("fic_chapters", try decode([String: JSONValue].self, row[1]))
                    try execute("UPDATE replica_records SET payload=?,body=? WHERE rowid=CAST(? AS INTEGER)",
                                [try json(payload), try body.map(json), row[0]])
                }
            }
            after = last[0]
        }
        try buildIndexes(while: shouldContinue)
    }

    /// The fields `bodyFields` holds apart, taken out of `data`.
    static func split(_ collection: String, _ data: [String: JSONValue]) -> ([String: JSONValue], [String: JSONValue]?) {
        guard let fields = bodyFields[collection] else { return (data, nil) }
        var payload = data, body: [String: JSONValue] = [:]
        for field in fields { body[field] = payload.removeValue(forKey: field) }
        return (payload, body)
    }

    /// How SQLite would run `newestRecords`, for the test that keeps it indexed.
    func newestQueryPlan(collection: String) throws -> String {
        try rows("EXPLAIN QUERY PLAN SELECT id FROM replica_records WHERE collection=? AND deleted=0 ORDER BY \(Self.newestOrder) LIMIT 200",
                 [collection]).map { $0.last ?? "" }.joined(separator: "\n")
    }

    /// How SQLite would run `relatedRecords`, for the test that keeps it indexed.
    func relatedQueryPlan(collection: String, field: String, value: String) throws -> String {
        let extract = try relatedFilter(field)
        return try rows("EXPLAIN QUERY PLAN SELECT id FROM replica_records WHERE collection=? AND \(extract)=? AND deleted=0",
                        [collection, value]).map { $0.last ?? "" }.joined(separator: "\n")
    }

    public func relatedCount(collection: String, field: String, value: String) throws -> Int {
        let extract = try relatedFilter(field)
        return Int(try rows("SELECT COUNT(*) FROM replica_records WHERE collection=? AND \(extract)=? AND deleted=0",
                            [collection, value]).first?[0] ?? "0") ?? 0
    }

    /// How many chapters each of these books has on the device, in one pass:
    /// the library list badges a page of books at a time.
    public func chapterCounts(bookIDs: [String]) throws -> [String: Int] {
        var counts: [String: Int] = [:]
        for start in stride(from: 0, to: bookIDs.count, by: 400) {
            let chunk = Array(bookIDs[start..<min(start + 400, bookIDs.count)])
            let marks = Array(repeating: "?", count: chunk.count).joined(separator: ",")
            // Written out literally so an expression index on ficId can serve it.
            for row in try rows("""
                SELECT json_extract(payload,'$.ficId'),COUNT(*) FROM replica_records
                WHERE collection='fic_chapters' AND deleted=0 AND json_extract(payload,'$.ficId') IN (\(marks))
                GROUP BY 1
                """, chunk) { counts[row[0]] = Int(row[1]) ?? 0 }
        }
        return counts
    }

    /// Bytes of record text held for these collections: what downloading the
    /// library put in the database, beside the media files it put on disk.
    public func storedBytes(collections: [String]) throws -> Int64 {
        guard !collections.isEmpty else { return 0 }
        let marks = Array(repeating: "?", count: collections.count).joined(separator: ",")
        return Int64(try rows("""
            SELECT COALESCE(SUM(length(CAST(payload AS BLOB))+COALESCE(length(CAST(body AS BLOB)),0)),0) FROM replica_records
            WHERE deleted=0 AND collection IN (\(marks))
            """, collections).first?[0] ?? "0") ?? 0
    }

    public func relatedRecords(collection: String, field: String, value: String) throws -> [SyncChange] {
        let extract = try relatedFilter(field)
        return try recordsQuery("WHERE collection=? AND \(extract)=? AND deleted=0 ORDER BY revision",
                                [collection, value])
    }

    /// `relatedRecords` for many parents in one pass: the Journal feed draws
    /// every loaded entry's attachments at once.
    public func relatedRecords(collection: String, field: String, values: [String]) throws -> [SyncChange] {
        let extract = try relatedFilter(field)
        var out: [SyncChange] = []
        // Kept well under SQLite's bound-parameter limit.
        for start in stride(from: 0, to: values.count, by: 400) {
            let chunk = Array(values[start..<min(start + 400, values.count)])
            let marks = Array(repeating: "?", count: chunk.count).joined(separator: ",")
            out += try recordsQuery("WHERE collection=? AND \(extract) IN (\(marks)) AND deleted=0 ORDER BY revision",
                                    [collection] + chunk)
        }
        return out
    }

    public func paperPages(paperID: String) throws -> [SyncChange] {
        try relatedRecords(collection: "paper_pages", field: "paperId", value: paperID).sorted {
            let left = $0.data?["position"]?.number ?? 0
            let right = $1.data?["position"]?.number ?? 0
            return left == right ? $0.id < $1.id : left < right
        }
    }

    public func readingPosition(collection: String, id: String, version: String) throws -> Int? {
        guard let saved = try value(readingKey(collection, id)) else { return nil }
        let position = try decode(ReadingPosition.self, saved)
        return position.version == version && position.offset >= 0 ? position.offset : nil
    }

    public func saveReadingPosition(collection: String, id: String, version: String, offset: Int, bookID: String? = nil) throws {
        let key = try readingKey(collection, id)
        guard !version.isEmpty, version.count <= 256, offset >= 0,
              bookID == nil || (collection == "fic_chapters" && ULID.isValid(bookID!)) else {
            throw ReplicaError.invalidEdit
        }
        if let bookID {
            guard let chapter = try record(collection: collection, id: id), !chapter.deleted,
                  chapter.data?["ficId"]?.string == bookID else { throw ReplicaError.invalidEdit }
        }
        try transaction {
            try set(key, json(ReadingPosition(version: version, offset: offset)))
            if let bookID { try set("reading-book:" + bookID, id) }
            if let bookID { try set("reading-book-opened:" + bookID, String(Date().timeIntervalSince1970)) }
        }
    }

    public func lastReadChapter(bookID: String) throws -> SyncChange? {
        guard ULID.isValid(bookID) else { throw ReplicaError.invalidEdit }
        guard let id = try value("reading-book:" + bookID),
              let chapter = try record(collection: "fic_chapters", id: id), !chapter.deleted,
              chapter.data?["ficId"]?.string == bookID else { return nil }
        return chapter
    }

    private func readingKey(_ collection: String, _ id: String) throws -> String {
        guard ["fic_chapters", "fics", "study_sources", "journal_attachments"].contains(collection), ULID.isValid(id) else {
            throw ReplicaError.invalidEdit
        }
        return "reading-position:" + collection + ":" + id
    }

    public func markBookOpened(_ id: String) throws {
        guard ULID.isValid(id), let book = try record(collection: "fics", id: id), !book.deleted else {
            throw ReplicaError.invalidEdit
        }
        try set("reading-book-opened:" + id, String(Date().timeIntervalSince1970))
    }

    public func books(filter: BookFilter, limit: Int = 50) throws -> (records: [SyncChange], count: Int) {
        guard limit > 0 else { throw ReplicaError.invalidPage }
        var clauses = ["collection='fics'", "deleted=0"]
        var args: [String?] = []
        for word in filter.query.split(whereSeparator: { $0.isWhitespace }) {
            let escaped = word.replacingOccurrences(of: "\\", with: "\\\\")
                .replacingOccurrences(of: "%", with: "\\%").replacingOccurrences(of: "_", with: "\\_")
            clauses.append("(json_extract(payload,'$.title') LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM json_each(payload,'$.tags') WHERE value LIKE ? ESCAPE '\\'))")
            args += ["%\(escaped)%", "%\(escaped)%"]
        }
        if !filter.source.isEmpty {
            clauses.append("(json_extract(payload,'$.sourceType')=? OR json_extract(payload,'$.site')=?)")
            args += [filter.source, filter.source]
        }
        let folders = FicLibrary.field("folderIds")
        if filter.folder == "unsorted" {
            clauses.append("NOT EXISTS (SELECT 1 FROM json_each(\(folders)))")
        } else if !filter.folder.isEmpty && filter.folder != FicLibrary.backlogFolder {
            clauses.append("EXISTS (SELECT 1 FROM json_each(\(folders)) WHERE value=?)")
            args.append(filter.folder)
        }
        if filter.folder == FicLibrary.backlogFolder || filter.backlogOnly {
            clauses.append("COALESCE(json_extract(payload,'$.backlog'),0)=1")
        }
        let shelf = "COALESCE(\(FicLibrary.field("shelf")),'reading')"
        switch filter.shelf {
        case FicLibrary.allShelves: break
        case FicLibrary.archivedShelves: clauses.append("\(shelf) IN ('finished','dropped')")
        case FicLibrary.activeShelves, "": clauses.append("\(shelf) NOT IN ('finished','dropped')")
        default:
            clauses.append("\(shelf)=?")
            args.append(filter.shelf)
        }
        let rating = "COALESCE(\(FicLibrary.field("rating")),0)"
        if filter.minRating > 0 {
            clauses.append("\(rating)>=CAST(? AS INTEGER)")
            args.append(String(filter.minRating))
        }
        if filter.unreadOnly { clauses.append("COALESCE(json_extract(payload,'$.unreadCount'),0)>0") }
        if filter.missingHTMLOnly { clauses.append("json_extract(payload,'$.hasSource')=0") }
        if !filter.tag.isEmpty {
            clauses.append("EXISTS (SELECT 1 FROM json_each(payload,'$.tags') WHERE value=?)")
            args.append(filter.tag)
        }
        if !filter.bookmark.isEmpty {
            clauses.append("""
                (EXISTS (SELECT 1 FROM replica_records b WHERE b.collection='fic_bookmarks' AND b.deleted=0
                    AND json_extract(b.payload,'$.ficId')=replica_records.id AND json_extract(b.payload,'$.type')=?
                    AND NOT EXISTS (SELECT 1 FROM replica_outbox d WHERE d.state='pending'
                        AND json_extract(d.operation,'$.collection')='fic_bookmarks'
                        AND json_extract(d.operation,'$.action')='delete'
                        AND json_extract(d.operation,'$.recordId')=b.id))
                OR EXISTS (SELECT 1 FROM replica_outbox o WHERE json_extract(o.operation,'$.collection')='fic_bookmarks'
                    AND json_extract(o.operation,'$.action')='create' AND o.state='pending'
                    AND json_extract(o.operation,'$.data.ficId')=replica_records.id AND json_extract(o.operation,'$.data.type')=?))
                """)
            args += [filter.bookmark, filter.bookmark]
        }
        let whereSQL = "WHERE " + clauses.joined(separator: " AND ")
        let order: String
        switch filter.sort {
        case "recent":
            order = """
                MAX(COALESCE((SELECT CAST(value AS REAL) FROM replica_meta WHERE key='reading-book-opened:' || replica_records.id),0),
                    COALESCE(CAST(strftime('%s',json_extract(payload,'$.lastOpenedAt')) AS REAL),0)) DESC,
                json_extract(payload,'$.updatedAt') DESC,id
                """
        case "added": order = "COALESCE(CAST(strftime('%s',json_extract(payload,'$.createdAt')) AS REAL),0) DESC,id DESC"
        case "title": order = "json_extract(payload,'$.title') COLLATE NOCASE,id"
        case "rating": order = "\(rating) DESC,json_extract(payload,'$.title') COLLATE NOCASE,id"
        default: order = "COALESCE(json_extract(payload,'$.latestActivity'),CAST(strftime('%s',json_extract(payload,'$.createdAt')) AS REAL),0) DESC,id"
        }
        let count = Int(try rows("SELECT COUNT(*) FROM replica_records \(whereSQL)", args).first?[0] ?? "0") ?? 0
        let books = try recordsQuery("\(whereSQL) ORDER BY \(order) LIMIT ?", args + [String(limit)])
        return (try books.map(overlaid), count)
    }

    /// Where opening a book lands, in the desktop reader's order
    /// (`resolveInitialChapter`): the continue bookmark — a pending one
    /// included — at its scroll position, then the chapter this device last
    /// read, then the server's last-read chapter, then the first chapter. A
    /// chapter whose text isn't downloaded is skipped. Nil means no chapter text.
    /// A book's chapters in reading order, without their text: id, title,
    /// position, threadmark category and whether the server kept its post. Enough for a chapter list, its
    /// category tabs, Next/Previous and the resume point,
    /// at a fraction of the cost of decoding every chapter's HTML and text.
    /// The reader loads the one chapter it shows with `record`.
    public func chapterOutline(bookID: String) throws -> [SyncChange] {
        let book = Self.extract("ficId")
        return try rows("""
            SELECT id,revision,json_object('id',id,'ficId',\(book),'title',json_extract(payload,'$.title'),
                'position',json_extract(payload,'$.position'),'wordCount',json_extract(payload,'$.wordCount'),
                'category',json_extract(payload,'$.category'),'sourceUrl',json_extract(payload,'$.sourceUrl'),
                'hasSource',json_extract(payload,'$.hasSource'))
            FROM replica_records WHERE collection='fic_chapters' AND \(book)=? AND deleted=0
            ORDER BY COALESCE(json_extract(payload,'$.position'),0),id
            """, [bookID]).map {
            SyncChange(revision: Int64($0[1])!, collection: "fic_chapters", id: $0[0], deleted: false,
                       data: try decode([String: JSONValue].self, $0[2]))
        }
    }

    /// The `title` of each live record among `ids`, read from its payload only:
    /// a chapter's text lives in `body`, and a feed that labels commentaries by
    /// chapter must not decode whole chapters to do it. Ids not on this device
    /// are simply absent.
    public func titles(collection: String, ids: [String]) throws -> [String: String] {
        let wanted = Array(Set(ids))
        var found: [String: String] = [:]
        // Chunked to stay well under SQLite's bound-parameter limit.
        for start in stride(from: 0, to: wanted.count, by: 500) {
            let chunk = Array(wanted[start..<min(start + 500, wanted.count)])
            let marks = Array(repeating: "?", count: chunk.count).joined(separator: ",")
            let sql = "SELECT id,COALESCE(json_extract(payload,'$.title'),'') FROM replica_records "
                + "WHERE collection=? AND deleted=0 AND id IN (\(marks))"
            for row in try rows(sql, [collection] + chunk) where !row[1].isEmpty {
                found[row[0]] = row[1]
            }
        }
        return found
    }

    public func resumePoint(bookID: String) throws -> (chapter: SyncChange, fraction: Double?)? {
        guard ULID.isValid(bookID) else { throw ReplicaError.invalidEdit }
        let outline = try chapterOutline(bookID: bookID)
        // Only the chosen chapter is read whole.
        func chapter(_ id: String?) throws -> SyncChange? {
            guard let id, outline.contains(where: { $0.id == id }) else { return nil }
            return try record(collection: "fic_chapters", id: id)
        }
        if let mark = try bookmarks(bookID: bookID).first(where: { $0.data?["type"]?.string == "continue" }),
           let target = try chapter(mark.data?["chapterId"]?.string) {
            return (target, mark.data?["scrollPosition"]?.number)
        }
        if let local = try lastReadChapter(bookID: bookID) { return (local, nil) }
        if let server = try chapter(try record(collection: "fics", id: bookID)?.data?["lastReadChapterId"]?.string) {
            return (server, nil)
        }
        return try chapter(outline.first?.id).map { ($0, nil) }
    }

    /// How many books each folder holds, keyed by folder id, with books in no
    /// folder at all under `"unsorted"` and any Backlog under `"backlog"`.
    public func folderCounts() throws -> [String: Int] {
        var counts: [String: Int] = [:]
        for row in try rows("""
            SELECT j.value, COUNT(*) FROM replica_records, json_each(\(FicLibrary.field("folderIds"))) j
            WHERE replica_records.collection='fics' AND replica_records.deleted=0 GROUP BY j.value
            """) { counts[row[0]] = Int(row[1]) ?? 0 }
        counts["unsorted"] = Int(try rows("""
            SELECT COUNT(*) FROM replica_records WHERE collection='fics' AND deleted=0
            AND NOT EXISTS (SELECT 1 FROM json_each(\(FicLibrary.field("folderIds"))))
            """).first?[0] ?? "0") ?? 0
        // Only when there is one: a server or a library without the flag has
        // no Backlog to show, rather than an empty one.
        let backlog = Int(try rows("""
            SELECT COUNT(*) FROM replica_records WHERE collection='fics' AND deleted=0
            AND COALESCE(json_extract(payload,'$.backlog'),0)=1
            """).first?[0] ?? "0") ?? 0
        if backlog > 0 { counts[FicLibrary.backlogFolder] = backlog }
        return counts
    }

    public func bookTags() throws -> [String] {
        try rows("SELECT DISTINCT j.value FROM replica_records r,json_each(r.payload,'$.tags') j WHERE r.collection='fics' AND r.deleted=0 ORDER BY j.value COLLATE NOCASE").map { $0[0] }
    }

    public func bookmarkEdits(bookID: String) throws -> [PendingEdit] {
        try edits().filter { $0.operation.collection == "fic_bookmarks" && $0.original.data?["ficId"]?.string == bookID }
    }

    public func bookmarks(bookID: String) throws -> [SyncChange] {
        var saved = try serverBookmarks(bookID: bookID)
        for edit in try bookmarkEdits(bookID: bookID) where edit.state == "pending" {
            if edit.operation.action == "delete" { saved.removeAll { $0.id == edit.operation.recordId } }
            else {
                if edit.original.data?["type"]?.string == "continue" { saved.removeAll { $0.data?["type"]?.string == "continue" } }
                saved.append(edit.original)
            }
        }
        return saved
    }

    /// The bookmarks as the server last sent them, without edits waiting here.
    private func serverBookmarks(bookID: String) throws -> [SyncChange] {
        var saved = try relatedRecords(collection: "fic_bookmarks", field: "ficId", value: bookID)
        // A continue replacement and its tombstone can arrive on separate pages.
        if let latest = saved.filter({ $0.data?["type"]?.string == "continue" }).max(by: { $0.revision < $1.revision }) {
            saved.removeAll { $0.data?["type"]?.string == "continue" && $0.id != latest.id }
        }
        return saved
    }

    /// A book has one continue point, so a new one replaces any that hasn't
    /// synced yet (or was held as a conflict) rather than waiting for it: the
    /// newest choice is the only one worth sending. It always names the
    /// server's continue point as the one it replaces, never the unsent one.
    public func queueBookmark(chapter: SyncChange, type: String, fraction: Double) throws {
        guard let epoch = try epoch, chapter.collection == "fic_chapters", !chapter.deleted,
              let bookID = chapter.data?["ficId"]?.string, ["favorite", "continue"].contains(type),
              fraction.isFinite, (0...1).contains(fraction) else { throw ReplicaError.invalidEdit }
        let waiting = try bookmarkEdits(bookID: bookID)
        guard type == "continue" || !waiting.contains(where: {
            $0.original.data?["type"]?.string == "favorite" && $0.original.data?["chapterId"]?.string == chapter.id
        }) else { throw ReplicaError.editAlreadyPending }
        let replaced = type == "continue" ? waiting.filter { $0.original.data?["type"]?.string == "continue" } : []
        let previous = type == "continue" ? try serverBookmarks(bookID: bookID).first { $0.data?["type"]?.string == "continue" } : nil
        let id = ULID.make()
        let original = SyncChange(revision: previous?.revision ?? 0, collection: "fic_bookmarks", id: id, deleted: false,
            data: ["id": .string(id), "ficId": .string(bookID), "chapterId": .string(chapter.id),
                   "type": .string(type), "scrollPosition": .number(fraction)])
        let data: [String: JSONValue] = ["ficId": .string(bookID), "chapterId": .string(chapter.id),
            "type": .string(type), "scrollPosition": .number(fraction),
            "previousContinueId": previous.map { .string($0.id) } ?? .null]
        let operation = ReplicaOperation(epoch: epoch, record: original, action: "create", data: data)
        try transaction {
            for edit in replaced { try execute("DELETE FROM replica_outbox WHERE id=?", [edit.id]) }
            try execute("INSERT INTO replica_outbox(id,operation,original) VALUES (?,?,?)",
                        [operation.id, try json(operation), try json(original)])
        }
    }

    public func deleteBookmark(_ bookmark: SyncChange) throws {
        guard let epoch = try epoch, bookmark.collection == "fic_bookmarks", !bookmark.deleted,
              bookmark.revision > 0, let bookID = bookmark.data?["ficId"]?.string else { throw ReplicaError.invalidEdit }
        guard !(try bookmarkEdits(bookID: bookID)).contains(where: {
            $0.operation.recordId == bookmark.id ||
            (bookmark.data?["type"]?.string == "continue" && $0.original.data?["type"]?.string == "continue")
        }) else { throw ReplicaError.editAlreadyPending }
        let operation = ReplicaOperation(epoch: epoch, record: bookmark, action: "delete", data: [:])
        try execute("INSERT INTO replica_outbox(id,operation,original) VALUES (?,?,?)",
                    [operation.id, try json(operation), try json(bookmark)])
    }

    /// Removes a book's continue point once it has been read past, if that
    /// point is in `chapterID`; returns whether it did. Unlike `deleteBookmark`
    /// this works on a point that hasn't synced: the unsent one is dropped,
    /// along with the server's older one it would have replaced, which would
    /// otherwise come back. A point saved at the very end was put there on
    /// purpose, so `reachedEnd` leaves it for the next chapter to clear, and
    /// one held as a conflict stays the user's to resolve.
    @discardableResult
    public func clearContinue(bookID: String, chapterID: String, reachedEnd: Bool) throws -> Bool {
        guard let epoch = try epoch else { throw ReplicaError.invalidEdit }
        guard let mark = try bookmarks(bookID: bookID).first(where: { $0.data?["type"]?.string == "continue" }),
              mark.data?["chapterId"]?.string == chapterID,
              !reachedEnd || (mark.data?["scrollPosition"]?.number ?? 0) < FicLibrary.autoReadFraction else { return false }
        let waiting = try bookmarkEdits(bookID: bookID).filter { $0.original.data?["type"]?.string == "continue" }
        guard waiting.allSatisfy({ $0.state == "pending" && $0.operation.action == "create" }) else { return false }
        let saved = try serverBookmarks(bookID: bookID).first { $0.data?["type"]?.string == "continue" }
        let operation = saved.map { ReplicaOperation(epoch: epoch, record: $0, action: "delete", data: [:]) }
        try transaction {
            for edit in waiting { try execute("DELETE FROM replica_outbox WHERE id=?", [edit.id]) }
            if let operation, let saved {
                try execute("INSERT INTO replica_outbox(id,operation,original) VALUES (?,?,?)",
                            [operation.id, try json(operation), try json(saved)])
            }
        }
        return true
    }

    public func queue(record: SyncChange, data: [String: JSONValue], delete: Bool = false) throws -> ReplicaOperation {
        guard let epoch = try epoch else { throw ReplicaError.needsBootstrap }
        let editable: Set<String>
        switch record.collection {
        case "journal_entries": editable = ["content", "title", "tags"]
        // A meal's words only, and never a delete: the server refuses both.
        case "food_entries" where !delete: editable = FoodSync.editableFields
        // A purchase's words and amount, never a delete: the same server rule.
        case "spending_logs" where !delete: editable = SpendingSync.editableFields
        default: throw ReplicaError.invalidEdit
        }
        guard !record.deleted, (delete ? data.isEmpty : !data.isEmpty), Set(data.keys).isSubset(of: editable) else {
            throw ReplicaError.invalidEdit
        }
        guard !(try edits()).contains(where: { $0.operation.collection == record.collection && $0.operation.recordId == record.id }) else {
            throw ReplicaError.editAlreadyPending
        }
        let operation = ReplicaOperation(epoch: epoch, record: record, action: delete ? "delete" : "update", data: data)
        try execute("INSERT INTO replica_outbox(id,operation,original) VALUES (?,?,?)",
                    [operation.id, try json(operation), try json(record)])
        return operation
    }

    public func edits() throws -> [PendingEdit] {
        try rows("SELECT operation,state,COALESCE(error,''),original,COALESCE(conflict,'') FROM replica_outbox ORDER BY rowid").map {
            PendingEdit(operation: try decode(ReplicaOperation.self, $0[0]), state: $0[1],
                        error: $0[2].isEmpty ? nil : $0[2], original: try decode(SyncChange.self, $0[3]),
                        conflict: $0[4].isEmpty ? nil : try decode(SyncChange.self, $0[4]))
        }
    }

    public func acknowledge(_ operation: ReplicaOperation, reply: OperationReply) throws {
        guard reply.operationId == operation.id, let change = reply.change,
              change.collection == operation.collection, change.id == operation.recordId,
              change.revision >= operation.baseRevision else { throw CaptureError.invalidResponse }
        try transaction {
            try put(change)
            try execute("DELETE FROM replica_outbox WHERE id=?", [operation.id])
            try repointContinue(after: change)
        }
    }

    /// A continue point replaced while its predecessor was already on its way
    /// still names the server's older one, which the predecessor has just
    /// replaced, so it would come back as a conflict. Point it at the one the
    /// server now has instead. A tombstone means the server has none, however
    /// it heard, so whatever named that record replaces nothing.
    private func repointContinue(after change: SyncChange) throws {
        guard change.collection == "fic_bookmarks" else { return }
        if change.deleted {
            for edit in try edits() where isUnsentContinue(edit)
                && edit.operation.data["previousContinueId"]?.string == change.id {
                try rebase(edit, onto: nil)
            }
            return
        }
        guard change.data?["type"]?.string == "continue", let bookID = change.data?["ficId"]?.string else { return }
        for edit in try bookmarkEdits(bookID: bookID) where isUnsentContinue(edit)
            && edit.operation.recordId != change.id && edit.operation.data["previousContinueId"]?.string != change.id {
            try rebase(edit, onto: change)
        }
    }

    private func isUnsentContinue(_ edit: PendingEdit) -> Bool {
        edit.state == "pending" && edit.operation.collection == "fic_bookmarks" && edit.operation.action == "create"
            && edit.original.data?["type"]?.string == "continue"
    }

    private func rebase(_ edit: PendingEdit, onto previous: SyncChange?) throws {
        guard var operation = try JSONSerialization.jsonObject(with: Data(try json(edit.operation).utf8)) as? [String: Any],
              var data = operation["data"] as? [String: Any],
              var original = try JSONSerialization.jsonObject(with: Data(try json(edit.original).utf8)) as? [String: Any]
        else { return }
        data["previousContinueId"] = previous?.id ?? NSNull()
        operation["data"] = data
        operation["baseRevision"] = previous?.revision ?? 0
        original["revision"] = previous?.revision ?? 0
        try execute("UPDATE replica_outbox SET operation=?,original=? WHERE id=?",
                    [String(decoding: try JSONSerialization.data(withJSONObject: operation), as: UTF8.self),
                     String(decoding: try JSONSerialization.data(withJSONObject: original), as: UTF8.self), edit.id])
    }

    public func hold(_ operation: ReplicaOperation, reply: OperationReply, state: String = "conflict") throws {
        try transaction {
            if let current = reply.current { try put(current) }
            // A refused library choice has nothing to review: its book,
            // chapter or folder is gone. Keeping it would only hide it forever.
            // So does a refused bookmark removal: there is nothing of the
            // user's in it, and the server's newer point should simply stand.
            let removal = state == "conflict" && operation.collection == "fic_bookmarks" && operation.action == "delete"
            if removal || FicLibrary.lastWriteWins.contains(operation.collection) {
                try execute("DELETE FROM replica_outbox WHERE id=?", [operation.id])
                return
            }
            try execute("UPDATE replica_outbox SET state=?,error=?,conflict=? WHERE id=?",
                        [state, reply.error ?? "Review this edit", try reply.current.map(json), operation.id])
        }
    }

    /// Explicit user resolution only. Local text remains in the outbox until
    /// either discarded here or a replacement operation is durably queued.
    public func resolve(_ edit: PendingEdit, keepLocal: Bool) throws {
        try transaction {
            if keepLocal {
                guard let current = try record(collection: edit.operation.collection, id: edit.operation.recordId), !current.deleted else {
                    throw ReplicaError.invalidEdit // offer Save as new entry instead
                }
                try execute("DELETE FROM replica_outbox WHERE id=?", [edit.id])
                _ = try queue(record: current, data: edit.operation.data, delete: edit.operation.action == "delete")
            } else { try execute("DELETE FROM replica_outbox WHERE id=?", [edit.id]) }
        }
    }

    /// Whether the record was written: false when this device already held
    /// that revision or a newer one.
    @discardableResult
    private func put(_ change: SyncChange) throws -> Bool {
        // Seen by the server's current history, so a running bootstrap keeps it.
        try execute("DELETE FROM replica_sweep WHERE collection=? AND id=?", [change.collection, change.id])
        // The revision alone: reading the whole record decoded a chapter's text
        // just to compare two numbers.
        let current = try rows("SELECT rowid,revision FROM replica_records WHERE collection=? AND id=?",
                               [change.collection, change.id]).first
        if let current, Int64(current[1])! >= change.revision { return false }
        let (payload, body) = change.data.map { Self.split(change.collection, $0) } ?? (nil, nil)
        // An upsert rather than INSERT OR REPLACE, which deletes the row and
        // gives it a new rowid: the search index is keyed by the rowid.
        try execute("""
            INSERT INTO replica_records(collection,id,revision,deleted,payload,body) VALUES (?,?,?,?,?,?)
            ON CONFLICT(collection,id) DO UPDATE SET revision=excluded.revision,deleted=excluded.deleted,
                payload=excluded.payload,body=excluded.body
            """, [change.collection, change.id, String(change.revision), change.deleted ? "1" : "0",
                  try payload.map(json), try body.map(json)])
        guard Self.searchable.contains(change.collection) else { return true }
        let rowid = current?[0] ?? String(sqlite3_last_insert_rowid(db))
        if current != nil { try execute("DELETE FROM replica_find WHERE rowid=CAST(? AS INTEGER)", [rowid]) }
        if !change.deleted { try index(rowid, change) }
        return true
    }

    /// One record's search entry: its title, and the text a search should
    /// also find it by (an entry's text and tags, an article's summary and text, a meal's
    /// dish, place and notes).
    private func index(_ rowid: String, _ change: SyncChange) throws {
        guard let data = change.data else { return }
        var text = ["content", "rawContent", "description", "summary", "dish", "place", "notes"].compactMap { data[$0]?.string }
        text += data["tags"]?.array?.compactMap(\.string) ?? []
        try execute("INSERT INTO replica_find(rowid,title,body) VALUES (CAST(? AS INTEGER),?,?)",
                    [rowid, change.title, text.joined(separator: "\n")])
    }

    func recordsQuery(_ suffix: String, _ arguments: [String?]) throws -> [SyncChange] {
        try rows("SELECT collection,id,revision,deleted,COALESCE(payload,''),COALESCE(body,'') FROM replica_records \(suffix)", arguments).map {
            var data = $0[4].isEmpty ? nil : try decode([String: JSONValue].self, $0[4])
            if !$0[5].isEmpty, data != nil {
                data!.merge(try decode([String: JSONValue].self, $0[5])) { _, held in held }
            }
            return SyncChange(revision: Int64($0[2])!, collection: $0[0], id: $0[1], deleted: $0[3] == "1", data: data)
        }
    }

    private func scope(_ collections: [String]) -> String { "cursor:" + collections.sorted().joined(separator: ",") }
    private func value(_ key: String) throws -> String? { try rows("SELECT value FROM replica_meta WHERE key=?", [key]).first?.first }
    private func set(_ key: String, _ value: String) throws { try execute("INSERT OR REPLACE INTO replica_meta(key,value) VALUES (?,?)", [key, value]) }
    func json<T: Encodable>(_ value: T) throws -> String { String(decoding: try encoder.encode(value), as: UTF8.self) }
    func decode<T: Decodable>(_ type: T.Type, _ text: String) throws -> T { try decoder.decode(type, from: Data(text.utf8)) }

    func transaction(_ work: () throws -> Void) throws {
        try execute("BEGIN IMMEDIATE")
        do { try work(); try execute("COMMIT") }
        catch { try? execute("ROLLBACK"); throw error }
    }

    func execute(_ sql: String, _ args: [String?] = []) throws { _ = try rows(sql, args) }

    func rows(_ sql: String, _ args: [String?] = []) throws -> [[String]] {
        var statement: OpaquePointer?
        guard sqlite3_prepare_v2(db, sql, -1, &statement, nil) == SQLITE_OK else { throw failure() }
        defer { sqlite3_finalize(statement) }
        for (index, value) in args.enumerated() {
            let result = value.map { sqlite3_bind_text(statement, Int32(index + 1), $0, -1, transient) }
                ?? sqlite3_bind_null(statement, Int32(index + 1))
            guard result == SQLITE_OK else { throw failure() }
        }
        var result: [[String]] = []
        while true {
            let step = sqlite3_step(statement)
            if step == SQLITE_DONE { return result }
            guard step == SQLITE_ROW else { throw failure() }
            result.append((0..<sqlite3_column_count(statement)).map { column in
                sqlite3_column_text(statement, column).map { String(cString: $0) } ?? ""
            })
        }
    }

    private func failure() -> ReplicaError { .database(String(cString: sqlite3_errmsg(db))) }
}

import LunaschalCore
import XCTest
@testable import Lunaschal

/// Refreshes overlap: Daily, the Context page, sync and the foreground all ask.
/// One that finishes late must not bring back a prompt answered meanwhile.
@MainActor
final class JournalContextModelTests: XCTestCase {
    private var root: URL!

    override func setUpWithError() throws {
        root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
    }

    override func tearDownWithError() throws { try? FileManager.default.removeItem(at: root) }

    /// Answers each fetch with the list it held when the fetch began, but only
    /// once `release` is called for it — so the test decides the finishing order.
    private actor Server: JournalContextTransport {
        var prompts: [JournalContextPrompt]
        private var waiting: [CheckedContinuation<Void, Never>] = []
        init(_ prompts: [JournalContextPrompt]) { self.prompts = prompts }

        func journalContextPrompts() async -> [JournalContextPrompt] {
            let snapshot = prompts
            await withCheckedContinuation { waiting.append($0) }
            return snapshot
        }
        func resolveJournalContext(_ id: String, resolution: JournalContextResolution) {
            prompts.removeAll { $0.id == id }
        }
        var pending: Int { waiting.count }
        func release(_ index: Int) { waiting[index].resume() }
    }

    private func prompt(_ id: String) throws -> JournalContextPrompt {
        try JSONDecoder().decode(JournalContextPrompt.self, from: Data(
            "{\"id\":\"\(id)\",\"createdAt\":\"2026-11-16T12:00:00Z\",\"attachments\":[{\"id\":\"a\(id)\",\"kind\":\"image\",\"name\":\"x\",\"position\":0}]}".utf8))
    }

    private func until(_ server: Server, has count: Int) async {
        while await server.pending < count { await Task.yield() }
    }

    func testALateFetchCannotResurrectADismissedPrompt() async throws {
        let first = try prompt("01FIRST"), second = try prompt("01SECOND")
        let server = Server([first, second])
        let model = JournalContextModel(capture: try CaptureModel(store: CaptureStore(root: root)), transport: server)
        // Settle on the full list.
        let initial = Task { await model.refresh() }
        await until(server, has: 1); await server.release(0); await initial.value
        XCTAssertEqual(model.prompts.map(\.id), [first.id, second.id])

        // A fetch starts, then the user dismisses before it answers.
        let stale = Task { await model.refresh() }
        await until(server, has: 2)
        let problem = await model.dismiss(first)
        XCTAssertNil(problem)
        XCTAssertEqual(model.prompts.map(\.id), [second.id])
        await server.release(1); await stale.value
        XCTAssertEqual(model.prompts.map(\.id), [second.id], "the late answer predates the dismissal")
    }

    func testAnOlderFetchFinishingLastDoesNotOverwriteANewerOne() async throws {
        let first = try prompt("01FIRST"), second = try prompt("01SECOND")
        let server = Server([first, second])
        let model = JournalContextModel(capture: try CaptureModel(store: CaptureStore(root: root)), transport: server)
        let older = Task { await model.refresh() }
        await until(server, has: 1)
        await server.resolveJournalContext(first.id, resolution: .init(action: .dismiss))  // answered elsewhere
        let newer = Task { await model.refresh() }
        await until(server, has: 2)
        await server.release(1); await newer.value
        XCTAssertEqual(model.prompts.map(\.id), [second.id])
        await server.release(0); await older.value
        XCTAssertEqual(model.prompts.map(\.id), [second.id])
    }

    /// The Context feed's server: pages of two, by id cursor, and a record of
    /// what each save sent.
    private actor Feed: JournalContextTransport {
        var prompts: [JournalContextPrompt]
        var resolutions: [String: JournalContextResolution] = [:]
        var pagesServed = 0
        init(_ prompts: [JournalContextPrompt]) { self.prompts = prompts }

        func journalContextPrompts() -> [JournalContextPrompt] { prompts }
        func resolveJournalContext(_ id: String, resolution: JournalContextResolution) {
            resolutions[id] = resolution
            prompts.removeAll { $0.id == id }
        }
        func journalContextBacklog(before: String?) -> JournalContextBacklogPage {
            pagesServed += 1
            let rest = before.map { cursor in Array(prompts.drop { $0.id != cursor }.dropFirst()) } ?? prompts
            let page = Array(rest.prefix(2))
            return JournalContextBacklogPage(items: page, next: rest.count > 2 ? page.last?.id : nil)
        }
        func suggestJournalContextCategories(_ id: String, content: String) -> [String] { ["work"] }
    }

    private func run(_ id: String) throws -> JournalContextPrompt {
        try JSONDecoder().decode(JournalContextPrompt.self, from: Data(
            "{\"id\":\"\(id)\",\"attachments\":[],\"calendarEvent\":{\"id\":\"E\(id)\",\"categoryTags\":[]}}".utf8))
    }

    func testTheFeedPagesToTheEndAndAnsweredCardsStayGone() async throws {
        let all = try ["01A", "01B", "01C", "01D", "01E"].map(prompt)
        let server = Feed(all)
        let model = JournalContextModel(capture: try CaptureModel(store: CaptureStore(root: root)), transport: server)
        await model.reloadFeed()
        XCTAssertEqual(model.feed.items.map(\.id), ["01A", "01B"])
        let dismissed = await model.dismiss(all[0])
        XCTAssertNil(dismissed)
        await model.loadMore()
        await model.loadMore()
        XCTAssertEqual(model.feed.items.map(\.id), ["01B", "01C", "01D", "01E"])
        XCTAssertFalse(model.feed.hasMore)
        await model.loadMore()
        let served = await server.pagesServed
        XCTAssertEqual(served, 3, "nothing more is asked for at the end")
        await model.reloadFeed()
        XCTAssertEqual(model.feed.items.map(\.id), ["01B", "01C"])
    }

    /// Pages by number; the first ones may hold nothing the feed can show.
    private actor Pages: JournalContextTransport {
        let pages: [[JournalContextPrompt]]
        var served = 0
        init(_ pages: [[JournalContextPrompt]]) { self.pages = pages }

        func journalContextPrompts() -> [JournalContextPrompt] { [] }
        func resolveJournalContext(_ id: String, resolution: JournalContextResolution) {}
        func journalContextBacklog(before: String?) -> JournalContextBacklogPage {
            let at = before.flatMap(Int.init) ?? 0
            served += 1
            return JournalContextBacklogPage(items: pages[at], next: at + 1 < pages.count ? String(at + 1) : nil)
        }
    }

    func testAPageThatShowsNothingFetchesTheNextOne() async throws {
        let c = try prompt("01C")
        let server = Pages([[], [], [c]])
        let model = JournalContextModel(capture: try CaptureModel(store: CaptureStore(root: root)), transport: server)
        await model.reloadFeed()
        XCTAssertEqual(model.feed.items.map(\.id), ["01C"], "an empty first page is not 'Nothing waiting'")
        XCTAssertFalse(model.feed.hasMore)
        let served = await server.served
        XCTAssertEqual(served, 3)
    }

    func testSavingAScreenshotRunSendsTheConfirmedTags() async throws {
        let screenshots = try run(ULID.make()), plain = try prompt(ULID.make())
        let server = Feed([screenshots, plain])
        let model = JournalContextModel(capture: try CaptureModel(store: CaptureStore(root: root)), transport: server)
        await model.reloadFeed()
        let suggested = await model.suggestCategories(screenshots, text: "Standup")
        XCTAssertEqual(suggested, ["work"])
        let savedRun = await model.save(screenshots, text: " Standup ", categories: ["work", "indoors"])
        XCTAssertNil(savedRun)
        // Tags belong to a screenshot run only; another entry never sends them.
        let savedPlain = await model.save(plain, text: "Lunch", categories: ["family"])
        XCTAssertNil(savedPlain)
        let sent = await server.resolutions
        XCTAssertEqual(sent[screenshots.id]?.content, "Standup")
        XCTAssertEqual(sent[screenshots.id]?.categories, ["work", "indoors"])
        XCTAssertNotNil(sent[plain.id])
        XCTAssertNil(sent[plain.id]?.categories)
        XCTAssertTrue(model.feed.isEmpty)
    }
}

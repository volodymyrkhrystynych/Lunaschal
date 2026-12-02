import Foundation
import LunaschalCore

/// Demo data for the Writing screens, since UI tests run with no server:
/// launched with `-writingFixture`, the screens show two made-up books — one
/// a fanfic with chapters, pinned notes, a note history and discussions holding
/// pending and accepted note cards. They go through a real WritingStore, so what
/// is typed stays on the phone as it would offline. `-writingFixtureKeep` is for
/// a relaunch that should find it there; otherwise each launch starts fresh.
struct WritingFixture {
    static let argument = "-writingFixture"

    static func ifAsked() -> WritingFixture? {
        #if DEBUG
        ProcessInfo.processInfo.arguments.contains(argument) ? WritingFixture() : nil
        #else
        nil
        #endif
    }

    static let keepArgument = "-writingFixtureKeep"

    private static let salt = "01K7WRITINGFIXTUREPROJECT1"
    private static let keeper = "01K7WRITINGFIXTUREPROJECT2"
    private static let mara = "01K7WRITINGFIXTURENOTE0001"

    let projects = [
        WritingProject(id: salt, title: "The Salt Roads",
                       description: "A smuggler story set in the canon's port city, ten years after the war.",
                       gachaEnabled: true, grimoireEnabled: true),
        WritingProject(id: keeper, title: "Notes on lighthouse keeping",
                       description: "A short piece inspired by research on 19th-century lighthouses."),
    ]

    let notes = [
        WritingNote(id: mara, projectId: salt, title: "Mara Vell", docType: "character", pinned: true, content: """
            Nineteen. Raised on the Port Ash docks by her uncle after the war took her parents.

            Owes the harbourmaster a favour she has not paid — and he has not asked for it yet, which frightens her more.

            She swims better than she walks: she grew up diving for what the wrecks left behind, and knows the reef by feel.
            """),
        WritingNote(id: "01K7WRITINGFIXTURENOTE0002", projectId: salt, title: "Harbourmaster Quell",
                    docType: "character", pinned: true, content: """
            Old, patient, corrupt in the quiet way. Keeps a ledger of favours instead of coin.
            In canon he is a minor clerk; here he runs the harbour. This is the story's biggest divergence.
            """),
        WritingNote(id: "01K7WRITINGFIXTURENOTE0003", projectId: salt, title: "Port Ash", docType: "worldbuilding",
                    content: """
            Tide-locked harbour; the reef closes the mouth at low water, so ships come and go twice a day.
            The Harbour Guild licenses every boat. Unlicensed boats run the reef at night.
            """),
        WritingNote(id: "01K7WRITINGFIXTURENOTE0004", projectId: salt, title: "Outline", docType: "outline",
                    content: """
            1. The wreck — Mara finds the sealed ledger in a sunken guild boat.
            2. The favour — Quell finally asks.
            3. The reef run — the night crossing.
            4. The ledger is opened.
            """),
        WritingNote(id: "01K7WRITINGFIXTURENOTE0005", projectId: salt, title: "Open questions", docType: "note",
                    content: "Does Mara's uncle know about the favour? Who sank the guild boat?"),
        WritingNote(id: "01K7WRITINGFIXTURENOTE0006", projectId: keeper, title: "Lyra Ashworth", docType: "character",
                    pinned: true,
                    content: "Forty years a keeper. Speaks little, writes everything down in a ledger she never shows anyone."),
        WritingNote(id: "01K7WRITINGFIXTURENOTE0007", projectId: keeper, title: "Outline", docType: "outline",
                    content: "1. The storm.\n2. What the light found.\n3. The ledger is opened."),
    ]

    let chapters = [
        WritingChapter(id: "01K7WRITINGFIXTURECHAPTER1", projectId: salt, title: "The Wreck", position: 0, content: """
            The guild boat had been down for nine years, and the reef had nearly finished with it.

            Mara came up through the hatch with the ledger against her ribs and no air left to be frightened with.
            """, revision: 2),
        WritingChapter(id: "01K7WRITINGFIXTURECHAPTER2", projectId: salt, title: "The Favour", position: 1,
                       content: "Quell did not look up from his desk when she came in.", revision: 1),
        WritingChapter(id: "01K7WRITINGFIXTURECHAPTER3", projectId: keeper, title: "The Storm", position: 0,
                       content: "The keeper climbs the same stairs every night, and every night they are different.",
                       revision: 1),
    ]

    /// Clears the last run's writing, unless this launch is meant to find it.
    func prepare(root: URL) throws {
        guard !ProcessInfo.processInfo.arguments.contains(Self.keepArgument) else { return }
        try? FileManager.default.removeItem(at: root)
    }

    func seed(_ store: WritingStore) throws {
        guard store.projects().isEmpty else { return }
        for project in projects {
            try store.apply(WritingBundle(project: project, chapters: chapters.filter { $0.projectId == project.id },
                                          notes: notes.filter { $0.projectId == project.id }))
        }
        try store.saveProjects(projects)
        // The lighthouse piece has one chapter that changed on another device
        // while it was being edited here, so the choice can be seen.
        let storm = chapters[2]
        let key = WritingDocumentKey(.chapter, storm.id)
        try store.edit(key, project: storm.projectId, content: "Typed on the phone.")
        try store.refresh(key, project: storm.projectId,
                          server: WritingServerCopy(title: storm.title, content: "Typed on the desktop.", revision: 2))
    }

    private let discussionsByProject = [
        salt: [WritingDiscussion(id: "01K7WRITINGFIXTUREDISCUSS1", title: "Who is Mara?",
                                 writingChapterId: "01K7WRITINGFIXTURECHAPTER1"),
               WritingDiscussion(id: "01K7WRITINGFIXTUREDISCUSS2", title: "Quell vs. canon")],
        keeper: [WritingDiscussion(id: "01K7WRITINGFIXTUREDISCUSS3", title: "The storm night")],
    ]

    var discussions: [WritingDiscussion] { discussionsByProject.values.flatMap { $0 } }

    static let passageDiscussionID = "01K7WRITINGFIXTUREDISCUSS4"

    /// A discussion opened from any selection: the canned one, holding a
    /// rewrite of whatever was highlighted, staged as a card.
    func passageDiscussion(chapter: String, passage: String) -> WritingDiscussion {
        WritingDiscussion(id: Self.passageDiscussionID, title: "Rewrite: \(passage.prefix(40))",
                          writingChapterId: chapter, writingPassage: passage)
    }

    // MARK: Rolls

    static let gachaTiers = [
        GachaTier(name: "bronze", min: 0.1, avg: 1.3, max: 3.3, colour: "#9c7e5a"),
        GachaTier(name: "silver", min: 0.5, avg: 2.3, max: 4.3, colour: "#aed1d1"),
        GachaTier(name: "gold", min: 1.5, avg: 3.3, max: 5.3, colour: "#11d939"),
        GachaTier(name: "divine", min: 6.5, avg: 8.3, max: 10.0, colour: "#ff8c00"),
    ]

    /// What a roll in the fixture lands on, in turn: no server, no lists.
    static let gachaPool = [
        WritingRoll(id: "", system: "gacha", category: "skill", tier: "gold", name: "Iaijutsu", rarity: 3.4,
                    rarityName: "Rare", colour: "#11d939",
                    description: "A refined blade art that strikes as the sword leaves its sheath."),
        WritingRoll(id: "", system: "gacha", category: "item", tier: "gold", name: "Tide Compass", rarity: 4.1,
                    rarityName: "Elite", colour: "#1172d9",
                    description: "Always points to the nearest water deep enough to drown in."),
    ]

    func gachaState(_ project: String) -> GachaState {
        GachaState(enabled: project == Self.salt, tiers: Self.gachaTiers,
                   categories: ["ability", "item", "familiar", "trait", "skill", "random"],
                   counts: ["ability": 1383, "item": 849, "familiar": 460, "trait": 631, "skill": 302],
                   credit: "Chaos Gacha entries by Bronzdeck — github.com/Bronzdeck/ChaosGacha",
                   kept: project == Self.salt ? [WritingRoll(
                    id: "01K7WRITINGFIXTUREROLL0001", system: "gacha", category: "trait", tier: "silver",
                    name: "Reef Lungs", rarity: 2.6, rarityName: "Uncommon", colour: "#aed1d1",
                    description: "You can hold your breath three times longer than anyone you know.",
                    note: "Why Mara dives the wreck alone.")] : [])
    }

    static let grimoireEntries = [
        GrimoireEntry(id: "01K7WRITINGFIXTUREENTRY001", name: "Tidecalling", domain: "Water", cost: 50,
                      description: "Call the tide in or hold it out for a minute."),
        GrimoireEntry(id: "01K7WRITINGFIXTUREENTRY002", name: "Lantern Ward", domain: "Light", cost: 100,
                      description: "A lantern no one outside its light can see.", position: 1),
        GrimoireEntry(id: "01K7WRITINGFIXTUREENTRY003", name: "Starsight", domain: "Cosmic", cost: 600,
                      description: "Navigate by stars that are not in this sky.", position: 2),
    ]

    /// What importing the compendium adds in fixture mode: two of its perks.
    static let compendiumSample = [
        GrimoireEntry(id: "01K7WRITINGFIXTUREENTRY004", name: "Barriers and Shields", domain: "Benevolence", cost: 0,
                      description: "From Lyrical Nanoha.\n\nA barrier against what you cannot dodge.", position: 3),
        GrimoireEntry(id: "01K7WRITINGFIXTUREENTRY005", name: "Heart Container", domain: "Benevolence", cost: 50,
                      description: "From Hyrule Warriors.\n\nOne more heart's worth of life.", position: 4),
    ]

    func grimoireState(_ project: String) -> GrimoireState {
        GrimoireState(
            enabled: project == Self.salt,
            points: GrimoirePoints(words: 3100, rate: 100, bonus: 0, earned: 310, spent: 50, available: 260),
            domains: WritingRolls.domains(Self.grimoireEntries),
            entryCount: Self.grimoireEntries.count,
            importSource: "https://docs.google.com/spreadsheets/d/1wTlbwB1o3STt2TKzc5UbytCarS52hxXICYrRN6f2YLA/edit",
            importCredit: "Celestial Grimoire: A Complete Compendium, Second Edition — sheet by DeAD Scholar (Broovian).",
            kept: project == Self.salt ? [WritingRoll(
                id: "01K7WRITINGFIXTUREROLL0002", system: "grimoire", category: "Water", name: "Tidecalling",
                cost: 50, description: "Call the tide in or hold it out for a minute.",
                entryId: "01K7WRITINGFIXTUREENTRY001")] : [])
    }

    // MARK: Canon

    let canonSources = [
        WritingCanonSource(id: "01K7WRITINGFIXTURECANON001", name: "Salt Roads Wiki", wikiHost: "saltroads.fandom.com",
                           pages: 1204),
        WritingCanonSource(id: "01K7WRITINGFIXTURECANON002", name: "Lighthouse Wiki",
                           wikiHost: "lighthouses.fandom.com", pages: 312),
    ]

    func linkedCanon(_ project: String) -> Set<String> {
        project == Self.salt ? ["01K7WRITINGFIXTURECANON001"] : []
    }

    func canonHits(_ query: String) -> [WritingCanonHit] {
        [WritingCanonHit(id: "01K7WRITINGFIXTURECANON001:7", sourceId: "01K7WRITINGFIXTURECANON001",
                         sourceName: "Salt Roads Wiki", title: "Port Ash › Notable families",
                         snippet: "The Vells were pilots of the harbour for four generations…"),
         WritingCanonHit(id: "01K7WRITINGFIXTURECANON001:12", sourceId: "01K7WRITINGFIXTURECANON001",
                         sourceName: "Salt Roads Wiki", title: "Quell",
                         snippet: "A clerk of the Harbour Guild who records ship arrivals…")]
    }

    func canonArticle(_ id: String) -> WritingCanonArticle? {
        guard let hit = canonHits("").first(where: { $0.id == id }) else { return nil }
        return WritingCanonArticle(id: id, title: hit.title, text: """
            \(hit.snippet.replacingOccurrences(of: "…", with: "."))

            The family's licence was withdrawn after the war, when the Guild took the harbour.
            """, attribution: "Source: saltroads.fandom.com (Fandom wiki), CC BY-SA 3.0.")
    }

    func discussions(for project: String) -> [WritingDiscussion] { discussionsByProject[project] ?? [] }

    func revisions(_ noteID: String) -> [WritingNoteRevision] {
        guard noteID == Self.mara else { return [] }
        let json = """
        [{"id": "01K7WRITINGFIXTUREREVISION2", "title": "Mara Vell", "source": "accept",
          "createdAt": "2026-10-14T18:01:00+00:00",
          "content": "Nineteen. Raised on the Port Ash docks by her uncle after the war took her parents.\\n\\nOwes the harbourmaster a favour she has not paid — and he has not asked for it yet, which frightens her more."},
         {"id": "01K7WRITINGFIXTUREREVISION1", "title": "Mara Vell", "source": "edit",
          "createdAt": "2026-10-13T21:30:00+00:00",
          "content": "Raised on the docks. Owes the harbourmaster a favour she has not paid."}]
        """
        return (try? JSONDecoder().decode([WritingNoteRevision].self, from: Data(json.utf8))) ?? []
    }

    private static func message(_ id: String, _ role: String, _ minute: Int, _ content: String,
                                metadata: String? = nil) -> ChatMessage {
        ChatMessage(id: id, role: role, content: content, metadata: metadata, status: role == "assistant" ? "done" : nil,
                    createdAt: String(format: "2026-10-14T18:%02d:00+00:00", minute))
    }

    func conversation(_ id: String) -> ChatConversation? {
        switch id {
        case "01K7WRITINGFIXTUREDISCUSS1":
            let accepted = #"""
            {"proposals": [{"id": "p0", "kind": "writing_note_update", "status": "accepted",
              "data": {"noteId": "01K7WRITINGFIXTURENOTE0001", "title": "Mara Vell", "mode": "append",
                       "content": "She swims better than she walks: she grew up diving for what the wrecks left behind."}}],
             "steps": [{"tool": "writing_read", "ok": true, "title": "Mara Vell", "kind": "note"},
                       {"tool": "propose_note_update", "ok": true, "arg": "addition to \"Mara Vell\""}]}
            """#
            let pending = #"""
            {"proposals": [
              {"id": "p1", "kind": "writing_note_update", "status": "pending",
               "data": {"noteId": "01K7WRITINGFIXTURENOTE0001", "title": "Mara Vell", "mode": "append",
                        "content": "Her uncle does not know about the favour. She is keeping it from him because he would pay it himself.",
                        "reason": "settled why Mara keeps the favour secret"}},
              {"id": "p2", "kind": "writing_note", "status": "pending",
               "data": {"title": "Tobin Vell", "docType": "character",
                        "content": "Mara's uncle. Ex-guild pilot, lost his licence after the war. Would pay any debt of hers without asking what it was."}}],
             "steps": [{"tool": "writing_search", "ok": true, "arg": "uncle", "count": 2},
                       {"tool": "canon_search", "ok": true, "arg": "Vell family", "count": 3},
                       {"tool": "canon_read", "ok": true, "title": "Port Ash — Notable families"},
                       {"tool": "propose_note_update", "ok": true, "arg": "addition to \"Mara Vell\""},
                       {"tool": "propose_note", "ok": true, "arg": "new character note \"Tobin Vell\""}],
             "thinking": "Canon only mentions the Vells as a pilot family; an uncle who lost his licence fits that."}
            """#
            return ChatConversation(id: id, messages: [
                Self.message("01K7WRITINGFIXTUREMESSAGE1", "user", 0, "What if Mara grew up diving for wrecks?"),
                Self.message("01K7WRITINGFIXTUREMESSAGE2", "assistant", 1, """
                    That gives her a reason to know the reef better than anyone licensed to sail it — and it ties her to \
                    the sunken guild boat in your outline. I've staged it as an addition to her note.
                    """, metadata: accepted),
                Self.message("01K7WRITINGFIXTUREMESSAGE3", "user", 5,
                             "Her uncle shouldn't know about the favour. He'd pay it himself."),
                Self.message("01K7WRITINGFIXTUREMESSAGE4", "assistant", 6, """
                    That works, and it fits canon: the **Vells** are an old pilot family in Port Ash, so an uncle who \
                    lost his licence after the war gives him a reason to feel he owes the harbour something.

                    Two things worth deciding next:
                    - Does Quell *know* the uncle would pay? If so, the favour is really leverage over both of them.
                    - When Mara finds the ledger, is her own name in it?

                    I've staged the secret on Mara's note, and a new note for her uncle.
                    """, metadata: pending),
            ])
        case "01K7WRITINGFIXTUREDISCUSS2":
            let steps = #"""
            {"steps": [{"tool": "canon_search", "ok": true, "arg": "Quell", "count": 2},
                       {"tool": "canon_read", "ok": true, "title": "Quell"}]}
            """#
            return ChatConversation(id: id, messages: [
                Self.message("01K7WRITINGFIXTUREMESSAGE5", "user", 10, "What is Quell in the original?"),
                Self.message("01K7WRITINGFIXTUREMESSAGE6", "assistant", 11, """
                    In canon Quell is a harbour clerk who appears in two chapters and records ship arrivals. Your note \
                    makes him the harbourmaster, which your notes already mark as the main divergence — so I'll treat \
                    yours as the version that counts.
                    """, metadata: steps),
            ])
        case Self.passageDiscussionID:
            let card = #"""
            {"proposals": [{"id": "p3", "kind": "writing_chapter_update", "status": "pending",
              "data": {"chapterId": "01K7WRITINGFIXTURECHAPTER1", "title": "The Wreck", "mode": "replace_passage",
                       "find": "Mara came up through the hatch with the ledger against her ribs and no air left to be frightened with.",
                       "content": "Mara kicked up through the hatch, the ledger pressed flat to her ribs, her lungs too empty to spare any fear.",
                       "reason": "tighter rhythm, and the fear lands at the end"}}],
             "steps": [{"tool": "writing_read", "ok": true, "title": "The Wreck", "kind": "chapter"},
                       {"tool": "propose_chapter_update", "ok": true, "arg": "change to \"The Wreck\""}]}
            """#
            return ChatConversation(id: id, messages: [
                Self.message("01K7WRITINGFIXTUREMESSAGE9", "user", 30, "This sentence feels flat. Can it hit harder?"),
                Self.message("01K7WRITINGFIXTUREMESSAGEA", "assistant", 31, """
                    The image is good; it's the rhythm that sags — "no air left to be frightened with" arrives after \
                    the action is over. Ending on the fear keeps the tension in the sentence. I've staged a version.
                    """, metadata: card),
            ])
        case "01K7WRITINGFIXTUREDISCUSS3":
            return ChatConversation(id: id, messages: [
                Self.message("01K7WRITINGFIXTUREMESSAGE7", "user", 20, "How long would a keeper go without sleep in a storm?"),
                Self.message("01K7WRITINGFIXTUREMESSAGE8", "assistant", 21, """
                    Through the whole storm, usually — the lamp had to be trimmed every few hours. Lyra would likely \
                    write in her ledger between trims to stay awake.
                    """, metadata: #"{"steps": [{"tool": "local_knowledge_search", "ok": true, "arg": "lighthouse keeper storm watch", "count": 4}]}"#),
            ])
        default:
            return nil
        }
    }
}

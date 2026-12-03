import Foundation
import XCTest
@testable import LunaschalCore

final class WritingRollsTests: XCTestCase {
    func testABookFromAnOlderServerHasBothSystemsOff() throws {
        let old = try JSONDecoder().decode(WritingProject.self, from: Data("""
        {"id": "P", "title": "Salt Roads", "dailyWordGoal": 300}
        """.utf8))
        XCTAssertFalse(old.gachaEnabled)
        XCTAssertFalse(old.grimoireEnabled)
        XCTAssertEqual(old.grimoirePointsPer1000, 100)
        XCTAssertEqual(old.gachaFilters, GachaFilters())
    }

    func testABookCarriesItsRollSettingsAndRoundTripsThroughDisk() throws {
        let project = try JSONDecoder().decode(WritingProject.self, from: Data("""
        {"id": "P", "title": "Salt Roads", "gachaEnabled": true, "grimoireEnabled": 1,
         "grimoirePointsPer1000": 50, "grimoireBonusPoints": -5,
         "gachaFilters": {"noNsfw": true}}
        """.utf8))
        XCTAssertTrue(project.gachaEnabled)
        XCTAssertTrue(project.grimoireEnabled)
        XCTAssertEqual(project.grimoirePointsPer1000, 50)
        XCTAssertEqual(project.grimoireBonusPoints, -5)
        XCTAssertEqual(project.gachaFilters, GachaFilters(noNsfw: true))
        let again = try JSONDecoder().decode(WritingProject.self, from: JSONEncoder().encode(project))
        XCTAssertEqual(again, project)
    }

    func testGachaStateSplitsKeptFromRerolled() throws {
        let state = try JSONDecoder().decode(GachaState.self, from: Data("""
        {"enabled": true, "filters": {"noNsfw": false, "noTech": true, "noCharacterFamiliars": false},
         "tiers": [{"name": "gold", "min": 1.5, "avg": 3.3, "max": 5.3, "colour": "#11d939"}],
         "categories": ["ability", "random"], "counts": {"ability": 1383},
         "credit": "Chaos Gacha entries by Bronzdeck",
         "kept": [{"id": "R2", "system": "gacha", "category": "skill", "requestedCategory": "random",
                   "tier": "gold", "name": "Iaijutsu", "rarity": 3.4, "rarityName": "Rare",
                   "colour": "#11d939", "cost": null, "description": "A refined blade art.",
                   "entryId": null, "note": "", "rerolledAt": null, "replacedBy": null, "createdAt": "x"}],
         "rerolled": [{"id": "R1", "system": "gacha", "category": "skill", "tier": "gold",
                       "name": "Intermediate Cooking", "rarity": 2.3, "rarityName": "Uncommon",
                       "rerolledAt": 1700000000, "replacedBy": "R2"}]}
        """.utf8))
        XCTAssertEqual(state.tiers.first?.label, "Gold")
        XCTAssertTrue(state.filters.noTech)
        XCTAssertTrue(state.kept[0].isKept)
        XCTAssertFalse(state.rerolled[0].isKept)
        XCTAssertEqual(state.rerolled[0].replacedBy, "R2")
        XCTAssertEqual(state.kept[0].headline, "Rare Skill")
        XCTAssertEqual(state.kept[0].copyText, "[Iaijutsu]\n|Rarity: Rare Skill|\nA refined blade art.")
    }

    func testGrimoireStateAndItsPoints() throws {
        let state = try JSONDecoder().decode(GrimoireState.self, from: Data("""
        {"enabled": true,
         "points": {"words": 3000, "rate": 100, "bonus": 0, "earned": 300, "spent": 50, "available": 250},
         "domains": [{"name": "Water", "count": 2}, {"name": "Cosmic", "count": 1}],
         "entryCount": 3,
         "importSource": "https://docs.google.com/spreadsheets/d/x/edit",
         "importCredit": "Celestial Grimoire compendium",
         "kept": [{"id": "R1", "system": "grimoire", "category": "Water", "name": "Tidecalling", "cost": 50}],
         "rerolled": []}
        """.utf8))
        XCTAssertEqual(state.points.available, 250)
        XCTAssertEqual(state.domains.map(\.name), ["Water", "Cosmic"])
        XCTAssertEqual(state.entryCount, 3)
        XCTAssertEqual(state.kept[0].headline, "Water · 50 pts")
    }

    func testALocalListSummarisesAndFiltersLikeTheServer() {
        let entries = [GrimoireEntry(id: "E1", name: "Tidecalling", domain: "Water", cost: 50),
                       GrimoireEntry(id: "E2", name: "Starsight", domain: "Cosmic", cost: 600),
                       GrimoireEntry(id: "E3", name: "Undertow", domain: "Water", cost: 80),
                       GrimoireEntry(id: "E4", name: "Loose", domain: "", cost: 1)]
        XCTAssertEqual(WritingRolls.domains(entries),
                       [GrimoireDomain(name: "Water", count: 2), GrimoireDomain(name: "Cosmic", count: 1)])
        XCTAssertEqual(WritingRolls.filter(entries, " water ").map(\.id), ["E1", "E3"])
        XCTAssertEqual(WritingRolls.filter(entries, "STAR").map(\.id), ["E2"])
        XCTAssertEqual(WritingRolls.filter(entries, "").count, 4)
    }

    func testAnImportResultDecodes() throws {
        let result = try JSONDecoder().decode(GrimoireImportResult.self,
                                              from: Data(#"{"added": 2368, "skipped": 1, "total": 2369}"#.utf8))
        XCTAssertEqual(result, GrimoireImportResult(added: 2368, skipped: 1, total: 2369))
    }

    func testThePointsFormulaMatchesTheServers() {
        XCTAssertEqual(WritingRolls.pointsEarned(words: 2500, rate: 100), 250)
        XCTAssertEqual(WritingRolls.pointsEarned(words: 999, rate: 100), 99)
        XCTAssertEqual(WritingRolls.pointsEarned(words: 2000, rate: 50, bonus: 10), 110)
        XCTAssertEqual(WritingRolls.pointsEarned(words: -5, rate: 100), 0)
    }

    func testOnlySetSettingsAreSent() throws {
        let json = try JSONSerialization.jsonObject(
            with: JSONEncoder().encode(WritingRollSettings(grimoireEnabled: true, grimoirePointsPer1000: 75)))
            as? [String: Any]
        XCTAssertEqual(json?.count, 2)
        XCTAssertEqual(json?["grimoireEnabled"] as? Bool, true)
        XCTAssertEqual(json?["grimoirePointsPer1000"] as? Int, 75)
    }

    func testRarityColoursParse() {
        let rgb = WritingRolls.rgb("#11d939")
        XCTAssertEqual(rgb?.red ?? 0, 17.0 / 255, accuracy: 0.001)
        XCTAssertEqual(rgb?.green ?? 0, 217.0 / 255, accuracy: 0.001)
        XCTAssertNil(WritingRolls.rgb("green"))
        XCTAssertNil(WritingRolls.rgb(nil))
    }

    func testACrawlWaitingForTheBrowserSaysSo() throws {
        let sources = try JSONDecoder().decode([WritingCanonSource].self, from: Data("""
        [{"id": "S1", "name": "Salt Roads Wiki", "status": "importing", "pages": 0,
          "progress": {"stage": "pages", "pages": 1200, "waitingForBrowser": true}},
         {"id": "S2", "name": "Other", "status": "importing", "pages": 0,
          "progress": {"stage": "pages", "waitingForBrowser": false, "blocked": "The wiki answered HTTP 403."}}]
        """.utf8))
        XCTAssertEqual(sources[0].summary,
                       "Waiting for the browser extension's Canon tab on the desktop — \(1200.formatted()) pages so far")
        XCTAssertEqual(sources[1].summary, "Blocked: The wiki answered HTTP 403.")
    }
}

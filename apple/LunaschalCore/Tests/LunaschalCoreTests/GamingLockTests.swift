import XCTest
@testable import LunaschalCore

final class GamingLockTests: XCTestCase {
    private func status(_ json: String) throws -> GamingStatus {
        try JSONDecoder().decode(GamingStatus.self, from: Data(json.utf8))
    }

    private let settings = #""settings": {"enabled": true, "days": [0,1,2,3,4], "patterns": ["steam"]}"#

    func testDecodesTheServersShape() throws {
        let s = try status(#"{"day": "2026-11-11", "applies": true, "locked": true, "unlockedAt": null, "method": null, "reason": null, "ratingAtUnlock": null, "workEnd": "17:30", "# + settings + "}")
        XCTAssertTrue(s.locked)
        XCTAssertEqual(s.settings.days, [0, 1, 2, 3, 4])
        XCTAssertEqual(s.summary(), "Locked until you tell the chat you're done with work (work ends 17:30)")
    }

    func testSummaryNamesHowItWasUnlocked() throws {
        let utc = TimeZone(identifier: "UTC")!
        let review = try status(#"{"day": "2026-11-11", "applies": true, "locked": false, "unlockedAt": 1794420000, "method": "review", "ratingAtUnlock": 4, "workEnd": "17:00", "# + settings + "}")
        XCTAssertEqual(review.summary(timeZone: utc), "Unlocked after the review at 18:00 · work ended 17:00")
        let override = try status(#"{"day": "2026-11-11", "applies": true, "locked": false, "unlockedAt": 1794420000, "method": "override", "reason": "Raid night", "# + settings + "}")
        XCTAssertEqual(override.summary(timeZone: utc), "Unlocked without the review at 18:00")
    }

    func testSummaryWhenOffOrNotALockDay() throws {
        let off = try status(#"{"day": "2026-11-14", "applies": false, "locked": false, "settings": {"enabled": false, "days": [], "patterns": []}}"#)
        XCTAssertEqual(off.summary(), "Off")
        let weekend = try status(#"{"day": "2026-11-14", "applies": true, "workday": false, "locked": true, "# + settings + "}")
        XCTAssertEqual(weekend.summary(), "Locked until you tell the chat you want to play")
    }

    func testOverrideReasonNeedsTenCharacters() {
        XCTAssertFalse(GamingStatus.acceptableReason("  bored   "))
        XCTAssertTrue(GamingStatus.acceptableReason("Friends online for a raid"))
    }

    func testUnlockCardLabels() {
        let pending = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "unlock_gaming", "data": {"rating": 4}}"#)!)!
        XCTAssertEqual(pending.headline, "Done with work — unlock games?")
        XCTAssertEqual(pending.acceptLabel, "Unlock gaming")
        let done = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "unlock_gaming", "data": {"rating": 4}, "status": "accepted", "result": {"rating": 3, "pausedInference": true}}"#)!)!
        XCTAssertEqual(done.resolvedLabel, "Games unlocked · today ★★★ · GPU freed")
        let stopped = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "unlock_gaming", "data": {"stopAt": "23:00"}, "status": "accepted", "result": {"rating": 3, "stopAt": "23:00"}}"#)!)!
        XCTAssertEqual(stopped.resolvedLabel, "Games unlocked · today ★★★ · until 23:00")
    }

    private let session = #""session": {"stopAt": "23:00", "playedMinutes": 40, "budgetMinutes": 120, "capMinutes": 300, "remainingMinutes": 80, "limitedBy": "time", "over": false, "overReason": null, "canExtend": true, "extensions": 0}"#

    func testDecodesASessionAndItsChoices() throws {
        let s = try status(#"{"day": "2026-11-11", "applies": true, "workday": true, "locked": false, "method": "review", "# + session
            + #", "choices": [{"kind": "todo", "id": "t1", "title": "Dishes"}, {"kind": "chat_todo", "id": "c1", "title": "Stretch"}], "# + settings + "}")
        XCTAssertEqual(s.session?.budgetMinutes, 120)
        XCTAssertEqual(s.choices, [GamingChoice(kind: "todo", id: "t1", title: "Dishes"),
                                   GamingChoice(kind: "chat_todo", id: "c1", title: "Stretch")])
        XCTAssertEqual(s.summary(), "1 h 20 m left · stop at 23:00")
    }

    func testSessionSummaryOnceItIsOver() throws {
        let used = try status(#"{"day": "2026-11-11", "applies": true, "locked": true, "method": "review", "session": {"stopAt": "23:00", "playedMinutes": 120, "budgetMinutes": 120, "capMinutes": 300, "remainingMinutes": 0, "limitedBy": "time", "over": true, "overReason": "time", "canExtend": true, "extensions": 0}, "# + settings + "}")
        XCTAssertEqual(used.summary(), "Game time used up (2 h)")
        XCTAssertEqual(GamingSession.duration(45), "45 m")
        XCTAssertEqual(GamingSession.duration(180), "3 h")
    }

    func testAServerWithoutSessionsStillDecodes() throws {
        let s = try status(#"{"day": "2026-11-11", "applies": true, "locked": true, "# + settings + "}")
        XCTAssertNil(s.session)
        XCTAssertNil(s.choices)
    }

    func testGamingCardsCarryTheirChoicesAndStopTime() {
        let unlock = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "unlock_gaming", "data": {"rating": 4, "stopAt": null, "choices": [{"kind": "todo", "id": "t1", "title": "Dishes"}]}}"#)!)!
        XCTAssertTrue(unlock.isGamingCard)
        XCTAssertEqual(unlock.gamingChoices, [GamingChoice(kind: "todo", id: "t1", title: "Dishes")])
        XCTAssertFalse(unlock.gamingChoices[0].isDone)
        let paid = ChatProposal(JSONValue.parse(#"{"id": "4", "kind": "extend_gaming", "data": {"choices": [{"kind": "todo", "id": "t1", "title": "Dishes", "done": true}, {"kind": "todo", "id": "t2", "title": "Stretch"}]}}"#)!)!
        XCTAssertEqual(paid.gamingChoices.map(\.isDone), [true, false])
        let started = ChatProposal(JSONValue.parse(#"{"id": "2", "kind": "start_gaming", "data": {"stopAt": "23:00"}, "status": "accepted", "result": {"stopAt": "23:00"}}"#)!)!
        XCTAssertEqual(started.headline, "Start gaming?")
        XCTAssertEqual(started.resolvedLabel, "Games unlocked · until 23:00")
        let more = ChatProposal(JSONValue.parse(#"{"id": "3", "kind": "extend_gaming", "data": {}, "status": "accepted", "result": {"budgetMinutes": 180}}"#)!)!
        XCTAssertEqual(more.acceptLabel, "Another hour")
        XCTAssertEqual(more.resolvedLabel, "Another hour · 3 h today")
    }

    func testRefusalCarriesTheServersMessage() {
        XCTAssertEqual(GamingLockRefusal.message(from: Data(#"{"error": "Games are not locked today"}"#.utf8)),
                       "Games are not locked today")
        XCTAssertNil(GamingLockRefusal.message(from: Data("<html>Bad Gateway</html>".utf8)))
        XCTAssertNil(GamingLockRefusal.message(from: Data(#"{"error": ""}"#.utf8)))
    }

    func testChoicesCarryTheirMinutesAndHabitsAreAKind() {
        let card = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "extend_gaming", "data": {"choices": [{"kind": "habit", "id": "h1", "title": "Stretch", "minutes": 5}, {"kind": "todo", "id": "t1", "title": "Taxes"}]}}"#)!)!
        XCTAssertEqual(card.gamingChoices.map(\.label), ["Stretch · ~5 m", "Taxes"])
        XCTAssertEqual(card.gamingChoices[0].kind, "habit")
    }

    func testTheExerciseAStepCostsDecodesFromTheStatusAndTheCard() throws {
        let s = try status(#"{"day": "2026-11-11", "applies": true, "workday": true, "locked": true, "exercise": {"step": 0, "met": false, "items": [{"name": "squat", "label": "Squat", "target": 20, "done": 12, "met": false}, {"name": "push up", "label": "Push up", "target": 10, "done": 14, "met": true}]}, "# + settings + "}")
        XCTAssertEqual(s.exercise?.items.map(\.line), ["Squat 12/20", "Push up 14/10"])
        XCTAssertEqual(s.exercise?.met, false)
        let card = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "extend_gaming", "data": {"choices": [], "exercise": {"step": 1, "met": true, "items": [{"name": "lunge", "label": "Lunge", "target": 16, "done": 16, "met": true}]}}}"#)!)!
        XCTAssertEqual(card.gamingExercise?.step, 1)
        XCTAssertEqual(card.gamingExercise?.items.first?.name, "lunge")
        let off = ChatProposal(JSONValue.parse(#"{"id": "2", "kind": "start_gaming", "data": {}}"#)!)!
        XCTAssertNil(off.gamingExercise)
    }

    // What the server sends for an exercise's diagram (backend/gaming/library.py).
    private let guideJSON = #"{"id": "goblet-squat", "label": "Goblet squat", "equipment": "dumbbells", "group": "legs", "muscles": "Quads, glutes", "cues": ["Chest tall.", "Knees over toes."], "frames": [{"label": "Start", "head": [50, 20], "neck": [50, 30], "hip": [50, 60], "knee": [50, 80], "ankle": [50, 90], "toe": [56, 90], "elbow": [54, 45], "wrist": [58, 55], "leg2": null, "bell": [58, 55]}, {"label": "Down", "head": [50, 20], "neck": [50, 30], "hip": [50, 60], "knee": [50, 80], "ankle": [50, 90], "toe": [56, 90], "elbow": [54, 45], "wrist": [58, 55], "leg2": {"knee": [40, 80], "ankle": [30, 90], "toe": [36, 90]}, "bell": null}], "headR": 5.5, "bellR": 3.4, "ground": 92}"#

    func testAnExerciseCarriesItsDiagramAndCuesOnTheStatusAndTheCard() throws {
        let s = try status(#"{"day": "2026-11-11", "applies": true, "workday": true, "locked": true, "exercise": {"step": 0, "met": false, "items": [{"name": "goblet squat", "label": "Goblet squat", "target": 12, "done": 0, "met": false, "guide": "# + guideJSON + #"}]}, "# + settings + "}")
        let guide = try XCTUnwrap(s.exercise?.items.first?.guide)
        XCTAssertEqual(guide.cues, ["Chest tall.", "Knees over toes."])
        XCTAssertEqual(guide.frames.map(\.label), ["Start", "Down"])
        XCTAssertEqual(guide.frames[0].wrist, ExercisePoint(x: 58, y: 55))
        XCTAssertNotNil(guide.frames[0].bell)
        XCTAssertNil(guide.frames[0].leg2)
        XCTAssertEqual(guide.frames[1].leg2?.toe, ExercisePoint(x: 36, y: 90))
        XCTAssertNil(guide.frames[1].bell)
        XCTAssertEqual(guide.equipmentLine, "Dumbbells · Quads, glutes")
        XCTAssertEqual(guide.spokenLabel, "Goblet squat: start and down positions")
        let card = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "extend_gaming", "data": {"choices": [], "exercise": {"step": 1, "met": false, "items": [{"name": "goblet squat", "label": "Goblet squat", "target": 12, "done": 0, "met": false, "guide": "# + guideJSON + #"}]}}}"#)!)!
        XCTAssertEqual(card.gamingExercise?.items.first?.guide?.id, "goblet-squat")
    }

    func testAnItemCarriesWhatCountsAndWhatTheCardLogged() throws {
        let card = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "unlock_gaming", "data": {"choices": [], "exercise": {"step": 0, "day": "2026-11-11", "met": false, "items": [{"name": "push up", "label": "Push up", "target": 10, "needed": 8, "done": 9, "met": true, "logged": 9}, {"name": "squat", "label": "Squat", "target": 12, "done": 0, "met": false}]}}}"#)!)!
        let items = try XCTUnwrap(card.gamingExercise?.items)
        XCTAssertEqual(items[0].repsNeeded, 8)
        XCTAssertEqual(items[0].logged, 9)
        XCTAssertEqual(items[0].repsFieldText, "9")
        XCTAssertEqual(items[0].tickReps, 10)
        // Met and logged by the card: the box takes it back.
        XCTAssertEqual(items[0].boxReps, 0)
        XCTAssertEqual(items[1].boxReps, 12)
        // An older server sent neither: the whole target counted, nothing was logged by the card.
        XCTAssertEqual(items[1].repsNeeded, 12)
        XCTAssertNil(items[1].logged)
        XCTAssertEqual(items[1].repsFieldText, "")
    }

    func testSkipPointsDecodeFromTheStatusAndTheCard() throws {
        let s = try status(#"{"day": "2026-11-11", "applies": true, "workday": true, "locked": true, "skips": {"week": "2026-11-09", "allowance": 3, "used": 1, "left": 2, "history": [{"week": "2026-11-09", "allowance": 3, "used": 1}, {"week": "2026-11-02", "allowance": 3, "used": 3}], "reason": "Fewer skips for a while.", "changedAt": 1794437000}, "# + settings + "}")
        XCTAssertEqual(s.skips?.left, 2)
        XCTAssertEqual(s.skips?.history.map(\.used), [1, 3])
        XCTAssertEqual(s.skips?.reason, "Fewer skips for a while.")
        XCTAssertEqual(s.skips?.line, "2 of 3 skip points left this week")
        let card = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "unlock_gaming", "data": {"choices": [], "skips": {"left": 0, "allowance": 1}}}"#)!)!
        XCTAssertEqual(card.gamingSkips, GamingCardSkips(left: 0, allowance: 1))
        XCTAssertEqual(card.gamingSkips?.canSkip, false)
        XCTAssertEqual(card.gamingSkips?.line, "0 of 1 skip point left this week")
        XCTAssertEqual(GamingCardSkips(left: 0, allowance: 0).line, "No skip points this week")
        // A server from before skip points sends neither.
        XCTAssertNil(try status(#"{"day": "2026-11-11", "applies": true, "locked": true, "# + settings + "}").skips)
        XCTAssertNil(ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "unlock_gaming", "data": {}}"#)!)!.gamingSkips)
    }

    func testATickLogsOnlyWhatIsMissingFromTheTarget() {
        // 12 squats already in the workout log, target 20 (16 count): the tick
        // logs the 8 missing, not another 20, so done lands on 20.
        let fromLog = GamingExerciseItem(name: "goblet squat", label: "Goblet squat", target: 20, done: 12,
                                         met: false, needed: 16)
        XCTAssertEqual(fromLog.tickReps, 8)
        XCTAssertEqual(fromLog.boxReps, 8)
        // The card already logged 3 of the 12: it now logs 3 + 8 = 11 in all.
        let partly = GamingExerciseItem(name: "goblet squat", label: "Goblet squat", target: 20, done: 12,
                                        met: false, needed: 16, logged: 3)
        XCTAssertEqual(partly.tickReps, 11)
        // An open box ticks even when the card logged something: it never takes it back.
        XCTAssertEqual(partly.boxReps, 11)
        // Ticked by the workout log alone: the box can do nothing.
        let byLog = GamingExerciseItem(name: "goblet squat", label: "Goblet squat", target: 20, done: 17,
                                       met: true, needed: 16)
        XCTAssertNil(byLog.boxReps)
        // Met and partly from the card: the box takes back what the card logged.
        let ticked = GamingExerciseItem(name: "goblet squat", label: "Goblet squat", target: 20, done: 20,
                                        met: true, needed: 16, logged: 8)
        XCTAssertEqual(ticked.boxReps, 0)
    }

    func testTypedRepsParseAndExplainThemselves() {
        XCTAssertEqual(GamingExerciseItem.reps(from: " 12 "), 12)
        XCTAssertEqual(GamingExerciseItem.reps(from: "0"), 0)
        for bad in ["", "  ", "-3", "1.5", "ten", "1001"] { XCTAssertNil(GamingExerciseItem.reps(from: bad), bad) }
        XCTAssertEqual(GamingExerciseItem.hint(reps: 7, target: 10, needed: 8), "1 short — 8 of 10 counts")
        XCTAssertEqual(GamingExerciseItem.hint(reps: 8, target: 10, needed: 8), "Counts — 8 of 10 is enough")
        XCTAssertEqual(GamingExerciseItem.hint(reps: 10, target: 10, needed: 8), "Right on target")
        XCTAssertEqual(GamingExerciseItem.hint(reps: 14, target: 10, needed: 8), "4 over the target")
    }

    func testAMissingOrUnreadableGuideLeavesTheExerciseUsable() throws {
        let card = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "extend_gaming", "data": {"choices": [], "exercise": {"step": 1, "met": false, "items": [{"name": "plank", "label": "Plank", "target": 1, "done": 0, "met": false, "guide": null}, {"name": "wall sit", "label": "Wall sit", "target": 1, "done": 0, "met": false, "guide": {"id": 3}}, {"name": "dip", "label": "Dip", "target": 8, "done": 0, "met": false}]}}}"#)!)!
        XCTAssertEqual(card.gamingExercise?.items.map(\.name), ["plank", "wall sit", "dip"])
        XCTAssertTrue(card.gamingExercise?.items.allSatisfy { $0.guide == nil } == true)
    }

    func testRequiredHabitsGateTheStatusAndTheCard() throws {
        let s = try status(#"{"day": "2026-11-11", "applies": true, "workday": true, "locked": true, "requiredHabits": [{"kind": "habit", "id": "h1", "title": "Stretch"}, {"kind": "habit", "id": "h2", "title": "Read"}], "# + settings + "}")
        XCTAssertEqual(s.requiredHabits?.map(\.title), ["Stretch", "Read"])
        XCTAssertEqual(s.summary(), "Locked until you tick Stretch, Read")
        let card = ChatProposal(JSONValue.parse(#"{"id": "1", "kind": "start_gaming", "data": {"required": [{"kind": "habit", "id": "h1", "title": "Stretch"}]}}"#)!)!
        XCTAssertEqual(card.gamingRequired, [GamingChoice(kind: "habit", id: "h1", title: "Stretch")])
        let redrawn = ChatProposal(JSONValue.parse(#"{"id": "3", "kind": "unlock_gaming", "data": {"required": [{"kind": "habit", "id": "h1", "title": "Stretch", "done": true}, {"kind": "habit", "id": "h2", "title": "Read"}]}}"#)!)!
        XCTAssertEqual(redrawn.gamingRequired.map(\.isDone), [true, false], "the server marks ticked ones done")
        let none = ChatProposal(JSONValue.parse(#"{"id": "2", "kind": "start_gaming", "data": {}}"#)!)!
        XCTAssertEqual(none.gamingRequired, [])
    }
}

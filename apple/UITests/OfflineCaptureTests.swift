import XCTest
import UIKit

final class OfflineCaptureTests: XCTestCase {
    func testMarkAllChaptersReadRequiresConfirmationAndIncludesOtherCategories() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        let chapters = app.buttons["Chapters"]
        XCTAssertTrue(chapters.waitForExistence(timeout: 10))
        chapters.tap()

        let markAll = app.buttons["book-mark-all-read"]
        XCTAssertTrue(markAll.waitForExistence(timeout: 10))
        let initialProgress = app.staticTexts["2 of 5 chapters read · reacted on 1"]
        XCTAssertTrue(initialProgress.exists)
        markAll.tap()
        let confirmation = app.alerts.buttons.matching(identifier: "confirm-book-mark-all-read").firstMatch
        XCTAssertTrue(app.staticTexts["Are you sure?"].waitForExistence(timeout: 5))
        app.buttons["Cancel"].tap()
        XCTAssertTrue(initialProgress.exists, "Cancelling must leave reading progress unchanged")
        XCTAssertTrue(markAll.isEnabled)

        markAll.tap()
        XCTAssertTrue(confirmation.waitForExistence(timeout: 5))
        confirmation.tap()
        XCTAssertTrue(app.staticTexts["5 of 5 chapters read · reacted on 1"].waitForExistence(timeout: 5))
        XCTAssertFalse(markAll.isEnabled, "Every category is now read")

        let sidestory = app.buttons["chapter-tab-Sidestory"]
        for _ in 0..<6 where !sidestory.isHittable { app.swipeUp() }
        XCTAssertTrue(sidestory.isHittable)
        sidestory.tap()
        let sideRow = app.buttons["chapter-row-01K8BBBBBBBBBBBBBBBBBB0105"]
        XCTAssertTrue(sideRow.waitForExistence(timeout: 5))
        XCTAssertEqual(sideRow.value as? String, "Read", "Mark all includes chapters outside the selected tab")
    }

    func testChapterOrganizationControlsHaveSeparateCompactRows() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        let chapters = app.buttons["Chapters"]
        XCTAssertTrue(chapters.waitForExistence(timeout: 10))
        chapters.tap()

        let shelf = app.buttons["book-shelf-menu"]
        let review = app.buttons["book-review"]
        let folders = app.buttons["Folders"]
        XCTAssertTrue(shelf.waitForExistence(timeout: 10))
        XCTAssertTrue(review.exists)
        XCTAssertLessThan(shelf.frame.height, 80, "Shelf must remain a single compact row")
        XCTAssertLessThan(review.frame.height, 80, "An empty review must remain a single compact row")
        XCTAssertLessThanOrEqual(shelf.frame.maxY, review.frame.minY)
        XCTAssertLessThanOrEqual(review.frame.maxY, folders.frame.minY)
        attach(app, "chapter organization rows")

        shelf.tap()
        let reading = app.buttons["shelf-reading"]
        XCTAssertTrue(reading.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["fic-review-save"].exists)
        reading.tap()
        XCTAssertTrue(shelf.waitForExistence(timeout: 5))

        review.tap()
        XCTAssertTrue(app.buttons["fic-review-save"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["fic-folders-save"].exists)
        app.buttons["Cancel"].tap()
        folders.tap()
        XCTAssertTrue(app.buttons["fic-folders-save"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["fic-review-save"].exists)
    }

    func testJournalContextRecordingSurvivesRelaunchAndQueuesOffline() {
        let app = XCUIApplication()
        let entryID = "01K" + UUID().uuidString.replacingOccurrences(of: "-", with: "").prefix(23)
        app.launchEnvironment["JOURNAL_CONTEXT_RECORDING_ID"] = entryID
        addUIInterruptionMonitor(withDescription: "Microphone") { alert in
            guard alert.buttons["Allow"].exists else { return false }
            alert.buttons["Allow"].tap(); return true
        }
        app.launchArguments.append("-journalContextFixture")
        app.launch()
        openContextPage(app)
        // The oldest of three, on the feed's second page.
        let record = app.buttons["journal-context-record-\(entryID)"]
        XCTAssertTrue(scrollTo(record, in: app))
        record.tap()
        XCTAssertTrue(waitForRecording(app, timeout: settle) { record.label == "Stop" }, "the clip started recording")
        Thread.sleep(forTimeInterval: 1.5)
        record.tap()
        XCTAssertTrue(app.staticTexts["Transcription"].waitForExistence(timeout: settle))
        app.terminate(); app.launch()
        openContextPage(app)
        let save = app.buttons["journal-context-save-\(entryID)"]
        XCTAssertTrue(scrollTo(save, in: app))
        XCTAssertTrue(app.staticTexts["Transcription"].exists)
        save.tap()
        XCTAssertTrue(waitUntilGone(save))
        app.terminate(); app.launch()
        openContextPage(app)
        XCTAssertTrue(app.textViews["journal-context-text-01K00000000000000000000001"].waitForExistence(timeout: settle))
        XCTAssertFalse(scrollTo(save, in: app, swipes: 4), "the queued audio suppresses this prompt across restart")
    }

    func testJournalContextFeedAnswersCardsInPlaceWithConfirmedTags() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalContextFixture")
        app.launch()
        openContextPage(app)
        let runID = "01K00000000000000000000001"
        let audioID = "01K00000000000000000000002"
        let text = app.textViews["journal-context-text-\(runID)"]
        XCTAssertTrue(scrollTo(text, in: app))
        attach(app, "journal context feed")
        text.tap()
        text.typeText("Won with friends")
        // A screenshot run offers its event's tags; the fixture suggests two.
        let suggest = app.buttons["journal-context-suggest-\(runID)"]
        XCTAssertTrue(scrollTo(suggest, in: app))
        suggest.tap()
        let leisure = app.buttons["journal-context-category-\(runID)-leisure"]
        let indoors = app.buttons["journal-context-category-\(runID)-indoors"]
        XCTAssertEqual(XCTWaiter.wait(for: [XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "isSelected == true"), object: indoors)], timeout: settle), .completed)
        XCTAssertTrue(leisure.isSelected)
        XCTAssertTrue(app.staticTexts["journal-context-suggested-\(runID)"].exists)
        attach(app, "suggested tags")
        indoors.tap()
        XCTAssertFalse(indoors.isSelected)
        let save = app.buttons["journal-context-save-\(runID)"]
        XCTAssertTrue(scrollTo(save, in: app))
        save.tap()
        XCTAssertTrue(waitUntilGone(save))
        // The next card is right there, with no sheet to close in between.
        let dismiss = app.buttons["journal-context-dismiss-\(audioID)"]
        XCTAssertTrue(scrollTo(dismiss, in: app))
        XCTAssertFalse(app.buttons["journal-context-suggest-\(audioID)"].exists, "no tags without a screenshot run")
        dismiss.tap()
        XCTAssertTrue(waitUntilGone(dismiss))
        XCTAssertTrue(scrollTo(app.staticTexts["journal-context-end"], in: app))
        app.segmentedControls["journal-page"].buttons["Journal"].tap()
        openContextPage(app)
        XCTAssertTrue(app.staticTexts["journal-context-end"].waitForExistence(timeout: settle))
        XCTAssertFalse(app.textViews["journal-context-text-\(runID)"].exists)
        XCTAssertFalse(app.textViews["journal-context-text-\(audioID)"].exists)
    }

    func testJournalContextSaveFailureKeepsTypedWords() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalContextFixture")
        app.launch()
        openContextPage(app)
        let id = "01K00000000000000000000001"
        let text = app.textViews["journal-context-text-\(id)"]
        XCTAssertTrue(scrollTo(text, in: app))
        text.tap(); text.typeText("fail")
        let save = app.buttons["journal-context-save-\(id)"]
        XCTAssertTrue(scrollTo(save, in: app))
        save.tap()
        XCTAssertTrue(app.staticTexts["journal-context-error-\(id)"].waitForExistence(timeout: settle))
        XCTAssertTrue(save.exists)
        // Scrolled off while reaching Save; the card kept its words.
        for _ in 0..<3 where !reachable(text) { app.swipeDown() }
        XCTAssertEqual(text.value as? String, "fail")
    }

    func testTodaysWordlessEntryIsADailyToDo() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalContextFixture")
        app.launch()
        selectTab(app, "Capture")
        let daily = app.segmentedControls.buttons["Daily"]
        XCTAssertTrue(daily.waitForExistence(timeout: settle))
        daily.tap()
        let todayID = "01K00000000000000000000005"
        let open = app.buttons["daily-context-open-\(todayID)"]
        XCTAssertTrue(open.waitForExistence(timeout: settle))
        XCTAssertTrue(app.staticTexts["1 photo"].exists)
        XCTAssertFalse(app.buttons["daily-context-open-01K00000000000000000000001"].exists,
                       "older entries stay on Journal → Context")
        attach(app, "daily needs context")
        open.tap()
        let text = app.textViews["journal-context-text-\(todayID)"]
        XCTAssertTrue(text.waitForExistence(timeout: settle))
        text.tap(); text.typeText("Lunch with Sam")
        app.swipeUp()
        app.buttons["journal-context-save-\(todayID)"].tap()
        XCTAssertTrue(waitForSheetToClose(app))
        XCTAssertTrue(waitUntilGone(open))
        // The Context page lists today's alongside the backlog.
        openContextPage(app)
        XCTAssertTrue(app.textViews["journal-context-text-01K00000000000000000000001"].waitForExistence(timeout: settle))
        XCTAssertFalse(app.textViews["journal-context-text-\(todayID)"].exists)
    }

    /// Journal → Context, the page to the right of Calendar. Its segment
    /// carries a count while anything is waiting, so it is found by prefix.
    private func openContextPage(_ app: XCUIApplication) {
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: settle))
        let segment = pages.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Context'")).firstMatch
        XCTAssertTrue(segment.waitForExistence(timeout: settle))
        segment.tap()
    }

    private func waitUntilGone(_ element: XCUIElement) -> Bool {
        XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"),
                                                        object: element)], timeout: settle) == .completed
    }

    /// Swipes the Context feed up until `element` can be tapped, which also
    /// scrolls the next page in.
    private func scrollTo(_ element: XCUIElement, in app: XCUIApplication, swipes: Int = 10) -> Bool {
        _ = element.waitForExistence(timeout: swipes > 4 ? 5 : 1)
        for _ in 0..<swipes {
            if reachable(element) { return true }
            app.swipeUp()
            _ = element.waitForExistence(timeout: 1)
        }
        return reachable(element)
    }

    private func waitForSheetToClose(_ app: XCUIApplication) -> Bool {
        let gone = NSPredicate(format: "exists == false")
        return XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: gone,
            object: app.navigationBars["Add journal context"])], timeout: settle) == .completed
    }

    /// How long to wait for the chrome (tabs, the More menu) after a launch or
    /// a navigation. CI's simulators answer each query in seconds, so a 10 s
    /// wait could give up after two looks; waits return as soon as they're met.
    private let settle: TimeInterval = 30

    /// `isHittable` on an element mid-transition (no frame yet) fails the test
    /// outright with "Activation point invalid" rather than returning false.
    private func reachable(_ element: XCUIElement) -> Bool {
        element.exists && !element.frame.isEmpty && element.isHittable
    }

    private func tab(_ app: XCUIApplication, _ name: String) -> XCUIElement {
        if UIDevice.current.userInterfaceIdiom == .phone {
            return app.tabBars.buttons[name]
        }
        // iPad's floating tabs are exposed as cells/other elements, not a TabBar,
        // and each tab appears twice: firstMatch can be the copy that is never
        // hittable. Prefer the one that is, once it shows up.
        let matches = app.descendants(matching: .any).matching(identifier: name)
        let deadline = Date().addingTimeInterval(settle)
        repeat {
            if let visible = matches.allElementsBoundByIndex.first(where: reachable) { return visible }
            RunLoop.current.run(until: Date().addingTimeInterval(0.5))
        } while Date() < deadline && matches.count > 0
        return matches.firstMatch
    }

    private func selectTab(_ app: XCUIApplication, _ name: String,
                           file: StaticString = #filePath, line: UInt = #line) {
        if UIDevice.current.userInterfaceIdiom == .pad {
            for _ in 0..<3 where !reachable(tab(app, name)) {
                let next = app.buttons["Next Page"].firstMatch
                let previous = app.buttons["Previous Page"].firstMatch
                if reachable(next) { next.tap() }
                else if reachable(previous) { previous.tap() }
                else { tab(app, "More").tap() }
            }
        }
        let item = tab(app, name)
        let hittable = NSPredicate(format: "exists == true AND hittable == true")
        guard XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: hittable, object: item)],
                            timeout: settle) == .completed else {
            XCTFail("Tab \(name) did not become tappable", file: file, line: line)
            return
        }
        // A tap during the previous navigation animation can be dropped by UIKit.
        // Retry once only when the requested screen has not appeared.
        for _ in 0..<2 {
            item.tap()
            if app.navigationBars[name == "Draw" ? "Drawings" : name].waitForExistence(timeout: 5) { return }
        }
        XCTFail("Tab \(name) did not open", file: file, line: line)
    }

    // A form's Save, just after typing: on CI's slow simulator the tap can land
    // before Save enables, or be swallowed, and the form stays open with the
    // keyboard up. Wait for it to enable and retry until the form closes.
    private func saveForm(_ app: XCUIApplication, _ title: String,
                          file: StaticString = #filePath, line: UInt = #line) {
        let bar = app.navigationBars[title]
        let save = bar.buttons["Save"]
        _ = XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: NSPredicate(format: "enabled == true"), object: save)],
                           timeout: settle)
        for _ in 0..<3 {
            save.tap()
            if bar.waitForNonExistence(timeout: 5) { return }
        }
        XCTFail("\(title) stayed open after Save", file: file, line: line)
    }

    // A tap while a list is still settling can leave the field unfocused, and
    // typeText then fails outright. Retry the tap until the keyboard is there.
    private func focus(_ field: XCUIElement, file: StaticString = #filePath, line: UInt = #line) {
        let focused = NSPredicate(format: "hasKeyboardFocus == true")
        for _ in 0..<3 {
            field.tap()
            if XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: focused, object: field)],
                              timeout: 3) == .completed { return }
        }
        XCTFail("\(field) did not take keyboard focus", file: file, line: line)
    }

    // iPad destinations are native tabs; its tab bar can page or overflow.
    // iPhone's app More tab keeps whatever was pushed, so pop back first.
    private func openMore(_ app: XCUIApplication, _ name: String,
                          file: StaticString = #filePath, line: UInt = #line) {
        if UIDevice.current.userInterfaceIdiom == .pad {
            selectTab(app, name, file: file, line: line)
            return
        }
        let more = tab(app, "More")
        let hittable = NSPredicate(format: "exists == true AND hittable == true")
        guard XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: hittable, object: more)],
                            timeout: settle) == .completed else {
            XCTFail("More did not become tappable", file: file, line: line)
            return
        }
        let row = app.buttons["more-\(name)"]
        // The menu stays in the tree under a pushed screen, so wait for the row
        // to be tappable, not merely present. As in selectTab, retry a tap that
        // the previous animation swallowed. An expectation can be waited on
        // only once, so each retry gets its own.
        for _ in 0..<2 where !reachable(row) {
            more.tap()
            let back = app.navigationBars.buttons["More"]
            if back.waitForExistence(timeout: 2) { back.tap() }
            _ = XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: hittable, object: row)], timeout: 3)
        }
        if !reachable(row) {
            _ = XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: hittable, object: row)], timeout: 5)
        }
        XCTAssertTrue(reachable(row), "No \(name) in More", file: file, line: line)
        // The row turns hittable while the pop back to the menu is still
        // animating, and a tap then is dropped (seen on CI's slower iPad
        // simulator). Retry until the screen opens, as selectTab does.
        for _ in 0..<3 {
            row.tap()
            if app.navigationBars[name].waitForExistence(timeout: 5) { return }
        }
        XCTFail("\(name) did not open from More", file: file, line: line)
    }

    func testBottomBarIsCaptureJournalChatTodoMore() {
        guard UIDevice.current.userInterfaceIdiom == .phone else { return }
        let app = XCUIApplication()
        app.launch()
        for name in ["Capture", "Journal", "Chat", "Todo", "More"] {
            XCTAssertTrue(tab(app, name).waitForExistence(timeout: 10), "Missing tab \(name)")
        }
        XCTAssertFalse(tab(app, "Library").exists)
        XCTAssertFalse(tab(app, "Settings").exists)
        selectTab(app, "Chat")
        XCTAssertTrue(app.textFields["chat-input"].waitForExistence(timeout: 5))
        selectTab(app, "Todo")
        XCTAssertTrue(app.buttons["todo-add"].waitForExistence(timeout: 5))
        // The mic sits beside it; with no server it says so instead of recording.
        let mic = app.buttons["todo-dictate"]
        XCTAssertTrue(mic.waitForExistence(timeout: 5))
        mic.tap()
        XCTAssertTrue(app.staticTexts["todo-dictation-notice"].waitForExistence(timeout: 5))
        openMore(app, "Library")
        // The workout log is Capture's Workout page, not a More row.
        XCTAssertFalse(app.buttons["more-Workout log"].exists)
        openMore(app, "Settings")
        XCTAssertTrue(app.buttons["Library downloads"].waitForExistence(timeout: 5))
    }

    // The fixture's reply staged names for two screenshot runs on one card.
    // Each run is editable and can be left out; with no server, accepting
    // keeps the card open with its edits rather than collapsing it.
    func testChatNamesScreenshotRunsOnOneCard() {
        let app = XCUIApplication()
        app.launchArguments.append("-chatFixture")
        app.launch()
        selectTab(app, "Chat")
        XCTAssertTrue(app.staticTexts["Rename these screenshots?"].waitForExistence(timeout: 5))
        let flights = "2026-10-28 18:04–18:41 · 6 shots"
        let lenses = "2026-10-27 21:10–21:32 · 3 shots"
        XCTAssertTrue(app.staticTexts[flights].exists)
        XCTAssertEqual(app.textFields["Name for \(flights)"].value as? String, "Comparing flights to Lviv")

        app.buttons["Leave out \(lenses)"].tap()
        XCTAssertFalse(app.textFields["Name for \(lenses)"].waitForExistence(timeout: 1))
        // The last run can't be left out: Dismiss already means "none of these".
        XCTAssertFalse(app.buttons["Leave out \(flights)"].exists)

        app.buttons["chat-card-accept"].tap()
        XCTAssertTrue(app.staticTexts["Connect to your server to save this."].waitForExistence(timeout: 5))
        XCTAssertTrue(app.textFields["Name for \(flights)"].exists)
    }

    func testAwayProfileOpensFromSettingsWithoutAServer() {
        let app = XCUIApplication()
        app.launch()
        openMore(app, "Settings")
        let link = app.buttons["settings-away"]
        for _ in 0..<6 where !link.isHittable { app.swipeUp() }
        link.tap()
        XCTAssertTrue(app.staticTexts["away-problem"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.switches["away-enabled"].exists, "no switch without knowing how it stands")
    }

    // Folding an expanded to-do takes its title field away, so an edit still
    // in the field has to be saved by the fold. With no server, the attempt
    // shows as the notice a rename gives offline.
    func testFoldingAChatTodoSavesItsEditedTitle() {
        let app = XCUIApplication()
        app.launchArguments.append("-chatFixture")
        app.launch()
        selectTab(app, "Chat")
        let bar = app.buttons["chat-todos"]
        XCTAssertTrue(bar.waitForExistence(timeout: 5))
        bar.tap()
        // The row is a button while there is more to show, so its text is too.
        let notes = app.descendants(matching: .any)["Ask about the wire fee"].firstMatch
        XCTAssertTrue(notes.waitForExistence(timeout: 5))
        let title = app.descendants(matching: .any)
            .matching(NSPredicate(format: "value BEGINSWITH %@", "Call the bank")).firstMatch
        XCTAssertFalse(title.exists, "folded, the title is text")
        notes.tap()
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        title.tap()
        app.typeText(" today")
        XCTAssertFalse(app.staticTexts["Connect to your server to change to-dos."].exists)
        notes.tap()
        XCTAssertTrue(app.staticTexts["Connect to your server to change to-dos."].waitForExistence(timeout: 5))
        XCTAssertTrue(title.waitForNonExistence(timeout: 5), "the row folded")
    }

    func testThePhoneStaysPortraitWhenTurned() throws {
        try XCTSkipIf(UIDevice.current.userInterfaceIdiom != .phone)
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(tab(app, "Capture").waitForExistence(timeout: 10))
        XCUIDevice.shared.orientation = .landscapeLeft
        addTeardownBlock { XCUIDevice.shared.orientation = .portrait }
        sleep(1)
        let window = app.windows.firstMatch.frame
        XCTAssertGreaterThan(window.height, window.width, "the iPhone app does not rotate: \(window)")
        XCTAssertTrue(tab(app, "Capture").isHittable)
    }

    func testIPadDestinationsOpenWithoutAnAppMoreMenu() throws {
        try XCTSkipIf(UIDevice.current.userInterfaceIdiom != .pad)
        let app = XCUIApplication()
        app.launch()
        for name in ["Study", "Draw", "Library", "Jobs", "Learning", "Settings"] {
            openMore(app, name)
            XCTAssertFalse(app.buttons["more-Library"].exists)
            XCTAssertFalse(app.buttons["more-Settings"].exists)
            XCTAssertFalse(app.navigationBars["More"].exists)
        }
        XCTAssertTrue(app.buttons["Library downloads"].waitForExistence(timeout: 5))
    }

    func testPlacesOpensOfflineAndSaysEditsNeedTheServer() {
        let app = XCUIApplication()
        app.launch()
        openMore(app, "Places")
        // The cached snapshot: nothing set yet, and nothing to make Home.
        XCTAssertTrue(app.staticTexts["Home & Work"].waitForExistence(timeout: 5)
                      || app.staticTexts["HOME & WORK"].waitForExistence(timeout: 1))
        let home = app.descendants(matching: .any)["places-home"]
        XCTAssertTrue(home.waitForExistence(timeout: 5))
        XCTAssertTrue("\(home.label) \(home.value ?? "")".contains("Not set"), "Home row: \(home.label)")
        XCTAssertFalse(app.buttons["places-assign"].isEnabled, "Set Home or Work needs a place with a pin")

        app.buttons["places-add"].tap()
        let name = app.textFields["place-name"]
        XCTAssertTrue(name.waitForExistence(timeout: 5))
        name.tap()
        name.typeText("Home")
        let latitude = app.textFields["place-latitude"]
        latitude.tap()
        latitude.typeText("43.6677")
        let save = app.buttons["place-save"]
        // Half a pin is not a pin.
        XCTAssertFalse(save.isEnabled)
        let longitude = app.textFields["place-longitude"]
        longitude.tap()
        longitude.typeText("-79.3948")
        XCTAssertTrue(save.isEnabled)
        save.tap()
        // No server in UI tests: the edit is refused, and says why.
        XCTAssertTrue(app.alerts["Places"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.alerts["Places"].staticTexts["Connect to your server to change places."].exists)
    }

    func testLearningOpensFromMoreAndAsksForTheServer() {
        let app = XCUIApplication()
        app.launch()
        openMore(app, "Learning")
        // Review, Queue and Browse all need the server; without one the
        // screen says so rather than showing an empty deck.
        XCTAssertTrue(app.segmentedControls["learning-page"].waitForExistence(timeout: 5))
        for page in ["Review", "Queue", "Browse"] {
            XCTAssertTrue(app.segmentedControls["learning-page"].buttons[page].exists, "Missing \(page)")
        }
        XCTAssertTrue(app.staticTexts["Learning needs your server"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["learning-check"].exists)
    }

    private func snapshot(_ app: XCUIApplication, _ name: String) {
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }

    /// The whole review against `-learningFixture`'s stand-in server: answer
    /// one card, flip the rest, see the grade land, rate them all; then the
    /// queue's duplicate prompt and the browser.
    func testLearningReviewsTheFixtureDeck() {
        let app = XCUIApplication()
        app.launchArguments.append("-learningFixture")
        app.launch()
        openMore(app, "Learning")

        let field = app.textFields["learning-answer"]
        XCTAssertTrue(field.waitForExistence(timeout: settle), "No card to answer")
        XCTAssertTrue(app.staticTexts["Card 1 of 6"].exists)
        snapshot(app, "1-answer")
        focus(field)
        field.typeText("It runs code on the main thread")
        app.buttons["learning-check"].tap()
        XCTAssertTrue(app.staticTexts["Card 2 of 6"].waitForExistence(timeout: 5))
        for _ in 0..<5 { app.buttons["learning-flip"].tap(); RunLoop.current.run(until: Date().addingTimeInterval(0.5)) }

        XCTAssertTrue(app.staticTexts["Result 1 of 6"].waitForExistence(timeout: 5))
        // The stand-in grades about a second after the answer: one of two claims.
        XCTAssertTrue(app.staticTexts["Partly right."].waitForExistence(timeout: 10), "The grade never landed")
        snapshot(app, "2-result")
        app.buttons["learning-rate-Good"].tap()
        for n in 2...6 {
            XCTAssertTrue(app.staticTexts["Result \(n) of 6"].waitForExistence(timeout: 5))
            app.buttons["learning-rate-Easy"].tap()
        }
        XCTAssertTrue(app.staticTexts["All caught up!"].waitForExistence(timeout: 5))

        app.segmentedControls["learning-page"].buttons.element(boundBy: 1).tap()
        let approve = app.buttons["Approve"].firstMatch
        XCTAssertTrue(approve.waitForExistence(timeout: 5))
        snapshot(app, "3-queue")
        app.swipeUp()
        app.buttons.matching(identifier: "Approve").element(boundBy: 2).tap()
        XCTAssertTrue(app.staticTexts["Similar card exists"].waitForExistence(timeout: 5), "No duplicate prompt")
        snapshot(app, "4-duplicate")
        app.buttons["Keep both"].tap()

        // An approved card is due at once, so it's back on Review's count.
        XCTAssertTrue(app.segmentedControls["learning-page"].buttons["Review (1)"].waitForExistence(timeout: 5),
                      "The approved card isn't due")
        app.segmentedControls["learning-page"].buttons["Browse"].tap()
        XCTAssertTrue(app.staticTexts["#concurrency"].waitForExistence(timeout: 5), "Browse is empty")
        snapshot(app, "5-browse")
    }

    /// Retiring takes a card out of the sitting on both passes: the deck
    /// shrinks while answering, and a result being rated moves to the next.
    func testLearningCardsCanBeRetiredDuringReview() {
        let app = XCUIApplication()
        app.launchArguments.append("-learningFixture")
        app.launch()
        openMore(app, "Learning")

        XCTAssertTrue(app.textFields["learning-answer"].waitForExistence(timeout: settle), "No card to answer")
        XCTAssertTrue(app.staticTexts["Card 1 of 6"].exists)
        let retire = app.buttons["learning-retire"]
        for _ in 0..<4 where !reachable(retire) { app.swipeUp() }
        retire.tap()
        let confirm = app.buttons["Retire"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 5), "No confirmation")
        snapshot(app, "retire-confirm")
        confirm.tap()
        XCTAssertTrue(app.staticTexts["Card 1 of 5"].waitForExistence(timeout: 5), "The retired card is still in the deck")

        for _ in 0..<5 { app.buttons["learning-flip"].tap(); RunLoop.current.run(until: Date().addingTimeInterval(0.5)) }
        XCTAssertTrue(app.staticTexts["Result 1 of 5"].waitForExistence(timeout: 5))
        for _ in 0..<4 where !reachable(retire) { app.swipeUp() }
        retire.tap()
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        confirm.tap()
        XCTAssertTrue(app.staticTexts["Result 1 of 4"].waitForExistence(timeout: 5), "The result didn't move on")

        // Retired cards leave the deck's count and the browser.
        app.segmentedControls["learning-page"].buttons["Browse"].tap()
        XCTAssertTrue(app.staticTexts["Due"].firstMatch.waitForExistence(timeout: 5))
    }

    /// A notebook saved For review comes up as a card with no back side: its
    /// pages one under another, then the ratings at the end of the scroll.
    func testLearningReviewCardIsReadThenRated() {
        let app = XCUIApplication()
        app.launchArguments += ["-learningFixture", "-learningReviewCard"]
        app.launch()
        openMore(app, "Learning")

        let card = app.scrollViews["learning-review-card"]
        XCTAssertTrue(card.waitForExistence(timeout: settle), "The review card didn't come first")
        XCTAssertTrue(app.staticTexts["Card 1 of 7"].exists)
        XCTAssertTrue(app.staticTexts["Fern life cycle"].exists)
        XCTAssertFalse(app.textFields["learning-answer"].exists, "A review card has nothing to answer")
        XCTAssertFalse(app.buttons["learning-flip"].exists)
        XCTAssertTrue(app.images["learning-review-page-1"].waitForExistence(timeout: 10), "The first page didn't load")
        snapshot(app, "review-card-top")

        // The ratings are below the last page.
        let good = app.buttons["learning-rate-Good"]
        for _ in 0..<8 where !reachable(good) { card.swipeUp() }
        XCTAssertTrue(app.images["learning-review-page-3"].exists, "Not every page is in the scroll")
        XCTAssertTrue(reachable(good), "No ratings at the end of the pages")
        snapshot(app, "review-card-ratings")
        good.tap()

        // Rated in place: on to an ordinary card, still answered as before.
        XCTAssertTrue(app.textFields["learning-answer"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Card 2 of 7"].exists)
    }

    /// Speech mode is switched in Settings, and an answer given with it on
    /// comes back with a summary to read aloud and a Replay button.
    func testLearningSpeechModeIsASettingAndOffersReplay() {
        let app = XCUIApplication()
        app.launchArguments.append("-learningFixture")
        app.launch()
        openMore(app, "Settings")
        let toggle = app.switches["settings-learning-speech"]
        for _ in 0..<6 where !reachable(toggle) { app.swipeUp() }
        XCTAssertTrue(toggle.waitForExistence(timeout: 5), "No speech mode switch in Settings")
        if (toggle.value as? String) != "1" { toggle.switches.firstMatch.tap() }
        XCTAssertEqual(toggle.value as? String, "1")

        openMore(app, "Learning")
        let field = app.textFields["learning-answer"]
        XCTAssertTrue(field.waitForExistence(timeout: settle))
        focus(field)
        field.typeText("It runs code on the main thread")
        app.buttons["learning-check"].tap()
        XCTAssertTrue(app.staticTexts["Card 2 of 6"].waitForExistence(timeout: 5))
        for _ in 0..<5 { app.buttons["learning-flip"].tap(); RunLoop.current.run(until: Date().addingTimeInterval(0.5)) }
        XCTAssertTrue(app.buttons["learning-replay"].waitForExistence(timeout: 10), "No read-aloud for a speech-mode answer")
        snapshot(app, "speech-mode-result")
        // A flipped card has nothing to read.
        app.buttons["learning-rate-Good"].tap()
        XCTAssertTrue(app.staticTexts["Result 2 of 6"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["learning-replay"].exists)
    }

    /// The location trail is switched on in Settings, which asks iOS for
    /// location, and the section then says what the answer means: recording,
    /// or what is still missing for Always and how to get there.
    func testLocationTrailAsksForLocationAndExplainsTheAnswer() {
        let app = XCUIApplication()
        app.resetAuthorizationStatus(for: .location)
        app.launch()
        openMore(app, "Settings")
        let toggle = app.switches["settings-location-trail"]
        for _ in 0..<6 where !reachable(toggle) { app.swipeUp() }
        XCTAssertTrue(toggle.waitForExistence(timeout: 5), "No location trail switch in Settings")
        // Settings survive between runs on one simulator; start from off.
        if (toggle.value as? String) == "1" { toggle.switches.firstMatch.tap() }
        XCTAssertEqual(toggle.value as? String, "0")
        toggle.switches.firstMatch.tap()

        // The Capture tab asks for While Using at launch, and XCTest's own
        // interruption handler may already have answered that; iOS then holds
        // the Always upgrade back until the app uses location in the
        // background. So a prompt here is possible, not certain.
        // The switch reads iOS's answer, which arrives after the prompt is
        // answered, and on a slow simulator the prompt itself can take longer
        // than 5 seconds to appear. Reading the value at once failed with "0".
        // Keep answering a prompt that shows up until the switch says on.
        let alert = XCUIApplication(bundleIdentifier: "com.apple.springboard").alerts.firstMatch
        let on = NSPredicate(format: "value == '1'")
        for _ in 0..<4 {
            if XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: on, object: toggle)], timeout: 4) == .completed { break }
            guard alert.exists else { continue }
            let allow = ["Allow While Using App", "Change to Always Allow", "Allow"]
                .map { alert.buttons[$0] }.first(where: \.exists)
            (allow ?? alert.buttons.element(boundBy: 1)).tap()
        }

        XCTAssertEqual(toggle.value as? String, "1")
        let outcome = NSPredicate(format:
            "label CONTAINS 'choose Always' OR label CONTAINS 'Choose Always' OR label CONTAINS 'low-power mode'")
        XCTAssertTrue(app.staticTexts.containing(outcome).firstMatch.waitForExistence(timeout: 10),
                      "The section doesn't say what the permission means for the trail")
        snapshot(app, "location-trail-settings")
    }

    func testDailyLogsWeightAndCaloriesWithoutAServer() {
        let app = XCUIApplication()
        app.launch()
        // Entry is the page the tab opens on.
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
        let daily = app.segmentedControls.buttons["Daily"]
        XCTAssertTrue(daily.exists)
        daily.tap()
        // Weather heads the page, whether or not this simulator has a forecast cached.
        XCTAssertTrue(app.staticTexts["Weather"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Sleep · past 7 nights"].exists)
        for _ in 0..<5 where !app.buttons["Take selfie"].exists && !app.buttons["Retake selfie"].exists { app.swipeUp() }
        XCTAssertTrue(app.buttons["Take selfie"].waitForExistence(timeout: 5)
                      || app.buttons["Retake selfie"].exists)

        // The simulator keeps earlier runs' logs, so use values only this run wrote.
        // A non-zero tenth: the app shows 70.0 as "70".
        let weight = "\(Int.random(in: 50..<99)).\(Int.random(in: 1...9))"
        // Letters only: a name ending in digits would rightly parse as its count.
        let meal = "Oats " + String((0..<6).map { _ in "ABCDEFGHJKMNPQRSTVWXYZ".randomElement()! })
        let field = app.textFields["Body weight"]
        for _ in 0..<5 where !field.isHittable { app.swipeUp() }
        field.tap()
        field.typeText(weight)
        // A tap while the number pad is still rising can be dropped; retry once.
        let log = app.buttons["Log weight"]
        log.tap()
        if !app.staticTexts["\(weight) kg"].waitForExistence(timeout: 3), log.isEnabled { log.tap() }
        XCTAssertTrue(app.staticTexts["\(weight) kg"].waitForExistence(timeout: 5))

        // One line, as on the desktop: no count at the end is refused, and a
        // trailing count becomes the calories.
        // Below the fold under the weather card, and a lazy Form leaves
        // off-screen rows out of the tree until they are scrolled to.
        let line = app.textFields["Calories"]
        for _ in 0..<5 where !line.exists { app.swipeUp() }
        line.tap()
        // The line is kept as a draft, so an earlier run may have left text in it.
        let leftover = (line.value as? String) ?? ""
        if leftover != line.placeholderValue, !leftover.isEmpty {
            line.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: leftover.count))
        }
        // Return submits like Add does. (A tap on Add straight after typing is
        // sometimes dropped on iPad while the keyboard settles.)
        line.typeText(meal + "\n")
        let refusal = app.staticTexts["End the line with a calorie count, e.g. \"rice and chicken 600\""]
        // CI's simulator sometimes drops the Return, so fall back to Add as the weight row does.
        let add = app.buttons["Add calories"]
        if !refusal.waitForExistence(timeout: 3), add.isEnabled { add.tap() }
        XCTAssertTrue(refusal.waitForExistence(timeout: 5))
        line.tap()
        line.typeText(", ~321")
        XCTAssertTrue(app.staticTexts["\(meal) — 321 kcal"].waitForExistence(timeout: 5))
        app.buttons["Add calories"].tap()
        XCTAssertTrue(app.staticTexts[meal].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["321 kcal"].exists)

        app.terminate()
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
        app.segmentedControls.buttons["Daily"].tap()
        for _ in 0..<5 where !app.staticTexts["\(weight) kg"].exists { app.swipeUp() }
        XCTAssertTrue(app.staticTexts["\(weight) kg"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Saved on this device · Waiting to sync"].exists)
        for _ in 0..<5 where !app.staticTexts[meal].isHittable { app.swipeUp() }
        XCTAssertTrue(app.staticTexts[meal].exists)
        let mealRow = app.staticTexts[meal]
        // Swipe across the row, not the short label (which can stop short of
        // revealing the action after the taller sleep card moves the layout).
        let row = mealRow.coordinate(withNormalizedOffset: CGVector(dx: 0, dy: 0.5))
        row.withOffset(CGVector(dx: 260, dy: 0)).press(forDuration: 0.05, thenDragTo: row)
        if app.buttons["Delete"].exists { app.buttons["Delete"].tap() }
        XCTAssertTrue(app.staticTexts[meal].waitForNonExistence(timeout: settle))
        app.terminate()
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: settle))
        app.segmentedControls.buttons["Daily"].tap()
        let calories = app.textFields["Calories"]
        for _ in 0..<5 where !calories.exists { app.swipeUp() }
        XCTAssertTrue(calories.exists)
        XCTAssertFalse(app.staticTexts[meal].exists, "A deleted calorie entry stays gone after relaunch")
        app.segmentedControls.buttons["Entry"].tap()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 5))
    }

    func testReturningToCaptureAlwaysOpensEntryAndDailyShowsItsCount() {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
        let daily = app.segmentedControls.buttons["Daily"]
        XCTAssertTrue(daily.exists)
        XCTAssertNotNil(daily.label.range(of: #"^Daily, [0-3] remaining$"#, options: .regularExpression))
        daily.tap()
        XCTAssertTrue(app.staticTexts["Weather"].waitForExistence(timeout: 5))
        app.tabBars.buttons["Journal"].tap()
        app.tabBars.buttons["Capture"].tap()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.segmentedControls.buttons["Entry"].isSelected)
        daily.tap()
        XCTAssertTrue(app.staticTexts["Weather"].waitForExistence(timeout: 5))
    }

    func testSleepWeekSelectsNightsAndSurvivesOfflineRelaunch() {
        let app = XCUIApplication()
        app.launchArguments = ["-sleepWeekFixture"]
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
        app.segmentedControls.buttons["Daily"].tap()
        XCTAssertTrue(app.staticTexts["100% sleep efficiency"].waitForExistence(timeout: 5))
        let interrupted = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "7h 45m")).firstMatch
        XCTAssertTrue(interrupted.exists)
        interrupted.tap()
        XCTAssertTrue(app.staticTexts["97% sleep efficiency"].exists)
        XCTAssertTrue(app.staticTexts["7h 45m asleep · 1 recorded interruptions · 15 min awake"].exists)
        let missing = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "no sleep reading")).firstMatch
        missing.tap()
        XCTAssertTrue(app.staticTexts["No sleep reading for this night."].exists)
        app.terminate()
        app.launchArguments = []
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
        app.segmentedControls.buttons["Daily"].tap()
        XCTAssertTrue(app.staticTexts["100% sleep efficiency"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "7h 45m")).firstMatch.exists)
    }

    func testDailySpendingSavesOfflineAndSwipesToDelete() {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: settle))
        app.segmentedControls.buttons["Daily"].tap()
        let category = "Groceries " + UUID().uuidString.prefix(8)
        let categoryField = app.textFields["Spending"]
        for _ in 0..<10 where !categoryField.exists || !categoryField.isHittable { app.swipeUp() }
        XCTAssertTrue(categoryField.exists)
        categoryField.tap()
        if let old = categoryField.value as? String, old != categoryField.placeholderValue {
            categoryField.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: old.count))
        }
        XCTAssertFalse(app.textFields["Spending category"].exists)
        XCTAssertFalse(app.textFields["Spending amount"].exists)
        categoryField.typeText(category + " 30.25")
        app.buttons["Add spending"].tap()
        XCTAssertTrue(app.staticTexts[category].waitForExistence(timeout: settle))
        app.terminate()
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: settle))
        app.segmentedControls.buttons["Daily"].tap()
        let entry = app.staticTexts[category]
        for _ in 0..<10 where !entry.exists || !entry.isHittable { app.swipeUp() }
        XCTAssertTrue(entry.exists, "The purchase survives a restart without a server")
        entry.swipeLeft()
        // A row's swipe actions win over the page swipe; were the page to turn
        // instead, the row would also vanish, so check the page directly.
        XCTAssertTrue(app.segmentedControls.buttons["Daily"].isSelected, "the row's swipe, not the page's")
        if app.buttons["Delete"].exists { app.buttons["Delete"].tap() }
        XCTAssertTrue(entry.waitForNonExistence(timeout: settle))
    }

    func testThePageSwitchStaysPutWithTheWeatherOnEveryPage() {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
        let pages = app.segmentedControls.firstMatch
        let frame = pages.frame
        for page in ["Daily", "Workout", "Daily", "Entry"] {
            pages.buttons[page].tap()
            XCTAssertTrue(app.descendants(matching: .any)["current-weather"].waitForExistence(timeout: 5), page)
            XCTAssertEqual(pages.frame, frame, page)
        }
        // Only the chosen page is on screen.
        XCTAssertFalse(app.textFields["Exercise entry"].exists)
        XCTAssertFalse(app.staticTexts["Body weight"].exists)
    }

    /// Entry sits in the middle of Capture's switch and a sideways swipe
    /// walks the pages, stopping at the ends.
    func testCaptureOpensOnTheMiddlePageAndSwipesBetweenPages() {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
        let pages = app.segmentedControls.firstMatch
        let daily = pages.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Daily'")).firstMatch
        let entry = pages.buttons["Entry"], workout = pages.buttons["Workout"]
        XCTAssertLessThan(daily.frame.midX, entry.frame.midX)
        XCTAssertLessThan(entry.frame.midX, workout.frame.midX)
        XCTAssertTrue(entry.isSelected)
        app.swipeLeft()
        XCTAssertTrue(app.textFields["Exercise entry"].waitForExistence(timeout: 5))
        XCTAssertTrue(workout.isSelected)
        app.swipeLeft()
        XCTAssertTrue(workout.isSelected, "the last page stays put")
        app.swipeRight()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 5))
        app.swipeRight()
        XCTAssertTrue(app.staticTexts["Weather"].waitForExistence(timeout: 5))
        XCTAssertTrue(daily.isSelected)
    }

    /// Journal sits between Calendar and Context. On the calendar a swipe is
    /// still the day's, so the switch is the way back.
    func testJournalOpensOnTheMiddlePageAndTheCalendarKeepsItsDaySwipe() {
        let app = XCUIApplication()
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        let calendar = pages.buttons["Calendar"], journal = pages.buttons["Journal"]
        let context = pages.buttons.matching(NSPredicate(format: "label BEGINSWITH 'Context'")).firstMatch
        XCTAssertLessThan(calendar.frame.midX, journal.frame.midX)
        XCTAssertLessThan(journal.frame.midX, context.frame.midX)
        XCTAssertTrue(journal.isSelected)
        app.swipeLeft()
        XCTAssertTrue(context.waitForSelection(timeout: 5))
        app.swipeRight()
        XCTAssertTrue(journal.waitForSelection(timeout: 5))
        app.swipeRight()
        XCTAssertTrue(app.buttons["calendar-day"].waitForExistence(timeout: 5))
        XCTAssertTrue(calendar.isSelected)
        XCTAssertEqual(app.buttons["calendar-day"].label, "Today")
        app.swipeLeft()
        XCTAssertTrue(calendar.isSelected, "the calendar's swipe turns the day, not the page")
        XCTAssertNotEqual(app.buttons["calendar-day"].label, "Today")
    }

    func testJournalHasSyncOnTheLeftAndSwitchesToTheCalendar() {
        let app = XCUIApplication()
        app.launch()
        selectTab(app, "Journal")
        let bar = app.navigationBars.firstMatch
        let sync = bar.buttons["Sync"]
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(sync.waitForExistence(timeout: 5))
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        XCTAssertLessThan(sync.frame.midX, bar.frame.midX)
        XCTAssertGreaterThan(pages.frame.midX, bar.frame.midX)
        pages.buttons["Calendar"].tap()
        XCTAssertTrue(app.buttons["calendar-day"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.buttons["calendar-day"].label, "Today")
        XCTAssertTrue(app.staticTexts["12am"].exists, "the timeline runs past midnight")
        XCTAssertTrue(sync.exists)
        pages.buttons["Journal"].tap()
        XCTAssertTrue(app.searchFields["Search saved journal"].waitForExistence(timeout: 5))
    }

    /// Delete sits at the foot of the Edit form, as the event's page no longer has it.
    private func deleteFromEdit(_ app: XCUIApplication, title: String) {
        app.navigationBars[title].buttons["Edit"].tap()
        let delete = app.buttons["calendar-event-delete"]
        XCTAssertTrue(app.navigationBars["Edit event"].waitForExistence(timeout: 5))
        for _ in 0..<6 where !delete.isHittable { app.swipeUp() }
        delete.tap()
        let confirm = app.sheets.buttons["Delete event"].exists ? app.sheets.buttons["Delete event"] : app.buttons["Delete event"].firstMatch
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        confirm.tap()
        XCTAssertTrue(app.buttons["calendar-new-event"].waitForExistence(timeout: 5))
    }

    func testCalendarDayViewCreatesAnEventWithoutAServer() {
        // The simulator keeps what earlier runs queued, so this run's event is its own.
        let name = "Dentist " + UUID().uuidString.prefix(8)
        let app = XCUIApplication()
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Calendar"].tap()
        let add = app.buttons["calendar-new-event"]
        XCTAssertTrue(add.waitForExistence(timeout: 5))
        add.tap()
        let title = app.textFields["calendar-event-title"]
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        let save = app.navigationBars["New event"].buttons["Save"]
        XCTAssertFalse(save.isEnabled, "nothing to save without a title")
        XCTAssertTrue(app.buttons["calendar-event-transcribe"].exists, "the description can be spoken")
        focus(title)
        title.typeText(name)
        saveForm(app, "New event")
        // Saved on the device and drawn on today's timeline at once.
        let event = app.buttons.matching(identifier: "calendar-event").matching(NSPredicate(format: "label BEGINSWITH %@", name)).firstMatch
        XCTAssertTrue(event.waitForExistence(timeout: 5))
        // The element's frame includes its label, so the middle of it can be
        // empty space; tap the line's foot, as the overlap test does.
        func tapLine(_ element: XCUIElement) {
            element.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: 14, dy: element.frame.height - 16)).tap()
        }
        tapLine(event)
        XCTAssertTrue(app.navigationBars[name].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Saved on device · Waiting to sync"].exists)
        app.navigationBars[name].buttons.firstMatch.tap()
        // Survives a relaunch: it's in the outbox, not just on screen.
        app.terminate()
        app.launch()
        selectTab(app, "Journal")
        XCTAssertTrue(app.segmentedControls["journal-page"].waitForExistence(timeout: 5))
        if !app.buttons["calendar-new-event"].exists { app.segmentedControls["journal-page"].buttons["Calendar"].tap() }
        XCTAssertTrue(event.waitForExistence(timeout: 5))

        // Edit it, as the web's event details do.
        tapLine(event)
        app.navigationBars[name].buttons["Edit"].tap()
        let field = app.textFields["calendar-event-title"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        XCTAssertEqual(field.value as? String, name, "the form opens on the event")
        focus(field)
        field.typeText(" checkup")
        saveForm(app, "Edit event")
        let edited = app.buttons.matching(identifier: "calendar-event")
            .matching(NSPredicate(format: "label BEGINSWITH %@", name + " checkup")).firstMatch
        XCTAssertTrue(edited.waitForExistence(timeout: 5))

        // And delete it, from inside Edit.
        tapLine(edited)
        XCTAssertFalse(app.buttons["calendar-event-delete"].exists, "Delete lives in Edit now")
        deleteFromEdit(app, title: name + " checkup")
        XCTAssertFalse(app.buttons.matching(identifier: "calendar-event")
            .matching(NSPredicate(format: "label BEGINSWITH %@", name)).firstMatch.exists)
    }

    /// The state switch beside the Capture pages: a menu, so brushing it
    /// changes nothing, and the glyph follows the choice.
    func testCaptureStateMenuSwitchesWorkLeisureAndMix() {
        let app = XCUIApplication()
        app.launch()
        let state = app.buttons["capture-activity-state"]
        // The app reopens on the tab it was left on; Capture's composer can
        // hold the keyboard, which hides the tab bar.
        if !state.waitForExistence(timeout: 5) { selectTab(app, "Capture") }
        XCTAssertTrue(state.waitForExistence(timeout: 5))
        for (id, title) in [("activity-leisure", "Leisure"), ("activity-mix", "Mix"), ("activity-work", "Work")] {
            state.tap()
            let option = app.buttons[id]
            XCTAssertTrue(option.waitForExistence(timeout: 5), id)
            option.tap()
            XCTAssertTrue(option.waitForNonExistence(timeout: 5))
            XCTAssertEqual(state.value as? String, title)
        }
        // Kept across a relaunch with no server: the switch is on disk.
        app.terminate()
        app.launch() // opens on Capture again
        XCTAssertTrue(state.waitForExistence(timeout: 10))
        XCTAssertEqual(state.value as? String, "Work")
    }

    func testCalendarReadingRailMergesChaptersAndFitsTitles() {
        let app = XCUIApplication()
        app.launchArguments += ["-calendarReadingFixture"]
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Calendar"].tap()
        let rail = app.buttons["calendar-reading-rail"]
        XCTAssertTrue(rail.waitForExistence(timeout: 5))
        // On the right edge, not in the event lanes by the hour labels.
        XCTAssertGreaterThan(rail.frame.midX, app.windows.firstMatch.frame.width * 0.8)
        let labels = app.descendants(matching: .any).matching(identifier: "calendar-reading-label")
        XCTAssertTrue(labels.firstMatch.waitForExistence(timeout: 5), "titles show by default")
        // Two chapters of Worm back to back are one label; the crossover is its own.
        XCTAssertEqual(labels.count, 2)
        XCTAssertTrue(labels.firstMatch.label.contains("Worm"))
        XCTAssertTrue(labels.firstMatch.label.contains("Ch. 12–13"), labels.firstMatch.label)
        XCTAssertEqual(rail.value as? String, "titles shown")
        // Nothing drawn over anything else: the labels stack, and stay left of the rail.
        let first = labels.element(boundBy: 0).frame, second = labels.element(boundBy: 1).frame
        XCTAssertFalse(first.intersects(second), "\(first) overlaps \(second)")
        XCTAssertLessThanOrEqual(first.maxX, rail.frame.minX + 1)
        // Wider than the old fixed 130pt, now that nothing shares its row.
        XCTAssertGreaterThan(second.width, 140)
        // Work / leisure / mix holds the edge; reading steps in beside it.
        let activity = app.descendants(matching: .any)["calendar-activity-rail"]
        XCTAssertTrue(activity.exists)
        XCTAssertGreaterThanOrEqual(activity.frame.minX, rail.frame.maxX - 1)
        XCTAssertTrue((activity.value as? String)?.contains("Mix from") == true, "\(activity.value ?? "")")
        // A forum-length title is shown whole when its label is tapped.
        labels.element(boundBy: 1).tap()
        let detail = app.descendants(matching: .any)["calendar-reading-detail"]
        XCTAssertTrue(detail.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["The Long Way Round (Worm/Pact crossover, Taylor-centric, slow burn) [Thread 2]"].exists)
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.95)).tap()
        XCTAssertTrue(detail.waitForNonExistence(timeout: 5))
        // The rail runs the whole waking day, so its middle may be scrolled
        // away; tap it level with the first chapter, which is on screen.
        let level = labels.firstMatch.frame.minY + 6
        func tapRail() {
            app.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: rail.frame.midX, dy: level)).tap()
        }
        tapRail()
        XCTAssertTrue(labels.firstMatch.waitForNonExistence(timeout: 5), "tapping the rail hides them")
        XCTAssertEqual(rail.value as? String, "titles hidden")
        tapRail()
        XCTAssertTrue(labels.firstMatch.waitForExistence(timeout: 5))
    }

    // The overlap, drag and sleep checks were one test, and on a slow runner
    // it outgrew the five-minute allowance; split, each has room to spare.

    /// Opens tomorrow's day view, so "+" puts new events at 8am rather than near the clock.
    private func openTomorrowsCalendar(_ app: XCUIApplication) {
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Calendar"].tap()
        let next = app.buttons["Next day"]
        XCTAssertTrue(next.waitForExistence(timeout: 5))
        next.tap()
    }

    private func createCalendarEvent(_ app: XCUIApplication, _ name: String, category: String? = nil) {
        app.buttons["calendar-new-event"].tap()
        let title = app.textFields["calendar-event-title"]
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        focus(title)
        title.typeText(name)
        if let category {
            let box = app.buttons["calendar-category-\(category)"]
            for _ in 0..<6 where !box.isHittable { app.swipeUp() }
            box.tap()
            XCTAssertTrue(box.isSelected)
        }
        saveForm(app, "New event")
    }

    private func calendarEvent(_ app: XCUIApplication, _ name: String) -> XCUIElement {
        app.buttons.matching(identifier: "calendar-event").matching(NSPredicate(format: "label BEGINSWITH %@", name)).firstMatch
    }

    /// The line itself, near its foot: an event's frame also takes in its
    /// label, which can sit over a neighbouring event.
    private func eventLine(_ element: XCUIElement) -> XCUICoordinate {
        element.coordinate(withNormalizedOffset: .zero).withOffset(CGVector(dx: 14, dy: element.frame.height - 16))
    }

    /// Leave the day as it was found: the simulator keeps what runs queue.
    /// Off-mode swipes scroll the timeline. Restore its 8am position before
    /// using coordinates: an offscreen event's frame can lie over the tabs.
    private func deleteCalendarEvents(_ app: XCUIApplication, _ names: [String]) {
        app.buttons["Previous day"].tap()
        app.buttons["Next day"].tap()
        for name in names {
            eventLine(calendarEvent(app, name)).tap()
            XCTAssertTrue(app.navigationBars[name].waitForExistence(timeout: settle))
            deleteFromEdit(app, title: name)
        }
    }

    func testCalendarEventsOverlapAndTakeCategoriesWithoutAServer() {
        let tag = String(UUID().uuidString.prefix(6))
        let app = XCUIApplication()
        app.launch()
        openTomorrowsCalendar(app)
        let long = "Long " + tag, short = "Short " + tag
        createCalendarEvent(app, long, category: "work")
        createCalendarEvent(app, short)
        XCTAssertTrue(calendarEvent(app, long).waitForExistence(timeout: 5))
        XCTAssertTrue(calendarEvent(app, short).waitForExistence(timeout: 5))
        // Same hours, side by side: the lines end on the same row, in different lanes.
        XCTAssertEqual(calendarEvent(app, long).frame.maxY, calendarEvent(app, short).frame.maxY, accuracy: 1)
        XCTAssertNotEqual(calendarEvent(app, long).frame.minX, calendarEvent(app, short).frame.minX)

        // The category ticked in the New form is on the event, and the
        // event's own page ticks more without opening Edit.
        eventLine(calendarEvent(app, long)).tap()
        let work = app.buttons["calendar-category-work"]
        XCTAssertTrue(work.waitForExistence(timeout: 5))
        XCTAssertTrue(work.isSelected)
        let outside = app.buttons["calendar-category-outside"]
        for _ in 0..<4 where !outside.isHittable { app.swipeUp() }
        XCTAssertFalse(outside.isSelected)
        outside.tap()
        XCTAssertTrue(outside.isSelected, "saved on the device at once")
        XCTAssertTrue(app.staticTexts["Saved on device · Waiting to sync"].exists)
        app.navigationBars[long].buttons["Edit"].tap()
        XCTAssertTrue(app.navigationBars["Edit event"].waitForExistence(timeout: 5))
        // The page behind the sheet still has its own; Edit adds none.
        XCTAssertEqual(app.buttons.matching(identifier: "calendar-category-work").count, 1, "categories aren't in Edit")
        app.navigationBars["Edit event"].buttons["Cancel"].tap()
        XCTAssertTrue(outside.waitForExistence(timeout: 5))
        XCTAssertTrue(outside.isSelected)
        app.navigationBars[long].buttons.firstMatch.tap()

        deleteCalendarEvents(app, [long, short])
    }

    func testCalendarDragModesStartOffAndCycleWithoutAServer() {
        let tag = String(UUID().uuidString.prefix(6))
        let app = XCUIApplication()
        app.launch()
        openTomorrowsCalendar(app)
        let long = "Long " + tag, short = "Short " + tag
        createCalendarEvent(app, long)
        createCalendarEvent(app, short)
        XCTAssertTrue(calendarEvent(app, long).waitForExistence(timeout: 5))
        XCTAssertTrue(calendarEvent(app, short).waitForExistence(timeout: 5))

        // Drag editing starts off; touching and scrolling across an event
        // must not change its time or open it as if the swipe were a tap.
        let mode = app.buttons["calendar-drag-mode"]
        XCTAssertTrue(mode.waitForExistence(timeout: 5))
        XCTAssertEqual(mode.value as? String, "off")
        let original = calendarEvent(app, long).label
        eventLine(calendarEvent(app, long)).press(forDuration: 0.3, thenDragTo: eventLine(calendarEvent(app, long)).withOffset(CGVector(dx: 0, dy: 120)))
        XCTAssertTrue(mode.waitForExistence(timeout: 5))
        XCTAssertEqual(calendarEvent(app, long).label, original, "Off leaves the event's start and end unchanged")

        // One tap enables Move; the next enables Resize.
        mode.tap()
        XCTAssertEqual(mode.value as? String, "moves it")
        mode.tap()
        XCTAssertEqual(mode.value as? String, "changes its length")
        let target = calendarEvent(app, long)
        let before = target.frame
        eventLine(target).press(forDuration: 0.3, thenDragTo: eventLine(target).withOffset(CGVector(dx: 0, dy: 120)))
        let longer = calendarEvent(app, long)
        XCTAssertTrue(longer.waitForExistence(timeout: 5))
        XCTAssertGreaterThan(longer.frame.maxY, before.maxY + 100, "a length drag moves the end")
        XCTAssertTrue(longer.label.contains("08:00 – 09:"), longer.label)

        // Resize cycles back to Off, then another tap enables Move.
        mode.tap()
        XCTAssertEqual(mode.value as? String, "off")
        let shortBefore = calendarEvent(app, short).label
        eventLine(calendarEvent(app, short)).press(forDuration: 0.3, thenDragTo: eventLine(calendarEvent(app, short)).withOffset(CGVector(dx: 0, dy: 60)))
        XCTAssertEqual(calendarEvent(app, short).label, shortBefore)
        mode.tap()
        XCTAssertEqual(mode.value as? String, "moves it")
        let moving = calendarEvent(app, short)
        let beforeMoving = moving.frame
        eventLine(moving).press(forDuration: 0.3, thenDragTo: eventLine(moving).withOffset(CGVector(dx: 0, dy: 120)))
        let moved = app.buttons.matching(identifier: "calendar-event")
            .matching(NSPredicate(format: "label BEGINSWITH %@ AND label CONTAINS %@", short, "09:")).firstMatch
        XCTAssertTrue(moved.waitForExistence(timeout: 5), calendarEvent(app, short).label)
        XCTAssertGreaterThan(moved.frame.maxY, beforeMoving.maxY + 100)

        deleteCalendarEvents(app, [long, short])

        // Enabling a mode is temporary, never a preference restored on launch.
        XCTAssertEqual(mode.value as? String, "off")
        mode.tap()
        XCTAssertEqual(mode.value as? String, "moves it")
        app.terminate()
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        if !app.buttons["calendar-new-event"].exists { pages.buttons["Calendar"].tap() }
        XCTAssertTrue(mode.waitForExistence(timeout: 5))
        XCTAssertEqual(mode.value as? String, "off")
    }

    func testCalendarWakeTimeShadesTheMorningWithoutAServer() {
        let app = XCUIApplication()
        app.launch()
        openTomorrowsCalendar(app)
        // Wake time set by hand, offline: the morning is shaded at once.
        // There is no Save — tapping above the sheet to close it keeps the change.
        app.buttons["calendar-sleep"].tap()
        let wake = app.switches["sleep-set-wake"]
        XCTAssertTrue(wake.waitForExistence(timeout: 5))
        XCTAssertFalse(app.navigationBars["Sleep"].buttons["Save"].exists)
        if (wake.value as? String) != "1" { wake.switches.firstMatch.exists ? wake.switches.firstMatch.tap() : wake.tap() }
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.12)).tap()
        XCTAssertTrue(app.navigationBars["Sleep"].waitForNonExistence(timeout: 5))
        XCTAssertTrue(app.descendants(matching: .any)["sleep-band-morning"].waitForExistence(timeout: 5))

        // Leave the day as it was found.
        app.buttons["calendar-sleep"].tap()
        XCTAssertTrue(wake.waitForExistence(timeout: 5))
        if (wake.value as? String) == "1" { wake.switches.firstMatch.exists ? wake.switches.firstMatch.tap() : wake.tap() }
        app.navigationBars["Sleep"].buttons["Done"].tap()
        XCTAssertTrue(app.navigationBars["Sleep"].waitForNonExistence(timeout: 5))
    }

    func testWorkoutLogsSetsLikeTheDesktopWithoutAServer() {
        let app = XCUIApplication()
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
        app.segmentedControls.buttons["Workout"].tap()
        let line = app.textFields["Exercise entry"]
        XCTAssertTrue(line.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Walking"].exists && app.buttons["Cycling"].exists)

        // The server's own refusal, before anything is queued.
        line.tap()
        line.typeText("curls 20 kg, 10\n")
        XCTAssertTrue(app.staticTexts["Use weight, reps (20, 10) or bodyweight reps (10)."].waitForExistence(timeout: 5))
        line.tap()
        line.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 20))

        // A named set, then a bare count that means the same exercise.
        let name = "lunge " + String((0..<5).map { _ in "abcdefghjkmnpqrstvwxyz".randomElement()! })
        line.typeText(name + " 10\n")
        XCTAssertTrue(app.buttons[name.capitalized].waitForExistence(timeout: 5))
        line.tap()
        line.typeText("12\n")
        for _ in 0..<5 where !app.staticTexts["\(name) · 12"].exists { app.swipeUp() }
        XCTAssertTrue(app.staticTexts["\(name) · 12"].exists)

        app.terminate()
        app.launch()
        XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
        app.segmentedControls.buttons["Workout"].tap()
        for _ in 0..<5 where !app.staticTexts["\(name) 10"].exists { app.swipeUp() }
        XCTAssertTrue(app.staticTexts["\(name) 10"].exists)
        XCTAssertTrue(app.staticTexts["\(name) · 12"].exists)
        XCTAssertTrue(app.staticTexts["Waiting to sync"].exists)
    }

    // With no server the feed still opens, with the sort and a hint to sign
    // in rather than an error alert. Whether it is empty depends on whether
    // the fixture test ran first in this simulator, so that isn't checked.
    func testJobsFeedOpensFromMoreWithoutAServer() {
        let app = XCUIApplication()
        app.launch()
        openMore(app, "Jobs")
        XCTAssertTrue(app.segmentedControls["jobs-sort"].waitForExistence(timeout: 5))
        let signIn = UIDevice.current.userInterfaceIdiom == .pad
            ? "Sign in under Settings to load new postings."
            : "Sign in under More → Settings to load new postings."
        XCTAssertTrue(app.staticTexts[signIn].waitForExistence(timeout: 5))
        app.segmentedControls["jobs-sort"].buttons["Nearest"].tap()
        XCTAssertTrue(app.staticTexts["Remote first, then nearest."].waitForExistence(timeout: 5))
    }

    // The cached inbox, offline: filters, and a message with its images held back.
    func testEmailInboxFiltersAndOpensOffline() {
        let app = XCUIApplication()
        app.launchArguments.append("-emailFixture")
        app.launch()
        openMore(app, "Email")
        XCTAssertTrue(app.staticTexts["Globex — next steps"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["This week in backend engineering"].exists)
        XCTAssertFalse(app.staticTexts["Gmail is disconnected"].exists)
        app.buttons["email-filter-Important"].tap()
        XCTAssertTrue(app.staticTexts["This week in backend engineering"].waitForNonExistence(timeout: 5))
        app.staticTexts["Globex — next steps"].tap()
        XCTAssertTrue(app.staticTexts["Dana Okafor <dana@globex.example.com>"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["email-load-images"].exists)
        XCTAssertTrue(app.webViews.staticTexts["Tuesday"].waitForExistence(timeout: 10))
    }

    func testEmailSaysWhenTheConnectionIsLost() {
        let app = XCUIApplication()
        app.launchArguments.append("-emailDisconnectedFixture")
        app.launch()
        openMore(app, "Email")
        XCTAssertTrue(app.staticTexts["Gmail is disconnected"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["email-reconnect-gmail"].isHittable)
    }

    // The agent's messages about mail lead to the email and to the sign-in.
    func testChatEmailCardsOpenTheEmailAndTheAccounts() {
        let app = XCUIApplication()
        app.launchArguments.append("-emailChatFixture")
        app.launch()
        selectTab(app, "Chat")
        let card = app.buttons["email-card-01K7ZZZZZZZZZZZZZZZZZZZZE1"]
        XCTAssertTrue(card.waitForExistence(timeout: 5))
        card.tap()
        XCTAssertTrue(app.staticTexts["Dana Okafor <dana@globex.example.com>"].waitForExistence(timeout: 5))
        app.buttons["Done"].tap()
        XCTAssertTrue(app.buttons["Done"].waitForNonExistence(timeout: 5))
        app.buttons["email-card-reconnect"].tap()
        XCTAssertTrue(app.navigationBars["Email accounts"].waitForExistence(timeout: 5))
    }

    // A skip point on a gaming card: the switch says how many are left, and
    // turning it on takes away what the step would otherwise cost.
    func testGamingCardSkipPointHidesWhatTheStepCosts() {
        let app = XCUIApplication()
        app.launchArguments.append("-gamingChatFixture")
        app.launch()
        selectTab(app, "Chat")
        let toggle = app.switches["gaming-skip"]
        XCTAssertTrue(toggle.waitForExistence(timeout: 5), "No skip-point switch on the gaming card")
        XCTAssertTrue(app.staticTexts["2 of 3 skip points left this week"].exists)
        let todo = app.descendants(matching: .any)["gaming-choice"].firstMatch
        XCTAssertTrue(todo.waitForExistence(timeout: 5), "The card should list its to-do before a skip")
        XCTAssertEqual(toggle.value as? String, "0")
        toggle.switches.firstMatch.tap()
        XCTAssertEqual(toggle.value as? String, "1")
        XCTAssertTrue(app.staticTexts["gaming-skip-note"].waitForExistence(timeout: 5))
        XCTAssertTrue(todo.waitForNonExistence(timeout: 5), "A skip should hide the to-do it replaces")
        toggle.switches.firstMatch.tap()
        XCTAssertTrue(todo.waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["gaming-skip-note"].exists)
    }

    // Settings → Gaming lock shows the week's points and the coach's reason,
    // and offers an hour for a point; with no server, buying it says so.
    func testGamingLockScreenOffersAnHourForASkipPoint() {
        let app = XCUIApplication()
        app.launchArguments.append("-gamingLockFixture")
        app.launch()
        openMore(app, "Settings")
        let link = app.buttons["settings-gaming-lock"]
        for _ in 0..<8 where !link.isHittable { app.swipeUp() }
        link.tap()
        let button = app.buttons["gaming-skip-hour"]
        XCTAssertTrue(button.waitForExistence(timeout: 5), "No skip-point hour on a running session")
        let points = app.staticTexts["gaming-skips"]
        for _ in 0..<4 where !points.isHittable { app.swipeUp() }
        XCTAssertEqual(points.label, "2 of 3 skip points left this week")
        XCTAssertTrue(app.staticTexts["Coach: Three skips used two weeks running; trying two."].exists)
        for _ in 0..<4 where !button.isHittable { app.swipeDown() }
        button.tap()
        XCTAssertTrue(app.staticTexts["gaming-lock-failure"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.staticTexts["gaming-lock-failure"].label, "Sign in to change the gaming lock.")
    }

    // The fixture's five postings: strong, possible and an untriaged one that
    // scores well above the line; two stretches below it. On iPad they are a
    // list; on iPhone a deck where right queues, left dismisses and Undo brings
    // the last card back. With no server, decisions wait in the outbox.
    func testJobsFeedGroupsCardsAndQueuesOffline() {
        let app = XCUIApplication()
        app.launchArguments.append("-jobsFeedFixture")
        app.launch()
        openMore(app, "Jobs")
        XCTAssertTrue(app.staticTexts["Senior iOS Engineer"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Worth applying"].exists)
        XCTAssertTrue(app.staticTexts["2.4 km from Union Station"].exists)
        if UIDevice.current.userInterfaceIdiom == .pad {
            XCTAssertTrue(app.staticTexts["Worth a look (3)"].exists)
            app.buttons["job-queue-01K7ZZZZZZZZZZZZZZZZZZZZJ1"].tap()
            XCTAssertTrue(app.staticTexts["Senior iOS Engineer"].waitForNonExistence(timeout: 5))
            XCTAssertTrue(app.staticTexts["Worth a look (2)"].waitForExistence(timeout: 5))
            let waiting = app.staticTexts["1 decision waiting to reach the server."]
            for _ in 0..<4 where !waiting.exists { app.swipeUp() }
            XCTAssertTrue(waiting.waitForExistence(timeout: 5))
            XCTAssertTrue(app.staticTexts["The rest (2)"].exists)
            return
        }

        let progress = app.staticTexts["jobs-progress"]
        XCTAssertEqual(progress.label, "Worth a look: 3 left · then 2 more")
        // The card has room for what the list never showed, and under the
        // summary the posting itself, formatted, from the copy on the phone.
        XCTAssertTrue(app.staticTexts["swift, swiftui, sqlite"].exists)
        XCTAssertTrue(app.staticTexts["About the role"].waitForExistence(timeout: 5))
        let title = app.staticTexts["Senior iOS Engineer"]

        // Scrolling a long card up and down never decides it.
        app.staticTexts["About the role"].swipeUp()
        XCTAssertTrue(app.staticTexts["Design the SQLite schema and its migrations"].waitForExistence(timeout: 5))
        app.swipeDown()
        XCTAssertTrue(title.waitForExistence(timeout: 2))
        XCTAssertEqual(progress.label, "Worth a look: 3 left · then 2 more")

        // Right queues, and only queues: the system's swipe back to More is off.
        title.swipeRight()
        XCTAssertTrue(title.waitForNonExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Backend Developer (Python)"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.navigationBars["More"].exists)
        XCTAssertEqual(progress.label, "Worth a look: 2 left · then 2 more")
        XCTAssertTrue(app.staticTexts["1 decision waiting to reach the server."].exists)

        // Undo puts it back, and the queue never leaves the phone.
        app.buttons["jobs-undo"].tap()
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        XCTAssertEqual(progress.label, "Worth a look: 3 left · then 2 more")
        XCTAssertFalse(app.staticTexts["1 decision waiting to reach the server."].exists)

        // Left dismisses; the buttons do the same as the swipes.
        title.swipeLeft()
        XCTAssertTrue(title.waitForNonExistence(timeout: 5))
        app.buttons["job-queue-01K7ZZZZZZZZZZZZZZZZZZZZJ2"].tap()
        XCTAssertTrue(app.staticTexts["Full-Stack Engineer"].waitForExistence(timeout: 5))
        XCTAssertEqual(progress.label, "Worth a look: 1 left · then 2 more")
        XCTAssertTrue(app.staticTexts["2 decisions waiting to reach the server."].exists)

        // Nor does a swipe from the very left edge leave the deck.
        let window = app.windows.firstMatch
        window.coordinate(withNormalizedOffset: CGVector(dx: 0.01, dy: 0.5))
            .press(forDuration: 0.05, thenDragTo: window.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5)))
        XCTAssertFalse(app.navigationBars["More"].waitForExistence(timeout: 2))
        XCTAssertTrue(app.segmentedControls["jobs-sort"].exists)
    }

    // The fixture's profile was last edited 40 days ago: the feed says so, and
    // the profile opens from the cached copy with no server, down to a role's
    // accomplishments.
    func testJobProfileOpensFromTheFeedAndShowsItsAge() {
        let app = XCUIApplication()
        app.launchArguments.append("-jobsFeedFixture")
        app.launch()
        openMore(app, "Jobs")
        let stale = app.buttons["job-profile-stale"]
        XCTAssertTrue(stale.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Your profile is 40 days old. Add what you've done since."].exists)

        app.buttons["jobs-profile"].tap()
        XCTAssertTrue(app.staticTexts["Last updated 40 days ago"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.textFields["Full name"].exists)
        XCTAssertEqual(app.textFields["Full name"].value as? String, "Jordan Rivera")

        let role = app.buttons["job-profile-role"].firstMatch
        for _ in 0..<4 where !role.isHittable { app.swipeUp() }
        XCTAssertTrue(role.waitForExistence(timeout: 5))
        role.tap()
        XCTAssertTrue(app.textViews["job-profile-bullet"].waitForExistence(timeout: 5)
                      || app.textFields["job-profile-bullet"].waitForExistence(timeout: 1))
    }

    // The fixture's applications, with no server: grouped Ready / Being
    // built / Sent, and the ready one's review marks what its rewrite added
    // that the original never said, beside the actions to send it.
    func testApplicationsGroupAndFlagNewClaimsOffline() {
        let app = XCUIApplication()
        app.launchArguments.append("-jobsFeedFixture")
        app.launch()
        openMore(app, "Jobs")
        let applications = app.buttons["jobs-applications"]
        XCTAssertTrue(applications.waitForExistence(timeout: 5))
        applications.tap()
        XCTAssertTrue(app.staticTexts["Ready to send (2)"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Being built (1)"].exists)
        XCTAssertTrue(app.staticTexts["Sent (1)"].exists)

        app.buttons["job-application-01K7ZZZZZZZZZZZZZZZZZZZZA1"].tap()
        let flag = app.staticTexts["job-bullet-new-claims"].firstMatch
        XCTAssertTrue(flag.waitForExistence(timeout: 5))
        XCTAssertEqual(flag.label, "New: Led, Kafka, 40%")
        XCTAssertTrue(app.staticTexts["Helped rebuild the billing pipeline in Python."].exists)
        let sent = app.buttons["job-application-sent"]
        for _ in 0..<4 where !sent.isHittable { app.swipeUp() }
        XCTAssertTrue(sent.exists)
        XCTAssertTrue(app.buttons["job-application-answers"].exists)
    }

    // The fixture's one project: a pinned character note, and a discussion
    // whose reply staged an addition to that note. With no server nothing is
    // fetched; this checks the screens and the card render from a reply.
    func testWritingShowsPinnedNotesAndANoteCard() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openMore(app, "Writing")
        let project = app.buttons["writing-project"].firstMatch
        XCTAssertTrue(project.waitForExistence(timeout: 5))
        project.tap()
        XCTAssertTrue(app.staticTexts["The Wreck"].waitForExistence(timeout: 5))
        app.buttons["Notes"].tap()
        XCTAssertTrue(app.staticTexts["Mara Vell"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.images["Pinned"].exists)

        app.buttons["Discussions"].tap()
        let discussion = app.buttons["writing-discussion"].firstMatch
        XCTAssertTrue(discussion.waitForExistence(timeout: 5))
        discussion.tap()
        XCTAssertTrue(app.staticTexts["Update this note?"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Update Note"].exists)
    }

    // The Code page with no server: a plan approved from the phone, then a
    // finished task's diff opened file by file.
    func testCodeTaskPlanApprovalAndDiff() {
        let app = XCUIApplication()
        app.launchArguments.append("-codeFixture")
        app.launch()
        selectTab(app, "Chat")
        let code = app.segmentedControls.buttons.element(boundBy: 1)
        XCTAssertTrue(code.waitForExistence(timeout: 5))
        XCTAssertEqual(code.label, "Code (2)")
        code.tap()

        XCTAssertTrue(app.buttons["code-transcribe"].waitForExistence(timeout: 5))
        let planned = app.staticTexts["Parse \"1h30m\" durations"]
        XCTAssertTrue(planned.waitForExistence(timeout: 5))
        planned.tap()
        let approve = app.buttons["code-approve"]
        XCTAssertTrue(approve.waitForExistence(timeout: 5))
        // The task reads as a terminal: the request as a prompt line, the tool it ran.
        XCTAssertTrue(app.staticTexts["● rg \"def streak\" backend"].exists)
        XCTAssertTrue(app.staticTexts["❯ Parse \"1h30m\" durations"].exists)
        XCTAssertTrue(app.buttons["code-transcribe"].exists)
        approve.tap()
        XCTAssertTrue(app.staticTexts["Queued"].waitForExistence(timeout: 5))
        XCTAssertFalse(approve.exists)

        app.navigationBars.buttons.element(boundBy: 0).tap()
        let finished = app.staticTexts["Fix the off-by-one in the streak counter"]
        XCTAssertTrue(finished.waitForExistence(timeout: 5))
        finished.tap()
        XCTAssertTrue(app.staticTexts["Tests passed"].waitForExistence(timeout: 5))
        let diff = app.buttons["code-open-diff"]
        for _ in 0..<3 where !diff.isHittable { app.swipeUp() }
        diff.tap()
        let file = app.staticTexts["backend/lifestyle/activity.py"]
        XCTAssertTrue(file.waitForExistence(timeout: 5))
        file.tap()
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'day_key_for'"))
            .firstMatch.waitForExistence(timeout: 5))
    }

    // A question whose follow-up failed is finished from the phone: it keeps
    // its transcript, can no longer be replied to, and leaves "Needs you".
    func testCodeTaskFinishClosesAFailedQuestion() {
        let app = XCUIApplication()
        app.launchArguments.append("-codeFixture")
        app.launch()
        selectTab(app, "Chat")
        let code = app.segmentedControls.buttons.element(boundBy: 1)
        XCTAssertTrue(code.waitForExistence(timeout: 5))
        code.tap()

        let failed = app.staticTexts["Which tables does the briefing read?"]
        XCTAssertTrue(failed.waitForExistence(timeout: 5))
        failed.tap()
        let finish = app.buttons["code-finish"]
        XCTAssertTrue(finish.waitForExistence(timeout: 5))
        XCTAssertTrue(app.textFields["code-reply"].exists || app.textViews["code-reply"].exists)
        finish.tap()
        let confirm = app.buttons["Finish"].firstMatch
        XCTAssertTrue(app.staticTexts["Finish this task?"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH 'Close this task'"))
            .firstMatch.exists)
        confirm.tap()

        XCTAssertTrue(app.staticTexts["Finished"].waitForExistence(timeout: 5))
        XCTAssertFalse(finish.exists)
        XCTAssertFalse(app.textFields["code-reply"].exists || app.textViews["code-reply"].exists)
        // The answer it had is still there to read.
        XCTAssertTrue(app.staticTexts.containing(NSPredicate(format: "label CONTAINS 'wiki_articles'"))
            .firstMatch.exists)
    }

    private func openWritingChapter(_ app: XCUIApplication, _ title: String = "The Wreck") -> XCUIElement {
        openMore(app, "Writing")
        let project = app.buttons["writing-project"].firstMatch
        XCTAssertTrue(project.waitForExistence(timeout: 5))
        project.tap()
        let chapter = app.staticTexts[title]
        XCTAssertTrue(chapter.waitForExistence(timeout: 5))
        chapter.tap()
        let editor = app.textViews["writing-editor"]
        XCTAssertTrue(editor.waitForExistence(timeout: 5))
        return editor
    }

    // The whole point of the store: words typed with no server are still there
    // after the app is killed, and say they haven't reached the server.
    func testWritingTextSurvivesARelaunchWithNoServer() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        let editor = openWritingChapter(app)
        XCTAssertTrue(app.staticTexts["Saved"].waitForExistence(timeout: 5))
        editor.tap()
        editor.typeText("Written offline. ")
        XCTAssertTrue(app.staticTexts["On this phone"].waitForExistence(timeout: 5))
        // Well past the disk write, with no sign of leaving the screen.
        sleep(1)
        app.terminate()

        let relaunched = XCUIApplication()
        relaunched.launchArguments += ["-writingFixture", "-writingFixtureKeep"]
        relaunched.launch()
        let reopened = openWritingChapter(relaunched)
        XCTAssertTrue((reopened.value as? String)?.contains("Written offline.") == true)
        XCTAssertTrue(relaunched.staticTexts["On this phone"].waitForExistence(timeout: 5))
    }

    func testWritingShowsAWordCountThatFollowsTyping() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        let editor = openWritingChapter(app, "The Favour")
        editor.tap()
        XCTAssertTrue(app.staticTexts["writing-word-count"].waitForExistence(timeout: 5))
        let before = app.staticTexts["writing-word-count"].label
        editor.typeText("two more ")
        let counted = NSPredicate(format: "label != %@", before)
        expectation(for: counted, evaluatedWith: app.staticTexts["writing-word-count"])
        waitForExpectations(timeout: 5)
    }

    // One goal for every book, on the Writing screen itself.
    func testWritingSetsOneGoalForEveryBook() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openMore(app, "Writing")
        let goal = app.buttons["writing-goal"]
        XCTAssertTrue(goal.waitForExistence(timeout: 5))
        goal.tap()
        let amount = app.textFields["writing-goal-amount"]
        XCTAssertTrue(amount.waitForExistence(timeout: 5))
        amount.tap()
        amount.typeText(XCUIKeyboardKey.delete.rawValue + XCUIKeyboardKey.delete.rawValue
                        + XCUIKeyboardKey.delete.rawValue + "200")
        app.buttons["writing-goal-save"].tap()
        let shows = NSPredicate(format: "label CONTAINS %@", "of 200 words")
        expectation(for: shows, evaluatedWith: goal)
        waitForExpectations(timeout: 5)
    }

    func testWritingMakesAChapterOfflineAndOpensIt() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openMore(app, "Writing")
        let project = app.buttons["writing-project"].firstMatch
        XCTAssertTrue(project.waitForExistence(timeout: 5))
        project.tap()
        let add = app.buttons["writing-add"]
        XCTAssertTrue(add.waitForExistence(timeout: 5))
        add.tap()
        let title = app.alerts.textFields.firstMatch
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        title.typeText("The Reef Run")
        app.alerts.buttons["Add"].tap()
        XCTAssertTrue(app.textViews["writing-editor"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["On this phone"].waitForExistence(timeout: 5))
        app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(app.staticTexts["The Reef Run"].waitForExistence(timeout: 5))
    }

    // The fixture's lighthouse chapter changed on the desktop while it was
    // being edited here. Both versions are shown, and neither goes until a choice.
    func testWritingConflictShowsBothVersionsAndCanKeepBoth() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openMore(app, "Writing")
        let book = app.staticTexts["Notes on lighthouse keeping"]
        XCTAssertTrue(book.waitForExistence(timeout: 5))
        book.tap()
        let chapter = app.staticTexts["The Storm"]
        XCTAssertTrue(chapter.waitForExistence(timeout: 5))
        XCTAssertTrue(app.images["Needs a decision"].exists)
        chapter.tap()
        let conflict = app.buttons["writing-conflict"]
        XCTAssertTrue(conflict.waitForExistence(timeout: 5))
        XCTAssertEqual(app.textViews["writing-editor"].value as? String, "Typed on the phone.")
        conflict.tap()
        XCTAssertTrue(app.staticTexts["Typed on the desktop."].waitForExistence(timeout: 5))
        app.buttons["writing-conflict-copy"].tap()
        XCTAssertTrue(conflict.waitForNonExistence(timeout: 5))
        XCTAssertEqual(app.textViews["writing-editor"].value as? String, "Typed on the desktop.")
        app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(app.staticTexts["The Storm (copy)"].waitForExistence(timeout: 5))
    }

    // On a phone the inspector is a sheet; the same view is a column on an iPad.
    func testWritingSidePanelShowsTheNotesBesideAChapter() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        _ = openWritingChapter(app)
        app.buttons["writing-panel"].tap()
        XCTAssertTrue(app.staticTexts["Mara Vell"].waitForExistence(timeout: 5))
        app.buttons["Discussion"].tap()
        XCTAssertTrue(app.staticTexts["Update this note?"].waitForExistence(timeout: 5))
    }

    private func openWritingBook(_ app: XCUIApplication) {
        openMore(app, "Writing")
        let project = app.buttons["writing-project"].firstMatch
        XCTAssertTrue(project.waitForExistence(timeout: 5))
        project.tap()
    }

    // Renaming works offline: the new title is a draft like any typed text.
    func testWritingRenamesAndDeletesAChapterBySwipe() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openWritingBook(app)
        let favour = app.staticTexts["The Favour"]
        XCTAssertTrue(favour.waitForExistence(timeout: 5))
        favour.swipeLeft()
        app.buttons["writing-rename"].firstMatch.tap()
        let field = app.alerts.textFields.firstMatch
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: "The Favour".count))
        field.typeText("The Debt")
        app.alerts.buttons["Save"].firstMatch.tap()
        let renamed = app.staticTexts["The Debt"]
        XCTAssertTrue(renamed.waitForExistence(timeout: 5))
        XCTAssertTrue(app.images["Not yet on the server"].exists)

        renamed.swipeLeft()
        app.buttons["writing-delete"].firstMatch.tap()
        let confirm = app.buttons["Delete “The Debt”"]
        XCTAssertTrue(confirm.waitForExistence(timeout: 5))
        confirm.tap()
        XCTAssertTrue(renamed.waitForNonExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["The Wreck"].exists)
    }

    // Highlight a sentence, ask about it, and the rewrite comes back as a card
    // that replaces exactly that passage.
    func testWritingDiscussesAHighlightedPassage() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        let editor = openWritingChapter(app)
        editor.tap()
        let discuss = app.buttons["writing-discuss-selection"]
        XCTAssertTrue(discuss.waitForExistence(timeout: 5))
        XCTAssertFalse(discuss.isEnabled)
        editor.doubleTap()
        expectation(for: NSPredicate(format: "isEnabled == true"), evaluatedWith: discuss)
        waitForExpectations(timeout: 5)
        discuss.tap()
        XCTAssertTrue(app.otherElements["writing-passage"].waitForExistence(timeout: 5)
                      || app.staticTexts["writing-passage"].exists)
        XCTAssertTrue(app.staticTexts["Change this chapter?"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Update Chapter"].exists)
        app.buttons["Done"].tap()
        XCTAssertTrue(editor.waitForExistence(timeout: 5))
    }

    func testWritingSearchesCanonAndOpensAPage() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openWritingBook(app)
        let canon = app.segmentedControls.buttons["Canon"]
        XCTAssertTrue(canon.waitForExistence(timeout: 5))
        canon.tap()
        XCTAssertTrue(app.staticTexts["Salt Roads Wiki"].waitForExistence(timeout: 5))
        app.buttons["writing-canon-search"].tap()
        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 5))
        search.tap()
        search.typeText("Vell\n")
        let hit = app.buttons["writing-canon-hit"].firstMatch
        XCTAssertTrue(hit.waitForExistence(timeout: 5))
        hit.tap()
        let article = app.staticTexts["writing-canon-article"]
        XCTAssertTrue(article.waitForExistence(timeout: 5))
        XCTAssertTrue(article.label.contains("licence was withdrawn"))
        XCTAssertTrue(app.staticTexts["Source: saltroads.fandom.com (Fandom wiki), CC BY-SA 3.0."].exists)
    }

    // The Chaos Gacha and the Celestial Grimoire: a roll joins what the book
    // has, and a reroll folds it away as history (refunding grimoire points).
    func testWritingRollsOnTheGachaAndGrimoireAndRerolls() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openWritingBook(app)
        let gacha = app.segmentedControls.buttons["Chaos Gacha"]
        XCTAssertTrue(gacha.waitForExistence(timeout: 5))
        gacha.tap()
        XCTAssertTrue(app.staticTexts["Reef Lungs"].waitForExistence(timeout: 5))
        app.buttons["writing-gacha-roll"].tap()
        let rolled = app.staticTexts["Tide Compass"]
        XCTAssertTrue(rolled.waitForExistence(timeout: 5))
        rolled.swipeLeft()
        app.buttons["writing-reroll"].firstMatch.tap()
        XCTAssertTrue(app.buttons["Rerolled (1)"].waitForExistence(timeout: 5)
                      || app.staticTexts["Rerolled (1)"].exists)

        app.segmentedControls.buttons["Celestial Grimoire"].tap()
        let available = app.staticTexts["writing-grimoire-available"]
        XCTAssertTrue(available.waitForExistence(timeout: 5))
        XCTAssertEqual(available.label, 260.formatted())
        app.buttons["writing-grimoire-roll"].tap()
        XCTAssertTrue(app.staticTexts["Lantern Ward"].waitForExistence(timeout: 5))
        XCTAssertEqual(available.label, 160.formatted())
    }

    // The Grimoire's list is opened on its own screen, can take the Celestial
    // Grimoire compendium in one tap, and is searchable once it is long.
    func testWritingGrimoireImportsTheCompendium() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openWritingBook(app)
        let grimoire = app.segmentedControls.buttons["Celestial Grimoire"]
        XCTAssertTrue(grimoire.waitForExistence(timeout: 5))
        grimoire.tap()
        let entries = app.buttons["writing-grimoire-entries"]
        XCTAssertTrue(entries.waitForExistence(timeout: 5))
        entries.tap()
        XCTAssertTrue(app.staticTexts["Starsight"].waitForExistence(timeout: 5))

        app.buttons["writing-grimoire-import"].tap()
        let imported = app.staticTexts["writing-grimoire-imported"]
        XCTAssertTrue(imported.waitForExistence(timeout: 5))
        XCTAssertEqual(imported.label, "Added 2 perks")
        XCTAssertTrue(app.staticTexts["Heart Container"].waitForExistence(timeout: 5))

        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 5))
        search.tap()
        search.typeText("benevolence")
        XCTAssertTrue(app.staticTexts["Barriers and Shields"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["Starsight"].exists)
    }

    // A book with the systems off shows no roll sections until they are
    // switched on in its settings.
    func testWritingRollSectionsFollowTheBooksSettings() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openMore(app, "Writing")
        let keeper = app.buttons.matching(identifier: "writing-project").element(boundBy: 1)
        XCTAssertTrue(keeper.waitForExistence(timeout: 5))
        keeper.tap()
        XCTAssertTrue(app.segmentedControls.buttons["Chapters"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.segmentedControls.buttons["Chaos Gacha"].exists)
        app.navigationBars.buttons.element(boundBy: 0).tap()

        XCTAssertTrue(keeper.waitForExistence(timeout: 5))
        keeper.swipeLeft()
        app.buttons["writing-book-settings"].firstMatch.tap()
        let toggle = app.switches["writing-gacha-toggle"]
        XCTAssertTrue(toggle.waitForExistence(timeout: 5))
        toggle.switches.firstMatch.exists ? toggle.switches.firstMatch.tap() : toggle.tap()
        app.buttons["writing-details-save"].tap()
        keeper.tap()
        XCTAssertTrue(app.segmentedControls.buttons["Chaos Gacha"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.segmentedControls.buttons["Celestial Grimoire"].exists)
    }

    // A question rather than a change: asked from the composer, and an
    // answered one turned into a plan without starting over.
    func testCodeAnswerLinksTheIssueTheAgentFiled() {
        let app = XCUIApplication()
        app.launchArguments.append("-codeFixture")
        app.launch()
        selectTab(app, "Chat")
        let code = app.segmentedControls.buttons.element(boundBy: 1)
        XCTAssertTrue(code.waitForExistence(timeout: 5))
        code.tap()

        let answered = app.staticTexts["Where do Code-tab notifications come from?"]
        for _ in 0..<4 where !answered.waitForExistence(timeout: 2) { app.swipeDown() }
        answered.tap()
        let issue = app.descendants(matching: .any)["code-issue-31"]
        XCTAssertTrue(issue.waitForExistence(timeout: 5))
        XCTAssertEqual(issue.label, "Issue #31")
    }

    func testCodeQuestionIsAskedAndBecomesAPlan() {
        let app = XCUIApplication()
        app.launchArguments.append("-codeFixture")
        app.launch()
        selectTab(app, "Chat")
        let code = app.segmentedControls.buttons.element(boundBy: 1)
        XCTAssertTrue(code.waitForExistence(timeout: 5))
        code.tap()

        let ask = app.segmentedControls["code-new-mode"].buttons["Ask"]
        XCTAssertTrue(ask.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Run"].exists, "Do is the default")
        ask.tap()
        let prompt = app.textFields["code-new-prompt"]
        prompt.tap()
        prompt.typeText("Who reads the backup path?")
        let start = app.buttons["code-new-start"]
        XCTAssertEqual(start.label, "Ask")
        start.tap()
        // The new task is under "Working", below everything that needs you,
        // and a List only draws the rows on screen.
        let asked = app.staticTexts["Who reads the backup path?"]
        for _ in 0..<4 where !asked.waitForExistence(timeout: 2) { app.swipeUp() }
        XCTAssertTrue(asked.exists)

        let answered = app.staticTexts["Where do Code-tab notifications come from?"]
        for _ in 0..<4 where !answered.waitForExistence(timeout: 2) { app.swipeDown() }
        XCTAssertTrue(answered.exists)
        answered.tap()
        let plan = app.buttons["code-plan-from-answer"]
        XCTAssertTrue(plan.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["code-approve"].exists, "an answer has nothing to approve")
        plan.tap()
        XCTAssertTrue(app.staticTexts["Queued"].waitForExistence(timeout: 5))
        XCTAssertFalse(plan.exists)
    }

    func testWritingStartsANewBookAndOpensIt() {
        let app = XCUIApplication()
        app.launchArguments.append("-writingFixture")
        app.launch()
        openMore(app, "Writing")
        let add = app.buttons["writing-new-project"]
        XCTAssertTrue(add.waitForExistence(timeout: 5))
        add.tap()
        let title = app.textFields["writing-new-title"]
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        title.tap()
        title.typeText("Tide Charts")
        app.buttons["writing-new-create"].tap()
        XCTAssertTrue(app.navigationBars["Tide Charts"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["No chapters yet — tap + to start one."].exists)
    }

    func testLibraryCategoriesAndDownloadSettingsAreSeparate() {
        let app = XCUIApplication()
        app.launch()
        let isPad = UIDevice.current.userInterfaceIdiom == .pad
        XCTAssertEqual(tab(app, "Draw").exists, isPad)
        XCTAssertEqual(tab(app, "Study").exists, isPad)
        openMore(app, "Library")
        XCTAssertTrue(app.searchFields.firstMatch.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Filter books"].exists)
        XCTAssertFalse(app.buttons["library-study_sources"].exists)
        XCTAssertFalse(app.buttons["library-papers"].exists)
        XCTAssertFalse(app.buttons["Download library over Wi-Fi"].exists)
        if isPad {
            selectTab(app, "Study")
            let categories = [
                ("study_sources", "Documents"),
                ("papers", "Paper documents"),
                ("newspaper_frontpages", "Newspaper front pages"),
                ("wiki_articles", "Knowledge articles"),
            ]
            for (collection, title) in categories {
                let link = app.buttons["library-\(collection)"]
                XCTAssertTrue(link.waitForExistence(timeout: 5))
                link.tap()
                XCTAssertTrue(app.navigationBars[title].waitForExistence(timeout: 5))
                XCTAssertTrue(app.searchFields.firstMatch.exists)
                app.navigationBars.buttons["Study"].tap()
                XCTAssertTrue(app.buttons["library-study_sources"].waitForExistence(timeout: 5))
            }
        }
        openMore(app, "Settings")
        let downloads = app.buttons["Library downloads"]
        XCTAssertTrue(downloads.waitForExistence(timeout: 5))
        downloads.tap()
        XCTAssertTrue(app.buttons["Download library over Wi-Fi"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Remove downloaded media"].exists)
        XCTAssertTrue(app.switches["PDF books"].exists)
    }

    func testLibrarySwitchesToFoldersAndBackOutOfAFolder() {
        let app = XCUIApplication()
        app.launch()
        openMore(app, "Library")
        // Library mode: the sort pills.
        XCTAssertTrue(app.buttons["Latest"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Title"].exists)
        let mode = app.segmentedControls["library-mode"]
        XCTAssertTrue(mode.exists)
        mode.buttons["Folders"].tap()
        // Folders mode is a list of folders, with no sort pills.
        let unsorted = app.buttons["folder-unsorted"]
        XCTAssertTrue(unsorted.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Latest"].exists)
        unsorted.tap()
        XCTAssertTrue(app.navigationBars["Unsorted"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.searchFields.firstMatch.exists)
        app.navigationBars["Unsorted"].buttons.firstMatch.tap()
        XCTAssertTrue(unsorted.waitForExistence(timeout: 5))
        // The choice is remembered: back to Library mode for the next test.
        app.segmentedControls["library-mode"].buttons["Library"].tap()
        XCTAssertTrue(app.buttons["Latest"].waitForExistence(timeout: 5))
    }

    /// The pills sort the whole library, and picking one isn't a filter to
    /// reset. The source lives in the filter menu, where a folder has Sort.
    func testLibrarySortsFromThePillsAndFiltersBySourceFromTheMenu() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let reset = app.buttons["Reset filters"]
        XCTAssertTrue(app.staticTexts["The Long Way Round"].waitForExistence(timeout: 10))
        let filter = app.buttons["Filter books"]
        let unfiltered = filter.screenshot().pngRepresentation

        app.buttons["Title"].tap()
        XCTAssertTrue(app.buttons["Title"].isSelected)
        XCTAssertEqual(filter.screenshot().pngRepresentation, unfiltered, "a sort is not a filter")

        filter.tap()
        XCTAssertFalse(app.buttons["Recently read"].exists)
        let source = app.buttons["Source"]
        XCTAssertTrue(source.waitForExistence(timeout: 5))
        source.tap()
        XCTAssertTrue(app.buttons["AO3"].waitForExistence(timeout: 5))
        app.buttons["AO3"].tap()
        let reading = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(reading.waitForNonExistence(timeout: 5), "only AO3 books remain")
        XCTAssertTrue(app.staticTexts["Quiet Hours"].waitForExistence(timeout: 5))

        filter.tap()
        XCTAssertTrue(reset.waitForExistence(timeout: 5))
        reset.tap()
        XCTAssertTrue(app.buttons["Title"].isSelected, "Reset leaves the sort alone")
        app.buttons["Latest"].tap()
        XCTAssertTrue(reading.waitForExistence(timeout: 5), "and the source is gone")

        // A folder has no pills, so its sort stays in the menu.
        app.segmentedControls["library-mode"].buttons["Folders"].tap()
        let unsorted = app.buttons["folder-unsorted"]
        XCTAssertTrue(unsorted.waitForExistence(timeout: 5))
        unsorted.tap()
        XCTAssertTrue(filter.waitForExistence(timeout: 5))
        filter.tap()
        XCTAssertTrue(app.buttons["Recently read"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Source"].exists)
        // Dismiss the menu from the empty corner below it. The middle of the
        // screen is under the menu, and where its rows fall changes with every
        // row added: a tap there landed on a divider and left it open.
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.1, dy: 0.8)).tap()
        XCTAssertTrue(app.buttons["Recently read"].waitForNonExistence(timeout: 5), "the menu is dismissed")
        app.navigationBars["Unsorted"].buttons.firstMatch.tap()
        app.segmentedControls["library-mode"].buttons["Library"].tap()
    }

    /// Leaving the Library for More and coming back keeps the sort pills drawn.
    /// They used to vanish on the second visit while still taking up their row
    /// and still being in the accessibility tree, so only a picture tells.
    func testLibrarySortPillsSurviveLeavingAndReopening() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        var firstLook: XCUIScreenshot?
        for visit in 1...2 {
            openMore(app, "Library")
            XCTAssertTrue(app.staticTexts["The Long Way Round"].waitForExistence(timeout: 10))
            for label in ["Latest", "Recent", "Title"] {
                let pill = app.buttons[label]
                XCTAssertTrue(pill.waitForExistence(timeout: 5), "\(label) missing on visit \(visit)")
                XCTAssertTrue(pill.isHittable, "\(label) not hittable on visit \(visit)")
            }
            let latest = app.buttons["Latest"].screenshot()
            let shot = XCTAttachment(screenshot: latest)
            shot.name = "latest-pill-visit-\(visit)"
            add(shot)
            if let firstLook {
                // A clipped pill shows the background where the capsule was,
                // tens of levels apart; the same pill drawn twice has measured
                // 0.8 apart, so the comparison cannot be byte-for-byte.
                XCTAssertLessThan(meanPixelDifference(latest, firstLook), 4, "the pill is not drawn as it was on the first visit")
            } else {
                firstLook = latest
            }
            app.navigationBars["Library"].buttons["More"].tap()
        }
    }

    /// A fast flick towards the top offers the jump there, and using it lands
    /// on the top of the chapter. Scrolling down never offers it.
    func testAFastFlickUpOffersTheTopOfTheChapter() {
        let app = XCUIApplication()
        app.launchArguments += ["-libraryFixture", "-libraryLongBook"]
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["A Very Long Road"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        XCTAssertTrue(app.buttons["reader-menu"].waitForExistence(timeout: 10))
        let jump = app.buttons["reader-to-top"]

        for _ in 0..<3 { app.swipeUp(velocity: 6000) }
        XCTAssertFalse(jump.waitForExistence(timeout: 1))
        app.swipeDown(velocity: .slow)
        XCTAssertFalse(jump.waitForExistence(timeout: 1), "scrolling back to re-read isn't a flick")
        // A synthesized flick on a loaded simulator can arrive slower than it
        // was sent and read as ordinary scrolling, so allow it a second go
        // (from further down again); what must never offer the jump is the
        // slow scroll above, and that is still checked once, strictly.
        for attempt in 0..<3 {
            app.swipeDown(velocity: 6000)
            if jump.waitForExistence(timeout: 3) { break }
            if attempt < 2 { for _ in 0..<2 { app.swipeUp(velocity: 6000) } }
        }
        XCTAssertTrue(jump.exists, "a fast flick up offers the top of the chapter")
        jump.tap()
        XCTAssertTrue(app.buttons["chapter-next-top"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["chapter-next-top"].isHittable)
        XCTAssertFalse(jump.exists)
    }

    /// Going on to the next chapter takes the continue point away, and the
    /// chapter list agrees.
    func testNextChapterRemovesTheContinuePoint() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        // It opens at the continue point, in chapter 4.
        let chapters = app.buttons["Chapters"]
        XCTAssertTrue(chapters.waitForExistence(timeout: 10))
        chapters.tap()
        // The resume link and the bookmark read the same. They no longer fit
        // on one screen (the update section above the bookmarks has grown), so
        // the bookmark is the "Continue: " row below the Bookmarks heading,
        // found by scrolling to it rather than by counting what is on screen.
        let rows = app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Continue: "))
        XCTAssertTrue(rows.firstMatch.waitForExistence(timeout: 5))
        let resumeLabel = rows.firstMatch.label
        let heading = app.staticTexts["Bookmarks"]
        func bookmarkRows() -> [XCUIElement] {
            for _ in 0..<4 where !heading.exists { app.swipeUp() }
            guard heading.exists else { return [] }
            return rows.allElementsBoundByIndex.filter { $0.frame.minY > heading.frame.maxY - 1 }
        }
        XCTAssertEqual(bookmarkRows().map(\.label), [resumeLabel], "the bookmark reads like the resume link")
        for _ in 0..<5 { app.swipeDown() }
        rows.firstMatch.tap()

        let next = app.buttons["chapter-next-top"]
        // All the way up: part-way, it can count as hittable under the bar.
        for _ in 0..<5 { app.swipeDown() }
        // A tap while the swipe is still settling only stops the scroll.
        let removed = app.staticTexts["Continue point removed"]
        for _ in 0..<3 where !removed.exists {
            next.tap()
            _ = removed.waitForExistence(timeout: 2)
        }
        XCTAssertTrue(removed.exists)
        chapters.tap()
        XCTAssertTrue(rows.firstMatch.waitForExistence(timeout: 5))
        XCTAssertEqual(rows.firstMatch.label, resumeLabel, "the resume link is still there")
        XCTAssertEqual(bookmarkRows().count, 0, "only the resume link is left")
        // Below the bookmarks, where the list hasn't built it yet.
        let queued = app.staticTexts["Bookmark removed on device · Waiting to sync"]
        for _ in 0..<3 where !queued.exists { app.swipeUp() }
        XCTAssertTrue(queued.waitForExistence(timeout: 5),
                      "the queued removal doesn't read as a save")
    }

    /// A book with chapters still to come opens on the device's copy and
    /// fetches the rest behind it. Its last chapter here must not be a dead
    /// end: the reader picks up chapters as they land and Next appears.
    func testTheReaderOffersNextOnceTheRestOfTheBookArrives() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["Field Notes on Dragons"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        // Opens at its first chapter; three of ten are on the device.
        XCTAssertTrue(app.navigationBars["Chapter 1"].waitForExistence(timeout: 10))
        let next = app.buttons["chapter-next-top"]
        for title in ["Chapter 2", "Chapter 3"] {
            for _ in 0..<5 { app.swipeDown() }
            XCTAssertTrue(next.waitForExistence(timeout: 5))
            next.tap()
            XCTAssertTrue(app.navigationBars[title].waitForExistence(timeout: 5))
        }
        // The last chapter on the device when the book was opened: Next
        // arrives with the download rather than never.
        for _ in 0..<5 { app.swipeDown() }
        XCTAssertTrue(next.waitForExistence(timeout: 20), "no Next once chapter 4 downloaded")
        next.tap()
        XCTAssertTrue(app.navigationBars["Chapter 4"].waitForExistence(timeout: 5))
    }

    /// Finishing a forum chapter with the bottom Next and no like asks first:
    /// Cancel stays, Like and continue likes it on the way out. The top Next
    /// is skipping ahead, and never asks (testNextChapterRemovesTheContinuePoint).
    func testBottomNextOnAnUnlikedChapterAsksToLikeIt() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        // The continue point is in chapter 4, which has no like.
        XCTAssertTrue(app.navigationBars["Chapter 4"].waitForExistence(timeout: 10))
        let like = app.buttons["reader-like"]
        XCTAssertEqual(like.value as? String, "Not liked")

        let next = app.buttons["chapter-next-bottom"]
        for _ in 0..<40 where !(next.exists && next.isHittable) { app.swipeUp() }
        app.swipeUp()
        next.tap()
        let alert = app.alerts["You haven't liked this chapter"]
        XCTAssertTrue(alert.waitForExistence(timeout: 5))
        alert.buttons["Cancel"].tap()
        XCTAssertTrue(app.navigationBars["Chapter 4"].exists, "Cancel stays in the chapter")

        next.tap()
        XCTAssertTrue(alert.waitForExistence(timeout: 5))
        alert.buttons["Like and continue"].firstMatch.tap()
        XCTAssertTrue(app.navigationBars["Chapter 5"].waitForExistence(timeout: 5))

        let previous = app.buttons["chapter-previous-top"]
        for _ in 0..<5 { app.swipeDown() }
        XCTAssertTrue(previous.waitForExistence(timeout: 5))
        previous.tap()
        XCTAssertTrue(app.navigationBars["Chapter 4"].waitForExistence(timeout: 5))
        XCTAssertTrue((like.value as? String)?.hasPrefix("Liked") == true, "liked on the way out")
        // Liked now: the bottom Next goes straight on.
        for _ in 0..<40 where !(next.exists && next.isHittable) { app.swipeUp() }
        app.swipeUp()
        next.tap()
        XCTAssertTrue(app.navigationBars["Chapter 5"].waitForExistence(timeout: 5))
        XCTAssertFalse(alert.exists)
    }

    /// Reading to the end of the chapter removes it too.
    func testFinishingAChapterRemovesTheContinuePoint() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        XCTAssertTrue(app.buttons["reader-menu"].waitForExistence(timeout: 10))
        let removed = app.staticTexts.containing(NSPredicate(format: "label ENDSWITH %@", "Continue point removed")).firstMatch
        for _ in 0..<8 where !removed.exists { app.swipeUp() }
        XCTAssertTrue(removed.waitForExistence(timeout: 5))
    }

    /// The filter menu has no tag picker (fics bring hundreds of user tags),
    /// the server refresh sits beside it, and only a fic from a site can be
    /// asked to update.
    func testLibraryOffersServerUpdatesButNoTagFilter() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        XCTAssertTrue(app.buttons["Refresh library on server"].waitForExistence(timeout: 10))
        app.buttons["Filter books"].tap()
        XCTAssertTrue(app.buttons["Reset filters"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["All tags"].exists)
        XCTAssertFalse(app.staticTexts["All tags"].exists)
        app.buttons["Reset filters"].tap()

        let forumFic = app.staticTexts["Ashes of the Old Guard"]
        XCTAssertTrue(forumFic.waitForExistence(timeout: 10))
        forumFic.press(forDuration: 1.2)
        XCTAssertTrue(app.buttons["Check for updates"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Re-read edited chapters"].exists)
    }

    /// A left swipe drops a fic with a rating and a review: it leaves the
    /// library at once, offline, and waits under the Archived shelf filter
    /// beside the fixture's already-dropped book.
    func testDroppingAFicWithAReviewMovesItToTheArchive() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let row = app.staticTexts["Quiet Hours"]
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        XCTAssertFalse(app.staticTexts["Abandoned Quest"].exists)
        row.swipeLeft()
        let drop = app.buttons["Drop"]
        XCTAssertTrue(drop.waitForExistence(timeout: 5))
        drop.tap()
        XCTAssertTrue(app.navigationBars["Drop this fic"].waitForExistence(timeout: 5))
        app.buttons["rating-star-2"].tap()
        let review = app.textFields["fic-review-text"].exists ? app.textFields["fic-review-text"] : app.textViews["fic-review-text"]
        review.tap()
        review.typeText("Stopped caring about the cast.")
        app.buttons["fic-review-save"].tap()
        XCTAssertTrue(row.waitForNonExistence(timeout: 5))

        app.buttons["Filter books"].tap()
        let shelf = app.buttons["Shelf"]
        XCTAssertTrue(shelf.waitForExistence(timeout: 5))
        shelf.tap()
        let archived = app.buttons["Archived (finished & dropped)"]
        XCTAssertTrue(archived.waitForExistence(timeout: 5))
        archived.tap()
        XCTAssertTrue(app.staticTexts["Quiet Hours"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Abandoned Quest"].exists)
        XCTAssertTrue(app.staticTexts["Dropped"].exists)
    }

    /// A book's chapter list says which chapters were read and what the forum
    /// showed as the user's reaction, lists every tag, and a swipe marks one read.
    func testChapterListShowsReadMarksReactionsAndTags() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label == '3 unread'")).firstMatch.exists)
        book.tap()
        let chapters = app.buttons["Chapters"]
        XCTAssertTrue(chapters.waitForExistence(timeout: 10))
        chapters.tap()
        XCTAssertTrue(app.staticTexts["2 of 5 chapters read · reacted on 1"].waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["Slice of Life"].exists)
        let list = app.collectionViews.firstMatch
        let liked = app.staticTexts["Like"]
        for _ in 0..<4 where !liked.isHittable { list.swipeUp() }
        XCTAssertTrue(liked.exists)
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Not reacted'")).firstMatch.exists)
        // The fixture's chapter ids: the book id's prefix, its last two characters, the index.
        let third = app.buttons["chapter-row-01K8BBBBBBBBBBBBBBBBBB0102"]
        for _ in 0..<4 where !third.isHittable { list.swipeUp() }
        third.swipeRight()
        let markRead = app.buttons["Read"]
        XCTAssertTrue(markRead.waitForExistence(timeout: 5))
        markRead.tap()
        for _ in 0..<4 where !app.staticTexts["3 of 5 chapters read · reacted on 1"].exists { list.swipeDown() }
        XCTAssertTrue(app.staticTexts["3 of 5 chapters read · reacted on 1"].waitForExistence(timeout: 5))
    }

    /// A forum chapter can be liked from the reader: it shows liked at once,
    /// waiting to be sent, and the chapter list says so too.
    func testAForumChapterCanBeLikedFromTheReader() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        let like = app.buttons["reader-like"]
        XCTAssertTrue(like.waitForExistence(timeout: 10))
        XCTAssertEqual(like.value as? String, "Not liked")
        like.tap()
        XCTAssertEqual(like.value as? String, "Liked, waiting to send")
        XCTAssertTrue(app.staticTexts["Liked · Sent to the forum when connected"].waitForExistence(timeout: 5))
        app.buttons["reader-menu"].tap()
        XCTAssertTrue(app.buttons["reader-refetch-chapter"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["reader-open-on-site"].exists)
    }

    /// A book on none of the user's lists on its site is under Backlog.
    func testTheBacklogFolderHoldsBooksOnNoSiteList() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let mode = app.segmentedControls["library-mode"]
        XCTAssertTrue(mode.waitForExistence(timeout: 10))
        mode.buttons["Folders"].tap()
        let backlog = app.buttons["folder-backlog"]
        XCTAssertTrue(backlog.waitForExistence(timeout: 5))
        backlog.tap()
        XCTAssertTrue(app.staticTexts["Field Notes on Dragons"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["The Long Way Round"].exists)
        app.navigationBars["Backlog"].buttons.firstMatch.tap()
        app.segmentedControls["library-mode"].buttons["Library"].tap()
    }

    /// The book list pages itself as it is scrolled: the 70th book, past the
    /// first page of 50, is reached by scrolling alone, with no button to press.
    func testLibraryLoadsTheNextPageWhenScrolledToTheEnd() {
        let app = XCUIApplication()
        app.launchArguments += ["-libraryFixture", "-libraryManyBooks"]
        app.launch()
        openMore(app, "Library")
        XCTAssertTrue(app.staticTexts["The Long Way Round"].waitForExistence(timeout: 10))

        // Oldest of all, so last in the default sort.
        let last = app.staticTexts["Filler Book 62"]
        for _ in 0..<30 where !(last.exists && last.isHittable) { app.swipeUp() }
        XCTAssertTrue(last.waitForExistence(timeout: 5), "Scrolling reached the second page")
        XCTAssertFalse(app.buttons.matching(NSPredicate(format: "label BEGINSWITH %@", "Load more")).firstMatch.exists)
        XCTAssertFalse(app.descendants(matching: .any)["load-more"].exists, "Nothing left to load")
    }

    /// Settings → Library downloads imports a fic by its link: a page that
    /// isn't one is turned away on the phone, and a fic link needs a server.
    func testSettingsImportsAFicByLink() {
        let app = XCUIApplication()
        app.launch()
        openMore(app, "Settings")
        let downloads = app.buttons["Library downloads"]
        XCTAssertTrue(downloads.waitForExistence(timeout: 5))
        downloads.tap()
        let field = app.textFields["fic-import-link"]
        XCTAssertTrue(field.waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Paste"].exists)
        let importButton = app.buttons["Import"]
        XCTAssertFalse(importButton.isEnabled, "nothing to import yet")

        field.tap()
        field.typeText("https://example.com/threads/1")
        importButton.tap()
        XCTAssertTrue(app.alerts.staticTexts.containing(NSPredicate(format: "label BEGINSWITH %@", "That isn’t a link to a fic"))
            .firstMatch.waitForExistence(timeout: 5))
        app.alerts.buttons["OK"].tap()

        // At the end of the text, so the deletes take all of it.
        field.coordinate(withNormalizedOffset: CGVector(dx: 0.98, dy: 0.5)).tap()
        field.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 40))
        field.typeText("https://archiveofourown.org/works/42")
        importButton.tap()
        XCTAssertTrue(app.alerts.staticTexts["Sign in to import fics."].waitForExistence(timeout: 5))
    }

    /// Opening a fic that isn't on the device downloads it in front of
    /// everything else, saying so, until its chapters are there to read. The
    /// fixture's stand-in server answers slowly so the progress can be seen.
    func testOpeningAFicThatIsNotDownloadedShowsItDownloading() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["Ashes of the Old Guard"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        let progress = app.descendants(matching: .any)["fic-download-progress"]
        XCTAssertTrue(progress.waitForExistence(timeout: 10), "The book says it is downloading")
        let finished = XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"), object: progress)
        XCTAssertEqual(XCTWaiter.wait(for: [finished], timeout: 60), .completed, "The download finishes")
        // Below the book's shelf, review and tags.
        let first = app.staticTexts["Chapter 1"]
        for _ in 0..<4 where !first.exists { app.collectionViews.firstMatch.swipeUp() }
        XCTAssertTrue(first.exists, "and its chapters are there to read")

        // Back in the list it is marked as downloaded, as the one already on
        // the device is, and the half-downloaded one isn't.
        app.navigationBars.buttons.firstMatch.tap()
        func badge(_ title: String) -> XCUIElement {
            app.cells.containing(.staticText, identifier: title).descendants(matching: .any)["book-downloaded"]
        }
        XCTAssertTrue(badge("Ashes of the Old Guard").waitForExistence(timeout: 5))
        XCTAssertTrue(badge("The Long Way Round").exists)
        XCTAssertFalse(badge("Field Notes on Dragons").exists)

        // A fic the server can't send says so, with a way to try again.
        let missing = app.staticTexts["Deleted Upstream"]
        if !missing.waitForExistence(timeout: 5) || !missing.isHittable { app.swipeUp() }
        missing.tap()
        XCTAssertTrue(app.buttons["Try again"].waitForExistence(timeout: 15))
    }

    /// The continue point can be moved again before the last move has synced:
    /// with no server, nothing ever syncs, so the second move used to be refused.
    func testContinuePointMovesAgainBeforeItSyncs() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        let menu = app.buttons["reader-menu"]
        let saved = app.staticTexts["Continue point saved here · Syncs when connected"]
        for _ in 0..<2 {
            XCTAssertTrue(menu.waitForExistence(timeout: 10))
            menu.tap()
            let item = app.buttons["Continue"]
            XCTAssertTrue(item.waitForExistence(timeout: 5))
            item.tap()
            XCTAssertTrue(saved.waitForExistence(timeout: 5))
            XCTAssertFalse(app.alerts.firstMatch.exists, "a second move isn't refused")
            if app.buttons["Next"].exists { app.buttons["Next"].tap() }
        }
    }

    /// A book with more than one threadmark category lists each under its own
    /// tab, and Next/Previous sit above the chapter as well as below it.
    func testChapterCategoriesAreTabsAndNextIsAtTheTopToo() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()

        // It opens partway into chapter 4, the continue point; its list
        // opens on that chapter's tab.
        let chapters = app.buttons["Chapters"]
        XCTAssertTrue(chapters.waitForExistence(timeout: 10))
        chapters.tap()
        let threadmarks = app.buttons["chapter-tab-Threadmarks"]
        let sidestory = app.buttons["chapter-tab-Sidestory"]
        // Below the book's shelf, review and tags.
        XCTAssertTrue(app.buttons["book-shelf-menu"].waitForExistence(timeout: 10))
        for _ in 0..<4 where !threadmarks.isHittable { app.collectionViews.firstMatch.swipeUp() }
        XCTAssertTrue(threadmarks.waitForExistence(timeout: 10))
        XCTAssertTrue(sidestory.exists)
        XCTAssertTrue(app.staticTexts["Chapter 2"].exists)
        XCTAssertFalse(app.staticTexts["Sidestory: Market Day"].exists)
        attach(app, "threadmarks tab")

        sidestory.tap()
        let omake = app.staticTexts["Sidestory: Market Day"]
        XCTAssertTrue(omake.waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["Chapter 2"].exists)
        attach(app, "sidestory tab")
        omake.tap()
        XCTAssertTrue(app.navigationBars["Sidestory: Market Day"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["chapter-next-top"].exists, "a lone sidestory has nothing either side")
        XCTAssertFalse(app.buttons["chapter-previous-top"].exists)
        app.navigationBars.buttons.element(boundBy: 0).tap()

        threadmarks.tap()
        let second = app.staticTexts["Chapter 2"]
        for _ in 0..<6 where !(second.exists && second.isHittable) { app.swipeUp() }
        XCTAssertTrue(second.isHittable)
        second.tap()
        // A chapter opens where it was last left; other tests read this one.
        let topNext = app.buttons["chapter-next-top"]
        XCTAssertTrue(app.navigationBars["Chapter 2"].waitForExistence(timeout: 10))
        for _ in 0..<15 where !(topNext.exists && topNext.isHittable) { app.swipeDown() }
        XCTAssertTrue(topNext.isHittable, "Next is at the top of the chapter")
        XCTAssertTrue(app.buttons["chapter-previous-top"].isHittable)
        attach(app, "top of chapter")
        topNext.tap()
        XCTAssertTrue(app.navigationBars["Chapter 3"].waitForExistence(timeout: 5))
        app.navigationBars.buttons.element(boundBy: 0).tap()

        let fifth = app.staticTexts["Chapter 5"]
        for _ in 0..<6 where !(fifth.exists && fifth.isHittable) { app.swipeUp() }
        XCTAssertTrue(fifth.isHittable)
        fifth.tap()
        XCTAssertTrue(app.buttons["chapter-previous-top"].waitForExistence(timeout: 10))
        XCTAssertFalse(app.buttons["chapter-next-top"].exists, "the last threadmark doesn't run on into the sidestory")
    }

    /// A chapter's picture shows (fetched from the stand-in server and kept),
    /// and its coloured and monospaced lines read as text of their own.
    func testChapterShowsItsPictureAndStyledText() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        let chapters = app.buttons["Chapters"]
        XCTAssertTrue(chapters.waitForExistence(timeout: 10))
        chapters.tap()
        let second = app.staticTexts["Chapter 2"]
        for _ in 0..<6 where !(second.exists && second.isHittable) { app.swipeUp() }
        second.tap()

        // An earlier run may have left this chapter's reading position at its end.
        let top = app.buttons["chapter-next-top"]
        XCTAssertTrue(app.navigationBars["Chapter 2"].waitForExistence(timeout: 10))
        for _ in 0..<15 where !(top.exists && top.isHittable) { app.swipeDown() }
        XCTAssertTrue(top.isHittable)
        // It loads a moment after its chapter: give it time before each swipe.
        let picture = app.images["A map of the coast"]
        for _ in 0..<4 where !picture.waitForExistence(timeout: 3) { app.swipeUp(velocity: .slow) }
        XCTAssertTrue(picture.exists, "the picture is drawn, not its alt text")
        XCTAssertFalse(app.staticTexts["Picture not on this device"].exists)
        for _ in 0..<3 where !picture.isHittable || picture.frame.maxY > app.frame.height * 0.6 { app.swipeUp(velocity: .slow) }
        XCTAssertGreaterThan(picture.frame.height, 60)
        let red = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "The bell rang out red")).firstMatch
        let typed = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "SYSTEM: Quest accepted.")).firstMatch
        XCTAssertTrue(red.exists)
        XCTAssertTrue(typed.exists)
        attach(app, "picture and styled text")
    }

    /// A forum book whose original posts are all on the server has a
    /// checkmark; one without doesn't.
    func testForumHTMLCheckmark() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        XCTAssertTrue(app.staticTexts["The Long Way Round"].waitForExistence(timeout: 10))
        app.staticTexts["The Long Way Round"].tap()
        let chapters = app.buttons["Chapters"]
        XCTAssertTrue(chapters.waitForExistence(timeout: 10))
        chapters.tap()
        let saved = app.staticTexts["Forum HTML saved"]
        for _ in 0..<6 where !saved.exists { app.swipeDown() }
        for _ in 0..<4 where !saved.exists { app.swipeUp() }
        XCTAssertTrue(saved.exists)
        let chapterMarks = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "Forum HTML saved"))
        XCTAssertEqual(chapterMarks.count, 0, "a book with every post has no per-chapter marks")
        attach(app, "book checkmark")

        app.terminate()
        app.launch()
        openMore(app, "Library")
        let other = app.staticTexts["Ashes of the Old Guard"]
        XCTAssertTrue(other.waitForExistence(timeout: 10))
        other.tap()
        let missing = app.staticTexts["Forum HTML not saved"]
        for _ in 0..<4 where !missing.waitForExistence(timeout: 3) { app.swipeUp() }
        XCTAssertTrue(missing.exists)

        // A book missing some posts marks the chapters that have theirs:
        // here only the first of two.
        app.terminate()
        app.launchArguments.append("-libraryLongBook")
        app.launch()
        openMore(app, "Library")
        let long = app.staticTexts["A Very Long Road"]
        XCTAssertTrue(long.waitForExistence(timeout: 10))
        long.tap()
        XCTAssertTrue(chapters.waitForExistence(timeout: 10))
        chapters.tap()
        // A row reads as one element, so its mark is part of its label.
        let marks = app.buttons.matching(NSPredicate(format: "label CONTAINS %@", "Forum HTML saved"))
        for _ in 0..<4 where !marks.firstMatch.exists { app.swipeUp() }
        XCTAssertTrue(marks.firstMatch.exists)
        XCTAssertEqual(marks.count, 1)
        attach(app, "chapter checkmarks")
    }

    /// A forum post's [SPOILER] reads as on the forum: its title is a button,
    /// and what it hides isn't drawn until that is tapped.
    func testChapterSpoilerStaysClosedUntilTapped() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        let chapters = app.buttons["Chapters"]
        XCTAssertTrue(chapters.waitForExistence(timeout: 10))
        chapters.tap()
        let third = app.staticTexts["Chapter 3"]
        for _ in 0..<6 where !(third.exists && third.isHittable) { app.swipeUp() }
        third.tap()
        XCTAssertTrue(app.navigationBars["Chapter 3"].waitForExistence(timeout: 10))

        let toggle = app.buttons.matching(identifier: "chapter-spoiler").firstMatch
        for _ in 0..<6 where !(toggle.exists && toggle.isHittable) { app.swipeUp(velocity: .slow) }
        XCTAssertTrue(toggle.isHittable)
        XCTAssertTrue(toggle.label.contains("Status Sheet"))
        let hidden = app.staticTexts.containing(NSPredicate(format: "label CONTAINS %@", "Strength 12")).firstMatch
        XCTAssertFalse(hidden.exists, "closed, as on the forum")

        toggle.tap()
        XCTAssertTrue(hidden.waitForExistence(timeout: 5))
        attach(app, "spoiler open")
        toggle.tap()
        XCTAssertFalse(hidden.waitForExistence(timeout: 1))
    }

    /// A forum fic can be asked for its latest chapters from its book page,
    /// not only from the library's long press, and not from the reader's menu. With no server, asking says to sign in. An EPUB has no source.
    func testLatestChaptersCanBeAskedForFromTheBookPage() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()

        let menu = app.buttons["reader-menu"]
        XCTAssertTrue(menu.waitForExistence(timeout: 10))
        menu.tap()
        // The reader's menu is about the chapter open in it; updating the
        // whole fic is the book page's.
        XCTAssertTrue(app.buttons["reader-refetch-chapter"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Get latest chapters"].exists)
        XCTAssertFalse(app.buttons["Re-download all chapters"].exists)
        app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.15)).tap()
        let signIn = app.staticTexts["Sign in to update fics on the server."]

        app.buttons["Chapters"].tap()
        let fromBook = app.buttons["fic-check-updates"]
        XCTAssertTrue(fromBook.waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["fic-reread-chapters"].exists)
        XCTAssertTrue(app.buttons["fic-redownload-chapters"].exists)
        attach(app, "book page")
        fromBook.tap()
        XCTAssertTrue(signIn.waitForExistence(timeout: 5))
        app.alerts.buttons.firstMatch.tap()

        app.terminate()
        app.launch()
        openMore(app, "Library")
        let epub = app.staticTexts["The Lighthouse Keeper"]
        for _ in 0..<6 where !epub.isHittable { app.swipeUp() }
        epub.tap()
        XCTAssertTrue(menu.waitForExistence(timeout: 10))
        menu.tap()
        XCTAssertTrue(app.buttons["Bookmark"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["reader-check-updates"].exists, "an EPUB has nowhere to update from")
    }

    /// A chapter reads as formatted text, its size is kept on the device,
    /// and the end of the chapter clears the floating menu and the tab bar.
    func testChapterIsFormattedSizedAndClearsTheBottomControls() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        let size = app.buttons["reader-text-size"]
        XCTAssertTrue(size.waitForExistence(timeout: 10))
        attach(app, "chapter")
        XCTAssertFalse(app.staticTexts["Reading position stays on this device."].exists, "no status bar")

        size.tap()
        let larger = app.buttons["reader-text-larger"]
        XCTAssertTrue(larger.waitForExistence(timeout: 5))
        larger.tap(); larger.tap()
        app.tap() // close the menu
        XCTAssertEqual(size.value as? String, "23 points")
        attach(app, "larger text")

        app.terminate()
        app.launch()
        openMore(app, "Library")
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        XCTAssertTrue(size.waitForExistence(timeout: 10))
        XCTAssertEqual(size.value as? String, "23 points", "the size is kept on the device")

        // The scene break in the middle of the chapter is a line of its own.
        let sceneBreak = app.staticTexts["* * *"]
        for _ in 0..<12 where !sceneBreak.exists { app.swipeUp() }
        XCTAssertTrue(sceneBreak.exists)

        let next = app.buttons["chapter-next-bottom"]
        for _ in 0..<40 where !(next.exists && next.isHittable) { app.swipeUp() }
        app.swipeUp(); app.swipeUp()
        XCTAssertTrue(next.isHittable)
        let menu = app.buttons["reader-menu"]
        XCTAssertFalse(next.frame.intersects(menu.frame), "Next clears the menu button")
        let previous = app.buttons["chapter-previous-bottom"]
        if previous.exists { XCTAssertFalse(previous.frame.intersects(menu.frame), "Previous clears the menu button") }
        if app.tabBars.firstMatch.exists {
            XCTAssertLessThanOrEqual(next.frame.maxY, app.tabBars.firstMatch.frame.minY, "Next clears the tab bar")
        }
        attach(app, "end of chapter")

        size.tap()
        XCTAssertTrue(app.buttons["Default size"].waitForExistence(timeout: 5))
        app.buttons["Default size"].tap()
        app.tap()
        XCTAssertEqual(size.value as? String, "19 points")
    }

    func testDrawingWorkspaceReopensWithoutAServer() {
        let app = XCUIApplication()
        app.launch()
        guard UIDevice.current.userInterfaceIdiom == .pad else {
            XCTAssertFalse(tab(app, "Draw").exists)
            return
        }
        tab(app, "Draw").tap()
        let newDrawing = app.buttons["New drawing"]
        XCTAssertTrue(newDrawing.waitForExistence(timeout: 10))
        newDrawing.tap()
        let page = app.staticTexts["Untitled drawing"].firstMatch
        // Existing notebooks can push Drawings below the List's loaded rows.
        for _ in 0..<12 where !page.exists { app.swipeUp() }
        XCTAssertTrue(page.waitForExistence(timeout: 5))
        page.tap()
        XCTAssertTrue(app.buttons["Save locally"].waitForExistence(timeout: 5))
        app.terminate()
        app.launch()
        tab(app, "Draw").tap()
        for _ in 0..<12 where !page.exists { app.swipeUp() }
        XCTAssertTrue(page.waitForExistence(timeout: 5))
    }

    func testNotebookFillsTheWindowContinuesFromDrawAndSavesToTheJournal() {
        let app = XCUIApplication()
        app.launch()
        let notes = app.buttons["capture-notes"]
        guard UIDevice.current.userInterfaceIdiom == .pad else {
            XCTAssertTrue(app.textViews["Journal text"].waitForExistence(timeout: 10))
            XCTAssertFalse(notes.exists)
            XCTAssertFalse(app.buttons["capture-newspaper"].exists)
            return
        }
        XCTAssertTrue(notes.waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons["capture-newspaper"].exists)
        detachDraftNotes(app)
        notes.tap()
        XCTAssertTrue(app.buttons["notebook-save"].waitForExistence(timeout: 10))
        // Full window: no tab is left to tap.
        let journalTabs = app.descendants(matching: .any).matching(identifier: "Journal").allElementsBoundByIndex
        XCTAssertFalse(journalTabs.contains { $0.isHittable })

        app.buttons["notebook-add-page"].tap()
        XCTAssertEqual(app.buttons["notebook-page"].label, "2 / 2")
        // The video and For review live in the menu beside the picture one.
        let more = app.buttons["notebook-more"]
        more.tap()
        XCTAssertTrue(app.buttons["notebook-youtube"].waitForExistence(timeout: 5))
        app.buttons["notebook-youtube"].tap()
        let link = app.alerts.textFields["YouTube video URL"]
        XCTAssertTrue(link.waitForExistence(timeout: 5))
        link.typeText("https://youtu.be/M7lc1UVf-VE")
        app.alerts.buttons["Add"].tap()
        more.tap()
        XCTAssertTrue(app.buttons["YouTube video added"].waitForExistence(timeout: 5))
        let forReview = app.buttons["notebook-for-review"]
        XCTAssertTrue(forReview.exists)
        XCTAssertFalse(forReview.isSelected, "For review starts off")
        snapshot(app, "notebook-menu")
        forReview.tap()

        // Back saves it; Draw lists it to continue, as the entry draft's notes.
        app.navigationBars.buttons.element(boundBy: 0).tap()
        tab(app, "Draw").tap()
        let row = app.staticTexts.containing(NSPredicate(format: "label CONTAINS '2 pages'")).firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["In the journal draft"].firstMatch.exists)
        row.tap()
        XCTAssertTrue(app.buttons["notebook-save"].waitForExistence(timeout: 10))
        XCTAssertEqual(app.buttons["notebook-page"].label, "1 / 2")
        // The switch is kept with the notebook.
        app.buttons["notebook-more"].tap()
        XCTAssertTrue(app.buttons["notebook-for-review"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["notebook-for-review"].isSelected, "For review didn't stay on")
        app.buttons["notebook-for-review"].tap()
        app.buttons["notebook-more"].tap()
        XCTAssertFalse(app.buttons["notebook-for-review"].isSelected)
        app.buttons["notebook-for-review"].tap()
        app.buttons["notebook-save"].tap()
        // Saving goes back to Draw, where it now reads as filed.
        XCTAssertTrue(app.staticTexts["Saved to journal"].firstMatch.waitForExistence(timeout: 10)
                      || app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH 'Saved to journal'")).firstMatch.waitForExistence(timeout: 5))

        tab(app, "Journal").tap()
        let video = app.staticTexts["1 link"].firstMatch
        XCTAssertTrue(video.waitForExistence(timeout: settle))
        video.tap()
        XCTAssertTrue(app.staticTexts["Saved link"].firstMatch.waitForExistence(timeout: settle))
    }

    func testNotesComeBackFromTheEntryDraftAndSaveWithIt() {
        let app = XCUIApplication()
        app.launch()
        let notes = app.buttons["capture-notes"]
        guard UIDevice.current.userInterfaceIdiom == .pad else { return }
        XCTAssertTrue(notes.waitForExistence(timeout: 10))
        detachDraftNotes(app)
        notes.tap()
        XCTAssertTrue(app.buttons["notebook-save"].waitForExistence(timeout: 10))
        app.buttons["notebook-add-page"].tap()
        XCTAssertEqual(app.buttons["notebook-page"].label, "2 / 2")

        // Back, then Notes again: the same two pages, not a fresh notebook.
        app.navigationBars.buttons.element(boundBy: 0).tap()
        let row = app.buttons["capture-draft-notes"]
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        notes.tap()
        XCTAssertTrue(app.buttons["notebook-save"].waitForExistence(timeout: 10))
        XCTAssertEqual(app.buttons["notebook-page"].label.hasSuffix("/ 2"), true)
        XCTAssertEqual(app.buttons["notebook-save"].label, "Save")
        app.navigationBars.buttons.element(boundBy: 0).tap()
        // The row opens them too.
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        row.tap()
        XCTAssertTrue(app.buttons["notebook-save"].waitForExistence(timeout: 10))
        XCTAssertEqual(app.buttons["notebook-page"].label.hasSuffix("/ 2"), true)
        app.navigationBars.buttons.element(boundBy: 0).tap()

        // Saving the entry takes the notes with it; the next Notes is a new notebook.
        let editor = app.textViews["Journal text"]
        XCTAssertTrue(editor.waitForExistence(timeout: 10))
        editor.tap()
        editor.typeText("Evening notes")
        app.buttons["Save"].tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: 10))
        XCTAssertFalse(row.exists)
        notes.tap()
        XCTAssertTrue(app.buttons["notebook-save"].waitForExistence(timeout: 10))
        XCTAssertEqual(app.buttons["notebook-page"].label, "1 / 1")
    }

    func testCaptureSurvivesTerminationWithoutAServer() {
        let app = XCUIApplication()
        app.launch()
        let text = "Offline capture \(UUID().uuidString.prefix(8))"
        let editor = app.textViews["Journal text"]
        XCTAssertTrue(editor.waitForExistence(timeout: 10))
        editor.tap()
        editor.typeText(text)
        app.buttons["Save"].tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: 5))
        app.terminate()
        app.launch()
        tab(app, "Journal").tap()
        XCTAssertTrue(app.staticTexts[text].waitForExistence(timeout: 10))
        let search = app.searchFields.firstMatch
        XCTAssertTrue(search.waitForExistence(timeout: 5))
        search.tap()
        search.typeText(text)
        XCTAssertTrue(app.staticTexts[text].waitForExistence(timeout: 5))
        search.typeText("ZZZZZZ")
        XCTAssertTrue(app.staticTexts["No matching entries"].waitForExistence(timeout: 5))
        search.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: 6))
        XCTAssertTrue(app.staticTexts[text].waitForExistence(timeout: 5))
        app.staticTexts[text].tap()
        XCTAssertTrue(app.staticTexts["Saved on device · Waiting to sync"].exists)
        XCTAssertTrue(app.staticTexts["Original text"].exists)
    }

    /// An entry a sync brings in above where the reader is doesn't move what
    /// they're reading: the feed holds its place by the card at the top.
    func testAnEntryArrivingAboveKeepsTheFeedWhereItWas() {
        let app = XCUIApplication()
        app.launchArguments += ["-journalFeedFixture", "-journalFeedArrival"]
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Journal"].tap()
        XCTAssertTrue(app.staticTexts["Fixture later"].waitForExistence(timeout: 10))

        // Down among the older entries; whichever is on screen is the one being read.
        app.swipeUp(); app.swipeUp()
        let filler = NSPredicate(format: "label BEGINSWITH 'Filler '")
        let onScreen = app.staticTexts.matching(filler).allElementsBoundByIndex.filter { $0.isHittable }
        XCTAssertGreaterThan(onScreen.count, 1, "scrolled down to the older entries")
        guard onScreen.count > 1 else { return }
        let reading = app.staticTexts[onScreen[1].label]
        let before = reading.frame.minY

        app.buttons["fixture-arrive"].tap()
        // Give the reload time to land and lay out.
        let moved = NSPredicate(format: "frame.minY != %f", before)
        _ = XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: moved, object: reading)], timeout: 3)
        XCTAssertEqual(reading.frame.minY, before, accuracy: 2, "the card being read stayed put")

        // And the entry really did arrive, at the top.
        for _ in 0..<10 where !app.staticTexts["Fixture arrival"].exists { app.swipeDown() }
        XCTAssertTrue(app.staticTexts["Fixture arrival"].exists)
    }

    /// A commentary says which fic and chapter it is on, once per place: two of
    /// its refs are chapters this phone doesn't have, which both come out as
    /// the fic's title alone and must show once.
    func testACommentaryNamesItsFicAndChapterInTheFeed() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalFeedFixture")
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Journal"].tap()
        XCTAssertTrue(app.staticTexts["Fixture later"].waitForExistence(timeout: 10))
        let labels = app.staticTexts.matching(identifier: "journal-entry-fic")
        XCTAssertTrue(labels.firstMatch.waitForExistence(timeout: 5))
        XCTAssertEqual(labels.allElementsBoundByIndex.map(\.label), ["Fixture fic › Fixture chapter", "Fixture fic"])
    }

    /// An entry and its photos can leave the app: Copy and Share on a press of
    /// the card or a thumbnail, and in the photo viewer and the entry screen.
    func testJournalEntriesAndPhotosCanBeCopiedAndShared() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalFeedFixture")
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Journal"].tap()

        let walk = app.staticTexts["Fixture walk"]
        XCTAssertTrue(walk.waitForExistence(timeout: 10))
        XCTAssertTrue(pressForMenu(app, walk, offering: "Copy Text"), "a pressed card offers Copy")
        XCTAssertTrue(app.buttons["Share…"].exists)
        attach(app, "entry press menu")
        app.buttons["Share…"].tap()
        let sheet = app.otherElements["ActivityListView"]
        XCTAssertTrue(sheet.waitForExistence(timeout: 10), "Share opens the share sheet")
        attach(app, "entry share sheet")
        dismissShareSheet(app)

        let river = app.buttons.matching(identifier: "journal-photo")
            .matching(NSPredicate(format: "label == %@", "River")).firstMatch
        XCTAssertTrue(river.waitForExistence(timeout: 5))
        XCTAssertTrue(pressForMenu(app, river, offering: "Copy Photo"), "a pressed photo offers Copy")
        XCTAssertTrue(app.buttons["Share…"].exists)
        app.buttons["Copy Photo"].tap()

        river.tap()
        XCTAssertTrue(app.buttons["photo-copy"].waitForExistence(timeout: 5), "the viewer can copy")
        XCTAssertTrue(app.buttons["photo-share"].waitForExistence(timeout: 5), "and share")
        app.buttons["photo-share"].tap()
        XCTAssertTrue(sheet.waitForExistence(timeout: 10))
        dismissShareSheet(app)
        app.buttons["Done"].tap()

        let hittable = NSPredicate(format: "hittable == true")
        XCTAssertEqual(XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: hittable, object: walk)],
                                      timeout: 10), .completed, "the viewer closed")
        walk.tap()
        let menu = app.buttons["entry-share-menu"]
        XCTAssertTrue(menu.waitForExistence(timeout: 5), "the entry screen has a Share menu")
        menu.tap()
        XCTAssertTrue(app.buttons["Copy Text"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Share…"].exists)
    }

    /// Press and hold `element` until its context menu offers `button`. A
    /// loaded CI simulator can deliver the hold late enough that iOS reads it
    /// as a tap: the card opens its entry (or the photo its viewer) instead of
    /// the menu. That isn't what's under test, so back out and press again.
    private func pressForMenu(_ app: XCUIApplication, _ element: XCUIElement, offering button: String) -> Bool {
        let menu = NSPredicate { _, _ in
            app.buttons["Done"].exists || app.buttons["entry-share-menu"].exists
                || (app.buttons[button].exists && app.buttons["Share…"].exists)
        }
        for _ in 0..<3 {
            element.press(forDuration: 2.0)
            _ = XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: menu, object: nil)], timeout: 5)
            // The viewer has a "Copy Photo" of its own, so rule it out first.
            if app.buttons["Done"].exists {
                app.buttons["Done"].tap()  // the photo viewer opened
            } else if app.buttons["entry-share-menu"].exists {
                app.navigationBars.buttons.element(boundBy: 0).tap()  // the entry screen opened
            } else if app.buttons[button].exists && app.buttons["Share…"].exists {
                return true
            }
            _ = element.waitForExistence(timeout: 5)
        }
        return false
    }

    /// The share sheet is iOS's, and on CI's slow simulator it is often still
    /// sliding up (or still filling in its rows) when the test asks it to go:
    /// its Close button isn't in the tree yet, and a tap outside it lands
    /// mid-animation and is dropped, which failed the copy-and-share test on
    /// its first attempt in most CI runs. So wait for Close, and if a dismissal
    /// doesn't take, try again, then fall back to the gestures iOS also honours.
    private func dismissShareSheet(_ app: XCUIApplication, file: StaticString = #filePath, line: UInt = #line) {
        let sheet = app.otherElements["ActivityListView"]
        let close = sheet.buttons["Close"]
        let gone = NSPredicate(format: "exists == false")
        for attempt in 0..<3 {
            if close.waitForExistence(timeout: attempt == 0 ? 5 : 2), close.isHittable {
                close.tap()
            } else if attempt < 2 {
                sheet.swipeDown(velocity: .fast)
            } else {
                // The sheet sits at the top of the screen; a tap below it closes it.
                app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.85)).tap()
            }
            if XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: gone, object: sheet)], timeout: 5) == .completed {
                return
            }
        }
        XCTFail("the share sheet closed", file: file, line: line)
    }

    /// An event made from an entry's photos opens that entry, with its photos,
    /// and a trail-made one offers its day's map, all from the replica.
    func testCalendarEventOpensWhatItWasMadeFrom() throws {
        // The fixture's event starts two hours ago. Before 6am that is before
        // 4am, which is yesterday's page of the 4am-day timeline.
        let hour = Calendar.current.component(.hour, from: Date())
        if (4..<6).contains(hour) { throw XCTSkip("the fixture event is on yesterday's page until 6am") }
        let app = XCUIApplication()
        app.launchArguments.append("-journalFeedFixture")
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Calendar"].tap()

        let walk = calendarEvent(app, "Walk by the river")
        XCTAssertTrue(walk.waitForExistence(timeout: 10))
        for _ in 0..<4 where !walk.isHittable { app.swipeDown() }
        eventLine(walk).tap()
        XCTAssertTrue(app.navigationBars["Walk by the river"].waitForExistence(timeout: settle))

        let source = app.buttons["calendar-event-source"]
        XCTAssertTrue(source.waitForExistence(timeout: 5), "the entry it was made from")
        XCTAssertTrue(source.label.contains("Fixture walk"), source.label)
        XCTAssertTrue(app.buttons.matching(identifier: "journal-photo")
            .matching(NSPredicate(format: "label == %@", "River")).firstMatch.exists, "with its photos")
        let map = app.buttons["Show that day's map"]
        for _ in 0..<4 where !map.isHittable { app.swipeUp() }
        XCTAssertTrue(map.exists, "a trail-made event offers its day's map")

        for _ in 0..<4 where !source.isHittable { app.swipeDown() }
        source.tap()
        XCTAssertTrue(app.navigationBars["Fixture walk"].waitForExistence(timeout: 5), "and opens the entry")
    }

    /// The feed reads like the desktop's: the event's border around what was
    /// written during it, and the entry's photo, clip and video on its card.
    /// A photo the server turned upright by itself offers Undo in the viewer;
    /// one it left alone does not. Its rotated copy is the one that shows, and
    /// with no server the Undo leaves the viewer open rather than pretending.
    func testAnAutoRotatedPhotoOffersUndoInTheViewer() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalFeedFixture")
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Journal"].tap()

        let photos = app.buttons.matching(identifier: "journal-photo")
        let meal = photos.matching(NSPredicate(format: "label == %@", "Photo")).firstMatch
        XCTAssertTrue(meal.waitForExistence(timeout: 10))
        meal.tap()
        let undo = app.buttons["photo-undo-rotation"]
        XCTAssertTrue(undo.waitForExistence(timeout: 5), "the rotated meal photo offers Undo")
        let copy = app.buttons["photo-copy"]
        let loaded = NSPredicate(format: "enabled == true")
        XCTAssertEqual(XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: loaded, object: copy)],
                                      timeout: 10), .completed, "the rotated version's cached copy shows")
        attach(app, "auto-rotated photo viewer")
        undo.tap()
        let alert = app.alerts["Lunaschal"]
        XCTAssertTrue(alert.waitForExistence(timeout: 5), "offline, Undo says it needs the server")
        XCTAssertTrue(alert.staticTexts["Sign in to your server to undo."].exists)
        attach(app, "undo needs the server")
        alert.buttons["OK"].tap()
        XCTAssertTrue(app.buttons["Done"].waitForExistence(timeout: 5), "and the viewer stays open")
        XCTAssertTrue(undo.exists, "with Undo still offered")
        app.buttons["Done"].tap()

        let river = photos.matching(NSPredicate(format: "label == %@", "River")).firstMatch
        XCTAssertTrue(river.waitForExistence(timeout: 5))
        river.tap()
        XCTAssertTrue(app.buttons["photo-copy"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["photo-undo-rotation"].exists, "a photo the server left alone has no Undo")
        app.buttons["Done"].tap()
    }

    func testJournalFeedShowsMediaInsideTheCalendarBorder() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalFeedFixture")
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Journal"].tap()

        let group = app.descendants(matching: .any).matching(identifier: "journal-event-group")
            .matching(NSPredicate(format: "label BEGINSWITH %@", "Walk by the river")).firstMatch
        XCTAssertTrue(group.waitForExistence(timeout: 10), "the categorised event borders the entry")
        let walk = app.staticTexts["Fixture walk"]
        let later = app.staticTexts["Fixture later"]
        XCTAssertTrue(walk.exists)
        XCTAssertTrue(later.exists)
        XCTAssertLessThan(group.frame.minY, walk.frame.minY, "the event's heading opens its border")
        XCTAssertLessThan(later.frame.maxY, group.frame.minY, "newest first, and outside the border")

        let photo = app.buttons["journal-photo"].firstMatch
        XCTAssertTrue(photo.waitForExistence(timeout: 5))
        photo.tap()
        let done = app.buttons["Done"]
        XCTAssertTrue(done.waitForExistence(timeout: 5), "a photo opens full screen")
        done.tap()

        // The entry's own photo is a Live Photo taken long before it was attached.
        let river = app.buttons.matching(identifier: "journal-photo")
            .matching(NSPredicate(format: "label == %@", "River")).firstMatch
        XCTAssertTrue(river.waitForExistence(timeout: 5))
        XCTAssertEqual(river.value as? String, "Live Photo", "a Live Photo is marked as one")
        river.tap()
        XCTAssertTrue(done.waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH %@", "Taken ")).firstMatch
            .waitForExistence(timeout: 5), "a photo taken on another day says when")
        done.tap()

        // Short drags: a full swipe flings a lazily drawn row off the far edge.
        func nudge(until element: XCUIElement) {
            for _ in 0..<8 where !element.isHittable {
                let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.6))
                start.press(forDuration: 0.05, thenDragTo: start.withOffset(CGVector(dx: 0, dy: -200)))
            }
        }
        let play = app.buttons["journal-audio-play"].firstMatch
        nudge(until: play)
        XCTAssertTrue(play.waitForExistence(timeout: 5))
        XCTAssertEqual(play.label, "Play")
        play.tap()
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label ENDSWITH %@", "/ 0:02")).firstMatch
            .waitForExistence(timeout: 5), "the clip plays in place")
        XCTAssertTrue(app.buttons["Transcript"].exists || app.staticTexts["Transcript"].exists)

        let video = app.buttons["journal-video"].firstMatch
        XCTAssertTrue(video.exists)
        XCTAssertTrue(app.links["Open on YouTube"].exists || app.buttons["Open on YouTube"].exists)
        XCTAssertTrue(app.staticTexts["A film about rivers."].exists, "the video's summary shows open")

        // A video filmed on the phone: its poster, its length, and when it was filmed.
        let filmed = app.buttons.matching(NSPredicate(format: "label == %@", "Play Ducks")).firstMatch
        nudge(until: filmed)
        XCTAssertTrue(filmed.waitForExistence(timeout: 5))
        XCTAssertEqual(filmed.value as? String, "0:14", "an uploaded video shows its length")
        XCTAssertTrue(app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH %@", "taken ")).firstMatch.exists,
                      "and the day it was filmed")

        // Further than the clip: the filmed video sits below it. A row behind
        // the translucent navigation bar still reports hittable, and a tap there
        // lands on the bar, so scroll until it's clear.
        let bar = app.navigationBars["Journal"]
        for _ in 0..<16 where !later.isHittable || later.frame.minY < bar.frame.maxY {
            let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.4))
            start.press(forDuration: 0.05, thenDragTo: start.withOffset(CGVector(dx: 0, dy: 200)))
        }
        later.tap()
        XCTAssertTrue(app.navigationBars["Fixture later"].waitForExistence(timeout: 5), "an entry still opens")
    }

    /// Editing a server entry offers the Capture tab's buttons, and what they
    /// make is saved with the edit, queued under that entry, never into the
    /// composer's draft. A meal's editor offers them too, without YouTube.
    func testEditingAnEntryOrMealOffersTheCaptureButtons() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalFeedFixture")
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Journal"].tap()

        let later = app.staticTexts["Fixture later"]
        XCTAssertTrue(later.waitForExistence(timeout: 10))
        later.tap()
        XCTAssertTrue(app.navigationBars["Fixture later"].waitForExistence(timeout: 5))
        // Top right, as everywhere else.
        app.navigationBars["Fixture later"].buttons["Edit"].tap()
        let names = ["Attach file", "Choose photo", "Take photo", "Record", "Transcribe"]
        let first = app.buttons[names[0]]
        XCTAssertTrue(first.waitForExistence(timeout: 5))
        for name in names {
            XCTAssertTrue(app.buttons[name].exists, name)
            XCTAssertEqual(app.buttons[name].frame.midY, first.frame.midY, accuracy: 4, "\(name) sits in the same line")
        }
        for (left, right) in zip(names, names.dropFirst()) {
            XCTAssertLessThan(app.buttons[left].frame.midX, app.buttons[right].frame.midX, "\(left) sits left of \(right)")
        }
        XCTAssertTrue(app.textFields["Web or YouTube link"].exists)
        let save = app.buttons["Save edit on this device"]
        XCTAssertFalse(save.isEnabled, "nothing changed yet")

        app.buttons["Choose photo"].tap()
        let photo = app.images.matching(identifier: "PXGGridLayout-Info").firstMatch
        guard photo.waitForExistence(timeout: 30) else { return XCTFail("Photo picker did not open") }
        photo.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        let done = app.buttons["Done"]
        XCTAssertTrue(XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: NSPredicate(format: "isEnabled == true"),
                                                                      object: done)], timeout: 5) == .completed)
        done.tap()
        XCTAssertTrue(app.staticTexts["Adding"].waitForExistence(timeout: 60), "the photo waits in this edit")
        XCTAssertTrue(save.isEnabled)
        save.tap()
        XCTAssertTrue(app.navigationBars["Journal"].waitForExistence(timeout: 5) || pages.waitForExistence(timeout: 5))
        let waiting = app.descendants(matching: .any).matching(identifier: "pending-additions").firstMatch
        XCTAssertTrue(waiting.waitForExistence(timeout: 10), "the feed says the photo is on its way")
        XCTAssertTrue(waiting.label.hasSuffix("waiting to upload"), waiting.label)

        let meal = app.staticTexts["Fixture ramen"]
        for _ in 0..<6 where !meal.isHittable {
            let start = app.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.6))
            start.press(forDuration: 0.05, thenDragTo: start.withOffset(CGVector(dx: 0, dy: -150)))
        }
        XCTAssertTrue(meal.waitForExistence(timeout: 5))
        meal.tap()
        XCTAssertTrue(app.navigationBars["Fixture ramen"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts["Rich broth."].exists)
        app.navigationBars["Fixture ramen"].buttons["Edit"].tap()
        XCTAssertTrue(app.textFields["Dish"].waitForExistence(timeout: 5))
        for name in names { XCTAssertTrue(app.buttons[name].exists, "meal: \(name)") }
        XCTAssertFalse(app.textFields["Web or YouTube link"].exists, "a meal takes no links")
        app.buttons["Cancel"].tap()
        XCTAssertTrue(app.navigationBars["Fixture ramen"].buttons["Edit"].waitForExistence(timeout: 5))

        // The composer's own draft was never touched.
        selectTab(app, "Capture")
        XCTAssertTrue(app.buttons["Transcribe"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["Attachments"].exists)
    }

    /// Delete is part of editing, not reading, and asks before it does anything.
    func testDeletingAnEntryIsInEditAndAsksFirst() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalFeedFixture")
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Journal"].tap()
        let later = app.staticTexts["Fixture later"]
        XCTAssertTrue(later.waitForExistence(timeout: 10))
        later.tap()
        let bar = app.navigationBars["Fixture later"]
        XCTAssertTrue(bar.waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Delete entry"].exists, "not while reading")

        bar.buttons["Edit"].tap()
        let delete = app.buttons["Delete entry"]
        for _ in 0..<4 where !delete.isHittable { app.swipeUp() }
        XCTAssertTrue(delete.isHittable)
        delete.tap()
        let alert = app.alerts["Delete this entry?"]
        XCTAssertTrue(alert.waitForExistence(timeout: 5))
        XCTAssertTrue(alert.buttons["Delete"].exists)
        // Not confirmed: a queued delete would outlive this test and list the
        // fixture entry twice (as a pending edit) for the tests after it.
        alert.buttons["Cancel"].tap()
        XCTAssertFalse(alert.exists)
        XCTAssertTrue(bar.exists, "Cancel keeps the entry open")
    }

    /// An entry still waiting to sync opens with Edit at the top right, and
    /// the new words are what it will be sent with. UI tests have no server,
    /// so nothing has been sent and it stays editable.
    func testAWaitingEntryCanBeEdited() {
        let app = XCUIApplication()
        app.launch()
        let first = "Waiting \(UUID().uuidString.prefix(8))"
        let editor = app.textViews["Journal text"]
        XCTAssertTrue(editor.waitForExistence(timeout: 10))
        editor.tap()
        editor.typeText(first)
        app.buttons["Save"].tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: 5))

        selectTab(app, "Journal")
        let card = app.staticTexts[first]
        XCTAssertTrue(card.waitForExistence(timeout: 10))
        card.tap()
        let bar = app.navigationBars["Capture"]
        XCTAssertTrue(bar.waitForExistence(timeout: 5))
        bar.buttons["Edit"].tap()

        let text = app.textViews["Entry text"]
        XCTAssertTrue(text.waitForExistence(timeout: 5))
        let save = app.buttons["Save edit on this device"]
        XCTAssertFalse(save.isEnabled, "nothing changed yet")
        text.tap()
        text.typeText(" and then some")
        save.tap()

        let edited = first + " and then some"
        XCTAssertTrue(app.staticTexts[edited].waitForExistence(timeout: 5))
        XCTAssertFalse(app.textViews["Entry text"].exists, "back to reading")
        XCTAssertTrue(bar.buttons["Edit"].exists, "still waiting, so still editable")
        bar.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(app.staticTexts[edited].waitForExistence(timeout: 5), "the feed shows the new words")
        XCTAssertFalse(app.staticTexts[first].exists)
    }

    func testYouTubeLinksAttachToTheEntryAndSaveStaysPinned() {
        let app = XCUIApplication()
        app.launch()
        discardLeftoverDraft(app)
        let save = app.buttons["Save"]
        XCTAssertTrue(save.waitForExistence(timeout: 10))
        let window = app.windows.firstMatch.frame
        XCTAssertGreaterThan(save.frame.midX, window.midX, "Save sits on the right")
        XCTAssertGreaterThan(save.frame.midY, window.midY, "Save sits at the bottom")
        XCTAssertFalse(save.isEnabled)

        let text = "Watched \(UUID().uuidString.prefix(8))"
        let editor = app.textViews["Journal text"]
        editor.tap()
        editor.typeText(text)
        let field = app.textFields["Web or YouTube link"]
        field.tap()
        field.typeText("https://youtu.be/aircAruvnKk")
        app.buttons["Add link"].tap()
        XCTAssertTrue(app.staticTexts["https://www.youtube.com/watch?v=aircAruvnKk"].waitForExistence(timeout: 5))
        // A second URL left typed but not added is attached on save too.
        field.tap()
        field.typeText("https://youtube.com/shorts/dQw4w9WgXcQ")
        save.tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["https://www.youtube.com/watch?v=aircAruvnKk"].exists)

        tab(app, "Journal").tap()
        XCTAssertTrue(app.staticTexts[text].waitForExistence(timeout: 10))
        app.staticTexts[text].tap()
        XCTAssertTrue(app.staticTexts["Saved links"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.links["https://www.youtube.com/watch?v=aircAruvnKk"].exists
                      || app.buttons["https://www.youtube.com/watch?v=aircAruvnKk"].exists)
        XCTAssertTrue(app.links["https://www.youtube.com/watch?v=dQw4w9WgXcQ"].exists
                      || app.buttons["https://www.youtube.com/watch?v=dQw4w9WgXcQ"].exists)
    }

    func testEntryBoxPastesImagesIntoThePersistentDraft() {
        let app = XCUIApplication()
        app.launch()
        discardLeftoverDraft(app)
        let discard = app.buttons["Discard draft"]
        let editor = app.textViews["Journal text"]
        XCTAssertTrue(editor.waitForExistence(timeout: 10))
        editor.tap()
        editor.typeText("Pasted lunch photo")
        UIPasteboard.general.image = UIGraphicsImageRenderer(size: CGSize(width: 20, height: 20)).image { context in
            UIColor.red.setFill()
            context.fill(CGRect(x: 0, y: 0, width: 20, height: 20))
        }
        editor.press(forDuration: 1.2)
        let menuPaste = app.menuItems["Paste"]
        let paste = menuPaste.exists ? menuPaste : app.buttons["Paste"].firstMatch
        XCTAssertTrue(paste.waitForExistence(timeout: 5))
        paste.tap()
        let allow = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'Allow Paste'")).firstMatch
        if allow.waitForExistence(timeout: 2) { allow.tap() }
        let attachment = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH 'Pasted image '")).firstMatch
        XCTAssertTrue(attachment.waitForExistence(timeout: 5))
        XCTAssertEqual(editor.value as? String, "Pasted lunch photo")
        app.terminate()
        app.launch()
        XCTAssertTrue(attachment.waitForExistence(timeout: 10), "the pasted image survives relaunch")
        XCTAssertTrue(app.buttons["Save"].isEnabled)
        XCTAssertTrue(app.buttons["Food"].isEnabled)
        app.buttons["Save"].tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: 5))
    }

    func testPasteYouTubeLinkAddsItWithoutAnotherTap() {
        let app = XCUIApplication()
        app.launch()
        discardLeftoverDraft(app)
        let paste = app.buttons["youtube-paste"]
        XCTAssertTrue(paste.waitForExistence(timeout: 10))
        UIPasteboard.general.string = "https://youtu.be/aircAruvnKk"
        paste.tap()
        let allow = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] 'Allow Paste'")).firstMatch
        if allow.waitForExistence(timeout: 2) { allow.tap() }
        XCTAssertTrue(app.staticTexts["https://www.youtube.com/watch?v=aircAruvnKk"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.textFields["Web or YouTube link"].value as? String, "Web or YouTube link")
        XCTAssertTrue(app.buttons["Save"].isEnabled)
    }

    /// Any web page goes onto an entry the way a video does; the server and
    /// the archiving browser decide what becomes of it.
    func testAWebPageLinkIsAddedLikeAVideo() {
        let app = XCUIApplication()
        app.launch()
        discardLeftoverDraft(app)
        let field = app.textFields["Web or YouTube link"]
        XCTAssertTrue(field.waitForExistence(timeout: settle))
        field.tap()
        field.typeText("https://example.com/articles/bridges")
        app.buttons["Add link"].tap()
        XCTAssertTrue(app.staticTexts["https://example.com/articles/bridges"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.buttons["Save"].isEnabled)
    }

    /// A printed page is a poster that opens the PDF; a login-walled one
    /// keeps its link and offers Retry.
    func testJournalFeedShowsSharedPages() {
        let app = XCUIApplication()
        app.launchArguments.append("-journalFeedFixture")
        app.launch()
        selectTab(app, "Journal")
        let pages = app.segmentedControls["journal-page"]
        XCTAssertTrue(pages.waitForExistence(timeout: 5))
        pages.buttons["Journal"].tap()

        XCTAssertTrue(app.buttons["journal-webpage"].firstMatch.waitForExistence(timeout: 10))
        XCTAssertTrue(app.staticTexts["How bridges stand"].exists)
        XCTAssertTrue(app.staticTexts["Needs login — not archived"].exists)
        XCTAssertTrue(app.buttons["journal-webpage-retry"].exists)
        XCTAssertTrue(app.links["example.com"].firstMatch.exists || app.buttons["example.com"].firstMatch.exists)
    }

    func testYouTubeOnlyEntryHasAttachmentsWithoutOriginalText() {
        let app = XCUIApplication()
        app.launch()
        discardLeftoverDraft(app)
        let save = app.buttons["Save"]
        XCTAssertTrue(save.waitForExistence(timeout: settle))
        let field = app.textFields["Web or YouTube link"]
        field.tap()
        field.typeText("https://youtu.be/aircAruvnKk")
        // Saving also attaches a URL still in its field, without commentary.
        save.tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: settle))

        selectTab(app, "Journal")
        let video = app.staticTexts["1 link"].firstMatch
        XCTAssertTrue(video.waitForExistence(timeout: settle))
        video.tap()
        XCTAssertTrue(app.staticTexts["Saved link"].waitForExistence(timeout: settle))
        XCTAssertFalse(app.staticTexts["Original text"].exists)
        app.buttons["Edit"].tap()
        let editor = app.textViews["Entry text"]
        XCTAssertTrue(editor.waitForExistence(timeout: settle))
        XCTAssertEqual(editor.value as? String, "")
    }

    /// The composer's draft outlives the app, and only Discard (after asking)
    /// throws it away: text, links and staged photos together.
    func testTheDraftIsKeptUntilDiscarded() {
        let app = XCUIApplication()
        app.launch()
        discardLeftoverDraft(app)
        let words = "Draft \(UUID().uuidString.prefix(8))"
        let editor = app.textViews["Journal text"]
        XCTAssertTrue(editor.waitForExistence(timeout: 10))
        editor.tap()
        editor.typeText(words)
        let field = app.textFields["Web or YouTube link"]
        field.tap()
        field.typeText("https://youtu.be/aircAruvnKk")
        app.buttons["Add link"].tap()
        let link = "https://www.youtube.com/watch?v=aircAruvnKk"
        XCTAssertTrue(app.staticTexts[link].waitForExistence(timeout: 5))

        app.terminate()
        app.launch()
        XCTAssertTrue(editor.waitForExistence(timeout: 10))
        XCTAssertEqual(editor.value as? String, words, "kept across a relaunch")
        XCTAssertTrue(app.staticTexts[link].exists)

        let discard = app.buttons["Discard draft"]
        XCTAssertTrue(discard.isEnabled)
        discard.tap()
        let alert = app.alerts["Discard this draft?"]
        XCTAssertTrue(alert.waitForExistence(timeout: 5))
        alert.buttons["Cancel"].tap()
        XCTAssertEqual(editor.value as? String, words, "Cancel keeps it")

        discard.tap()
        XCTAssertTrue(alert.waitForExistence(timeout: 5))
        alert.buttons["Discard"].tap()
        XCTAssertTrue(XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: NSPredicate(format: "exists == false"),
                                                                      object: app.staticTexts[link])], timeout: 5) == .completed)
        XCTAssertNotEqual(editor.value as? String, words)
        XCTAssertFalse(discard.isEnabled, "nothing left to discard")
    }

    func testSaveFoodEntrySitsLeftOfSaveEntryAndLeavesTheLinks() {
        let app = XCUIApplication()
        app.launch()
        discardLeftoverDraft(app)
        let food = app.buttons["Food"]
        let save = app.buttons["Save"]
        XCTAssertTrue(food.waitForExistence(timeout: 10))
        let window = app.windows.firstMatch.frame
        let discard = app.buttons["Discard draft"]
        XCTAssertTrue(discard.exists)
        // Discard · Food · Save, left to right.
        XCTAssertLessThan(discard.frame.maxX, food.frame.minX, "Discard sits left of Food")
        XCTAssertLessThan(food.frame.maxX, save.frame.minX, "Food sits left of Save")
        XCTAssertLessThan(discard.frame.midX, window.midX, "Discard sits on the left")
        XCTAssertGreaterThan(save.frame.midX, window.midX, "Save sits on the right")
        XCTAssertEqual(food.frame.midY, save.frame.midY, accuracy: 4)
        XCTAssertEqual(discard.frame.midY, save.frame.midY, accuracy: 4)
        XCTAssertGreaterThan(food.frame.midY, window.midY, "Both sit at the bottom")
        XCTAssertFalse(food.isEnabled)

        let link = "https://www.youtube.com/watch?v=aircAruvnKk"
        let field = app.textFields["Web or YouTube link"]
        field.tap()
        field.typeText("https://youtu.be/aircAruvnKk")
        app.buttons["Add link"].tap()
        XCTAssertTrue(app.staticTexts[link].waitForExistence(timeout: 5))
        XCTAssertFalse(food.isEnabled, "A link alone is not a meal")

        let meal = "Ramen \(UUID().uuidString.prefix(8))"
        // Typing the link scrolled the form; bring the editor back into view.
        app.swipeDown()
        let editor = app.textViews["Journal text"]
        XCTAssertTrue(editor.waitForExistence(timeout: 5))
        editor.tap()
        editor.typeText(meal)
        food.tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: 5))
        XCTAssertTrue(app.staticTexts[link].exists, "The link waits for the next journal entry")

        selectTab(app, "Journal")
        XCTAssertTrue(app.staticTexts[meal].waitForExistence(timeout: 10))
        app.staticTexts[meal].tap()
        XCTAssertTrue(app.staticTexts["Food log entry"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["Saved link"].exists)

        // Leave the draft empty for the next test: the link goes in a journal entry.
        selectTab(app, "Capture")
        app.buttons["Save"].tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts[link].exists)
    }

    func testSaveSpendingSitsBetweenFoodAndSaveAndFilesAPurchase() {
        let app = XCUIApplication()
        app.launch()
        discardLeftoverDraft(app)
        let food = app.buttons["Food"]
        let spending = app.buttons["Save spending"]
        let save = app.buttons["Save"]
        XCTAssertTrue(spending.waitForExistence(timeout: 10))
        // Discard · Food · Spent · Save, on one line.
        XCTAssertLessThan(food.frame.maxX, spending.frame.minX, "Food sits left of Spent")
        XCTAssertLessThan(spending.frame.maxX, save.frame.minX, "Spent sits left of Save")
        XCTAssertEqual(spending.frame.midY, save.frame.midY, accuracy: 4)
        XCTAssertLessThanOrEqual(save.frame.maxX, app.windows.firstMatch.frame.maxX, "All four fit on the phone")
        XCTAssertFalse(spending.isEnabled, "Nothing to file yet")

        let purchase = "Coffee with Sam 4.50 \(UUID().uuidString.prefix(8))"
        let editor = app.textViews["Journal text"]
        XCTAssertTrue(editor.waitForExistence(timeout: 5))
        editor.tap()
        editor.typeText(purchase)
        XCTAssertTrue(spending.isEnabled)
        spending.tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: 5))

        selectTab(app, "Journal")
        XCTAssertTrue(app.staticTexts[purchase].waitForExistence(timeout: 10))
        app.staticTexts[purchase].tap()
        XCTAssertTrue(app.staticTexts["Spending entry"].waitForExistence(timeout: 5))
    }

    func testCaptureActionsShareOneLineAndAPhotoAttachesToTheEntry() {
        let app = XCUIApplication()
        app.launch()
        discardLeftoverDraft(app)
        let names = ["Attach file", "Choose photo", "Take photo", "Record", "Transcribe"]
        let first = app.buttons[names[0]]
        XCTAssertTrue(first.waitForExistence(timeout: 10))
        for name in names {
            let button = app.buttons[name]
            XCTAssertTrue(button.exists, name)
            XCTAssertEqual(button.frame.midY, first.frame.midY, accuracy: 4, "\(name) sits in the same line")
        }
        // Most-used rightmost, under the thumb.
        for (left, right) in zip(names, names.dropFirst()) {
            XCTAssertLessThan(app.buttons[left].frame.midX, app.buttons[right].frame.midX, "\(left) sits left of \(right)")
        }
        XCTAssertFalse(app.staticTexts["Speak"].exists)
        XCTAssertFalse(app.staticTexts["Capture works offline. Sign in under Settings to sync."].exists)

        app.buttons["Choose photo"].tap()
        // The system picker runs out of process; its grid cells carry this id.
        let photo = app.images.matching(identifier: "PXGGridLayout-Info").firstMatch
        // On a freshly booted CI simulator the Photos service can take well over 10 s to start.
        guard photo.waitForExistence(timeout: 30) else { return XCTFail("Photo picker did not open") }
        // Out-of-process cells report themselves unhittable; tap where one is drawn.
        photo.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5)).tap()
        let done = app.buttons["Done"]
        XCTAssertTrue(XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: NSPredicate(format: "isEnabled == true"),
                                                                      object: done)], timeout: 5) == .completed)
        done.tap()
        // ...and to hand the picked photo over (CI has stalled ~40 s on Add).
        XCTAssertTrue(app.staticTexts["Attachments"].waitForExistence(timeout: 60))
        // Words, so the entry keeps the time it was written: a pictures-only
        // entry is dated by when its picture was taken, and the simulator's
        // sample photos are years old — far down a newest-first feed.
        let words = "With a photo \(UUID().uuidString.prefix(8))"
        let editor = app.textViews["Journal text"]
        focus(editor)
        XCTAssertEqual(editor.value as? String, "")
        editor.typeText(words)
        // Wait for the full text before Save: CI saved only "W" on one
        // attempt and left the remaining words in the draft for its retry.
        guard XCTWaiter.wait(for: [XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "value == %@", words), object: editor)],
            timeout: settle) == .completed else {
            return XCTFail("The complete entry text did not reach the editor before Save")
        }
        app.buttons["Save"].tap()
        guard app.staticTexts["Saved on this device"].waitForExistence(timeout: settle) else {
            return XCTFail("The photo entry was not saved")
        }
        XCTAssertFalse(app.staticTexts["Attachments"].exists)
        selectTab(app, "Journal")
        let entry = app.staticTexts[words]
        guard entry.waitForExistence(timeout: settle) else {
            return XCTFail("The saved photo entry did not appear in Journal")
        }
        entry.tap()
        XCTAssertTrue(app.staticTexts["Attachments"].waitForExistence(timeout: 5))
    }

    func testStoppedRecordingStaysInTheDraftUntilSaveEntry() {
        let app = XCUIApplication()
        // The microphone prompt is a system alert, outside the app.
        addUIInterruptionMonitor(withDescription: "Microphone") { alert in
            let allow = alert.buttons["Allow"]
            guard allow.exists else { return false }
            allow.tap()
            return true
        }
        app.launch()
        discardLeftoverDraft(app)
        let transcribe = app.buttons["Transcribe"]
        XCTAssertTrue(transcribe.waitForExistence(timeout: 10))
        transcribe.tap()
        let stop = app.buttons["Stop recording"]
        XCTAssertTrue(waitForRecording(app) { stop.exists }, "the clip started recording")
        Thread.sleep(forTimeInterval: 1.5)
        stop.tap()

        // Stopping keeps the clip here instead of saving an entry.
        let clip = app.staticTexts["Transcription"]
        XCTAssertTrue(clip.waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["Saved on this device"].exists)
        XCTAssertTrue(app.buttons["Save"].isEnabled)

        app.terminate()
        app.launch()
        XCTAssertTrue(app.staticTexts["Transcription"].waitForExistence(timeout: 10), "The draft survives a relaunch")

        app.buttons["Save"].tap()
        XCTAssertTrue(app.staticTexts["Saved on this device"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.staticTexts["Transcription"].exists)
    }

    func testTodoWorksWithoutAServer() {
        let app = XCUIApplication()
        app.launch()
        selectTab(app, "Todo")
        // No server, said beside the title rather than above the lists.
        let status = app.buttons["todo-status"]
        XCTAssertTrue(status.waitForExistence(timeout: 10))
        XCTAssertTrue(status.label.contains("No server"), status.label)
        XCTAssertTrue(app.navigationBars["Todo"].buttons["todo-status"].exists, "On the title's line")
        // The badge's number is covered by Core's TodoTests: XCUITest reads a
        // tab's badge as its value on some simulators and not on others.
        // Earlier runs on this simulator may have left changes waiting.
        func waiting() -> Int {
            Int(status.label.components(separatedBy: " · ").last?.components(separatedBy: " ").first ?? "") ?? 0
        }
        let dailyRows = app.buttons.matching(identifier: "todo-daily-row")
        func deleteADailyTask() {
            let before = dailyRows.count
            dailyRows.firstMatch.swipeLeft()
            app.buttons["Delete"].tap()
            XCTAssertEqual(dailyRows.count, before - 1)
        }
        if !app.textFields["todo-daily-input"].exists { deleteADailyTask() }
        let queued = waiting()

        // A daily task goes on the list at once and waits for the server.
        let daily = app.textFields["todo-daily-input"]
        let task = "Stretch \(Int.random(in: 1000...9999))"
        focus(daily)
        daily.typeText(task)
        app.buttons["todo-daily-add"].tap()
        XCTAssertTrue(app.buttons[task].waitForExistence(timeout: 5))
        XCTAssertEqual(daily.value as? String ?? "", "Add a habit", "The field clears")

        // So does a to-do due today.
        let name = "Call the dentist \(Int.random(in: 1000...9999))"
        app.buttons["todo-add"].tap()
        let title = app.textFields["todo-editor-title"]
        XCTAssertTrue(title.waitForExistence(timeout: 5))
        focus(title)
        title.typeText(name)
        // SwiftUI exposes both a labelled row and the actual nested switch.
        let due = app.switches["Due date"]
        due.switches.firstMatch.exists ? due.switches.firstMatch.tap() : due.tap()
        XCTAssertTrue(app.descendants(matching: .any)["todo-due-date"].waitForExistence(timeout: settle), "Due today")
        app.buttons["todo-editor-save"].tap()
        let row = app.buttons.matching(NSPredicate(format: "identifier == 'todo-row' AND label BEGINSWITH %@", name)).firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 5))
        XCTAssertEqual(waiting(), queued + 2, status.label)

        // Both survive a relaunch, still waiting.
        app.terminate()
        app.launch()
        selectTab(app, "Todo")
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        XCTAssertTrue(app.buttons[task].exists)
        XCTAssertEqual(waiting(), queued + 2, status.label)

        // Ticking it off takes it off the list: its checkbox is the one beside it.
        let check = app.buttons.matching(identifier: "todo-check").allElementsBoundByIndex
            .min { abs($0.frame.midY - row.frame.minY) < abs($1.frame.midY - row.frame.minY) }
        check?.tap()
        XCTAssertTrue(row.waitForNonExistence(timeout: 5))

        // Ticking the habit starts its streak at once, with no server to count it.
        let habit = app.buttons.matching(NSPredicate(format: "identifier == 'todo-daily-row' AND label CONTAINS %@", task)).firstMatch
        XCTAssertEqual(habit.value as? String ?? "", "", "No streak before the first tick")
        habit.coordinate(withNormalizedOffset: CGVector(dx: 0.03, dy: 0.5)).tap()
        let streak = NSPredicate(format: "value BEGINSWITH '1 day streak'")
        XCTAssertEqual(XCTWaiter().wait(for: [expectation(for: streak, evaluatedWith: habit)], timeout: 5), .completed,
                       habit.value as? String ?? "")

        // Deleting leaves room for the next run under the cap.
        habit.swipeLeft()
        app.buttons["Delete"].tap()
        XCTAssertTrue(habit.waitForNonExistence(timeout: 5))
    }

    func testChatKeepsAVoiceMessageForTheServerWithoutOne() {
        let app = XCUIApplication()
        addUIInterruptionMonitor(withDescription: "Microphone") { alert in
            let allow = alert.buttons["Allow"]
            guard allow.exists else { return false }
            allow.tap()
            return true
        }
        app.launch()
        selectTab(app, "Chat")
        // No server: it says so, and a typed message has nowhere to go yet.
        XCTAssertTrue(app.staticTexts["chat-problem"].waitForExistence(timeout: 10))
        let input = app.textFields["chat-input"]
        input.tap()
        input.typeText("what did I eat")
        app.buttons["chat-send"].tap()
        XCTAssertTrue(app.staticTexts["Connect to your server to send a typed message."].waitForExistence(timeout: 5))
        XCTAssertEqual(input.value as? String, "what did I eat", "The words stay in the box")

        // A voice message records anyway and waits on the phone.
        let record = app.buttons["chat-record"]
        record.tap()
        let stop = app.buttons["Stop and send"]
        XCTAssertTrue(waitForRecording(app) { stop.exists }, "the clip started recording")
        Thread.sleep(forTimeInterval: 1.5)
        stop.tap()
        let pending = app.staticTexts["chat-recording-pending"]
        XCTAssertTrue(pending.waitForExistence(timeout: 5))
        // The typed words went with the clip.
        XCTAssertNotEqual(input.value as? String, "what did I eat")

        app.terminate()
        app.launch()
        selectTab(app, "Chat")
        XCTAssertTrue(app.staticTexts["chat-recording-pending"].waitForExistence(timeout: 10), "The clip survives a relaunch")
    }

    /// The newspaper is one continuous scroll: no page turning, the page
    /// counter follows the scroll, and the issue's own pages can't be deleted.
    func testNewspaperScrollsAsOneColumn() {
        guard UIDevice.current.userInterfaceIdiom == .pad else { return }
        let app = XCUIApplication()
        app.launchArguments.append("-newspaperFixture")
        app.launch()
        tab(app, "Draw").tap()
        let row = app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH 'Toronto Star'")).firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        row.tap()
        let counter = app.buttons["notebook-page"]
        XCTAssertTrue(counter.waitForExistence(timeout: 10))
        XCTAssertEqual(counter.label, "p. 1 / 4")
        attach(app, "newspaper page 1")
        let shown = app.otherElements["notebook-visible-frame"]
        XCTAssertTrue(shown.waitForExistence(timeout: 5))
        // Fitted to the width from the top of page 1: nothing off to either
        // side, nothing hidden under the bar, the rest of the paper below.
        XCTAssertTrue(waitForValue(shown) { frame in
            abs(frame[0]) <= 1 && abs(frame[2] - 1240) <= 1 && abs(frame[1]) <= 1
        }, "the top of page 1, at full width: \(shown.value ?? "nil")")

        // Next scrolls the column down to the top of page 2 rather than
        // swapping the page. The fixture's page 1 is 1.8 times as tall as wide.
        app.buttons["Next page"].tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "p. 2 / 4"))
        XCTAssertTrue(waitForValue(shown) { frame in
            abs(frame[1] - 2232) <= 2 && abs(frame[0]) <= 1 && abs(frame[2] - 1240) <= 1
        }, "the top of page 2, at full width: \(shown.value ?? "nil")")
        attach(app, "newspaper page 2")

        // Turned sideways it still fills the width, so still nothing scrolls
        // sideways; less of the page fits, and the rest is below.
        XCUIDevice.shared.orientation = .landscapeLeft
        addTeardownBlock { XCUIDevice.shared.orientation = .portrait }
        XCTAssertTrue(waitForValue(shown) { frame in
            abs(frame[0]) <= 1 && abs(frame[2] - 1240) <= 1 && frame[3] < frame[2]
        }, "landscape fills the width: \(shown.value ?? "nil")")
        attach(app, "newspaper landscape")
        XCUIDevice.shared.orientation = .portrait
        XCTAssertTrue(waitForValue(shown) { frame in abs(frame[2] - 1240) <= 1 && frame[3] > frame[2] },
                      "upright again, full width: \(shown.value ?? "nil")")

        counter.tap()
        XCTAssertTrue(app.buttons["Page 4"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Delete this page"].exists, "an issue's pages share one canvas")
        app.buttons["Page 4"].tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "p. 4 / 4"))
    }

    /// A newspaper page takes half pages of notes under it from the menu. They
    /// don't count as issue pages, an empty one goes without asking, and one
    /// that was written on asks first. Ends with none, as it started.
    func testANewspaperPageTakesHalfPagesOfNotesBelowIt() {
        guard UIDevice.current.userInterfaceIdiom == .pad else { return }
        let app = XCUIApplication()
        app.launchArguments.append("-newspaperFixture")
        app.launch()
        tab(app, "Draw").tap()
        let row = app.staticTexts.containing(NSPredicate(format: "label BEGINSWITH 'Toronto Star'")).firstMatch
        XCTAssertTrue(row.waitForExistence(timeout: 10))
        row.tap()
        let counter = app.buttons["notebook-page"]
        XCTAssertTrue(counter.waitForExistence(timeout: 10))
        XCTAssertEqual(counter.label, "p. 1 / 4")
        let more = app.buttons["notebook-more"]
        let addSpace = app.buttons["notebook-add-space"]
        more.tap()
        XCTAssertTrue(addSpace.waitForExistence(timeout: 5))
        addSpace.tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "p. 1 notes / 4"), counter.label)
        attach(app, "newspaper half page")

        // Nothing on it: it goes at once, back to the page above.
        counter.tap()
        let delete = app.buttons["Delete this half page"]
        XCTAssertTrue(delete.waitForExistence(timeout: 5))
        delete.tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "p. 1 / 4"), counter.label)

        // Written on, it asks first.
        more.tap()
        XCTAssertTrue(addSpace.waitForExistence(timeout: 5))
        addSpace.tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "p. 1 notes / 4"), counter.label)
        app.buttons["drawing-all-tools"].tap()
        let list = app.descendants(matching: .any).matching(identifier: "drawing-tools-list").firstMatch
        XCTAssertTrue(list.waitForExistence(timeout: 5))
        let insert = app.buttons["Insert shape or text"]
        for _ in 0..<5 where !insert.isHittable { list.swipeUp() }
        XCTAssertTrue(insert.isHittable, app.debugDescription)
        insert.tap()
        // PaperKit's own insert menu: a text box is something on the half page.
        let text = app.staticTexts["Add Text"]
        XCTAssertTrue(text.waitForExistence(timeout: 5), app.debugDescription)
        attach(app, "insert menu")
        text.tap()
        sleep(1)
        attach(app, "half page written on")

        counter.tap()
        XCTAssertTrue(delete.waitForExistence(timeout: 5))
        delete.tap()
        let ask = app.staticTexts["Delete this half page and what's written on it?"]
        XCTAssertTrue(ask.waitForExistence(timeout: 5), "a written half page asks first: \(app.debugDescription)")
        XCTAssertEqual(counter.label, "p. 1 notes / 4", "nothing goes before the answer")
        attach(app, "delete written half page")
        app.buttons["Delete"].firstMatch.tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "p. 1 / 4"), counter.label)
        counter.tap()
        XCTAssertTrue(app.buttons["Page 2"].waitForExistence(timeout: 5))
        XCTAssertFalse(app.buttons["Page 1 notes"].exists, "the half page is gone")
        XCTAssertFalse(app.buttons["Delete this page"].exists, "an issue page stays")
        app.buttons["Page 2"].tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "p. 2 / 4"))
    }

    /// Nothing on a notes page moves sideways: a drag from either side, or
    /// anywhere else, neither turns nor adds a page. The toolbar does both.
    func testDrawingToolSizesApplyImmediatelyAndSurviveReopening() {
        guard UIDevice.current.userInterfaceIdiom == .pad else { return }
        let app = XCUIApplication()
        app.launch()
        let notes = app.buttons["capture-notes"]
        XCTAssertTrue(notes.waitForExistence(timeout: 10))
        notes.tap()
        let tools = app.buttons.matching(NSPredicate(format: "identifier BEGINSWITH 'drawing-favorite-' AND label == 'Pen'"))
        let pen = tools.firstMatch
        XCTAssertTrue(pen.waitForExistence(timeout: 10))
        if !pen.isSelected { pen.tap() }
        pen.tap()
        let small = app.buttons["drawing-size-0"]
        let large = app.buttons["drawing-size-4"]
        XCTAssertTrue(large.waitForExistence(timeout: 5))
        small.tap()
        let thinWidth = pen.value as? String
        large.tap()
        XCTAssertNotEqual(pen.value as? String, thinWidth, "Size is applied before closing the popover")
        let savedWidth = pen.value as? String
        XCTAssertTrue(app.sliders["drawing-size-slider"].exists)
        attach(app, "Compact tool size controls")
        app.buttons["drawing-attributes-done"].tap()
        XCTAssertTrue(large.waitForNonExistence(timeout: 5))
        app.terminate()
        app.launch()
        XCTAssertTrue(notes.waitForExistence(timeout: 10))
        notes.tap()
        XCTAssertTrue(pen.waitForExistence(timeout: 10))
        XCTAssertEqual(pen.value as? String, savedWidth)
    }

    func testNotesPagesDoNotTurnWithASwipe() {
        guard UIDevice.current.userInterfaceIdiom == .pad else { return }
        let app = XCUIApplication()
        app.launch()
        let notes = app.buttons["capture-notes"]
        XCTAssertTrue(notes.waitForExistence(timeout: 10))
        detachDraftNotes(app)
        notes.tap()
        let counter = app.buttons["notebook-page"]
        XCTAssertTrue(counter.waitForExistence(timeout: 10))
        let start = counter.label
        let total = Int(start.split(separator: "/").last?.trimmingCharacters(in: .whitespaces) ?? "") ?? 1
        // Go to the last page first, if this notebook has several.
        for _ in 1..<max(total, 1) { app.buttons["Next page"].tap() }
        XCTAssertEqual(counter.label, "\(total) / \(total)")

        let window = app.windows.firstMatch
        let shown = app.otherElements["notebook-visible-frame"]
        let rightEdge = window.coordinate(withNormalizedOffset: CGVector(dx: 0.985, dy: 0.5))
        let leftEdge = window.coordinate(withNormalizedOffset: CGVector(dx: 0.015, dy: 0.5))
        let right = window.coordinate(withNormalizedOffset: CGVector(dx: 0.85, dy: 0.5))
        let left = window.coordinate(withNormalizedOffset: CGVector(dx: 0.15, dy: 0.5))
        let before = shown.value as? String
        // Off the last page from the right edge: no new page.
        rightEdge.press(forDuration: 0.05, thenDragTo: left)
        right.press(forDuration: 0.05, thenDragTo: left)
        sleep(1)
        XCTAssertEqual(counter.label, "\(total) / \(total)", "a swipe never adds a page")
        XCTAssertFalse(app.otherElements["notebook-new-page-marker"].exists)
        let middle = window.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.5))
        middle.press(forDuration: 0.05, thenDragTo: window.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.15)))
        middle.press(forDuration: 0.05, thenDragTo: window.coordinate(withNormalizedOffset: CGVector(dx: 0.7, dy: 0.8)))
        sleep(1)
        XCTAssertEqual(shown.value as? String, before, "one finger never scrolls a notes page")
        // The button is how a page is added.
        app.buttons["notebook-add-page"].tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "\(total + 1) / \(total + 1)"))
        attach(app, "notes new page")
        // Back from the left edge: neither a page turn nor Back.
        leftEdge.press(forDuration: 0.05, thenDragTo: right)
        sleep(1)
        XCTAssertEqual(counter.label, "\(total + 1) / \(total + 1)", "a swipe never turns a page")
        XCTAssertTrue(app.buttons["notebook-save"].exists, "the left edge doesn't leave the notebook")
        app.buttons["Previous page"].tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "\(total) / \(total + 1)"))
        // A page fits whole either way up: no vertical scrolling sideways on.
        XCUIDevice.shared.orientation = .landscapeLeft
        addTeardownBlock { XCUIDevice.shared.orientation = .portrait }
        XCTAssertTrue(waitForValue(shown) { frame in
            frame[1] <= 0.5 && frame[1] + frame[3] >= 1753.5 && frame[0] <= 0.5 && frame[0] + frame[2] >= 1239.5
        }, "the whole A4 page on screen in landscape: \(shown.value ?? "nil")")
        attach(app, "notes landscape")
        XCUIDevice.shared.orientation = .portrait
        XCTAssertTrue(waitForValue(shown) { frame in frame[1] + frame[3] >= 1753.5 && frame[0] + frame[2] >= 1239.5 })

        // Leave no notes in the entry draft for the next test.
        app.navigationBars.buttons.element(boundBy: 0).tap()
        detachDraftNotes(app)
    }

    /// The drawing toolbar is the only way to change tools on a notes page,
    /// so it has to outlive every way of moving between pages.
    func testDrawingToolbarStaysThroughPageChanges() {
        guard UIDevice.current.userInterfaceIdiom == .pad else { return }
        let app = XCUIApplication()
        app.launch()
        let notes = app.buttons["capture-notes"]
        XCTAssertTrue(notes.waitForExistence(timeout: 10))
        detachDraftNotes(app)
        notes.tap()
        let counter = app.buttons["notebook-page"]
        XCTAssertTrue(counter.waitForExistence(timeout: 10))
        let tools = app.buttons["drawing-all-tools"]
        XCTAssertTrue(tools.waitForExistence(timeout: 5))
        XCTAssertTrue(becomesHittable(tools), "toolbar shown on the first page")

        app.buttons["notebook-add-page"].tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "2 / 2"))
        attach(app, "toolbar after adding a page")
        XCTAssertTrue(becomesHittable(tools), "toolbar shown after adding a page")

        app.buttons["Previous page"].tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "1 / 2"))
        attach(app, "toolbar after turning back")
        XCTAssertTrue(becomesHittable(tools), "toolbar shown after turning back")

        counter.tap()
        app.buttons["Page 2"].tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "2 / 2"))
        XCTAssertTrue(becomesHittable(tools), "toolbar shown after picking a page")

        app.navigationBars.buttons.element(boundBy: 0).tap()
        detachDraftNotes(app)
    }

    /// The ink log, in the notebook's menu, reads what the editor did: here
    /// the page added. On the iPad it is how a Pencil-only fault is seen.
    func testNotebookInkLogShowsWhatHappened() {
        guard UIDevice.current.userInterfaceIdiom == .pad else { return }
        let app = XCUIApplication()
        app.launch()
        let notes = app.buttons["capture-notes"]
        XCTAssertTrue(notes.waitForExistence(timeout: 10))
        detachDraftNotes(app)
        notes.tap()
        let counter = app.buttons["notebook-page"]
        XCTAssertTrue(counter.waitForExistence(timeout: 10))
        app.buttons["notebook-add-page"].tap()
        XCTAssertTrue(waitForLabel(counter, equalTo: "2 / 2"))

        app.buttons["notebook-more"].tap()
        let open = app.buttons["notebook-ink-log"]
        XCTAssertTrue(open.waitForExistence(timeout: 5))
        open.tap()
        let text = app.staticTexts["notebook-ink-log-text"]
        XCTAssertTrue(text.waitForExistence(timeout: 5))
        XCTAssertTrue(text.label.contains("add p2 after p1"), text.label)
        app.buttons["Done"].tap()

        app.navigationBars.buttons.element(boundBy: 0).tap()
        detachDraftNotes(app)
    }

    /// Notes reopen the entry draft's notebook until the entry is saved, so a
    /// test that wants a fresh one first takes any left over by an earlier
    /// test (or an earlier try of this one) out of the draft. They stay in Draw.
    /// A pinch does nothing to a notes page until Zoom is switched on in the
    /// menu: a palm the Pencil misses lands as one. Off again, the page fits.
    func testNotebookZoomIsOffUntilSwitchedOn() {
        guard UIDevice.current.userInterfaceIdiom == .pad else { return }
        let app = XCUIApplication()
        app.launch()
        let notes = app.buttons["capture-notes"]
        XCTAssertTrue(notes.waitForExistence(timeout: 10))
        detachDraftNotes(app)
        notes.tap()
        let shown = app.otherElements["notebook-visible-frame"]
        XCTAssertTrue(shown.waitForExistence(timeout: 10))
        XCTAssertTrue(waitForValue(shown) { $0[2] >= 1239.5 }, "starts fitted: \(shown.value ?? "nil")")
        let fitted = shown.value as? String
        let window = app.windows.firstMatch

        window.pinch(withScale: 3, velocity: 1)
        sleep(1)
        XCTAssertEqual(shown.value as? String, fitted, "a pinch with zoom off leaves the page fitted")

        let more = app.buttons["notebook-more"]
        more.tap()
        let zoom = app.buttons["notebook-zoom"]
        XCTAssertTrue(zoom.waitForExistence(timeout: 5))
        XCTAssertFalse(zoom.isSelected, "Zoom starts off")
        zoom.tap()
        window.pinch(withScale: 3, velocity: 1)
        XCTAssertTrue(waitForValue(shown) { $0[2] < 1200 }, "zoomed in: \(shown.value ?? "nil")")
        attach(app, "notebook zoomed")

        more.tap()
        XCTAssertTrue(zoom.waitForExistence(timeout: 5))
        XCTAssertTrue(zoom.isSelected)
        zoom.tap()
        XCTAssertTrue(waitForValue(shown) { $0[2] >= 1239.5 }, "back to the fit: \(shown.value ?? "nil")")

        app.navigationBars.buttons.element(boundBy: 0).tap()
        detachDraftNotes(app)
    }

    /// The composer keeps its draft (words, links, a typed URL, clips) in the
    /// app's own storage, and nothing resets that between tests: whatever one
    /// test leaves in it is the next one's starting draft, and a failed attempt
    /// leaves its own for the retry. A test that saves from the composer, or
    /// checks what it starts with, owns its entry and starts from an empty one.
    /// (testAWebPageLinkIsAddedLikeAVideo left a link behind, and an entry
    /// saved 26 tests later in the same shard came out with "2 links".)
    private func discardLeftoverDraft(_ app: XCUIApplication, file: StaticString = #filePath, line: UInt = #line) {
        let discard = app.buttons["Discard draft"]
        XCTAssertTrue(discard.waitForExistence(timeout: 10), "No Discard draft on the Capture tab", file: file, line: line)
        guard discard.isEnabled else { return }
        discard.tap()
        let confirmation = app.alerts["Discard this draft?"]
        XCTAssertTrue(confirmation.waitForExistence(timeout: 5), file: file, line: line)
        confirmation.buttons["Discard"].tap()
        let empty = NSPredicate(format: "enabled == false")
        XCTAssertEqual(XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: empty, object: discard)], timeout: 5),
                       .completed, "the leftover draft was discarded", file: file, line: line)
    }

    /// Waits for `element` to be on screen and tappable. A page turn's
    /// animation can still be running a second later on CI's iPad simulator,
    /// so a fixed sleep and one look was a coin toss there.
    private func becomesHittable(_ element: XCUIElement, timeout: TimeInterval = 5) -> Bool {
        let hittable = NSPredicate(format: "exists == true AND hittable == true")
        return XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: hittable, object: element)],
                              timeout: timeout) == .completed
    }

    /// Waits for recording to have started, answering the microphone prompt
    /// whenever it shows. iOS asks on the first recording of a fresh simulator
    /// and the prompt can take several seconds to appear on CI; the tests used
    /// to tap the app once after 3 seconds so the interruption monitor would
    /// answer it, and a prompt that came later than that one tap was never
    /// answered. The prompt belongs to SpringBoard, so answer it there directly.
    private func waitForRecording(_ app: XCUIApplication, timeout: TimeInterval = 15,
                                  until started: () -> Bool) -> Bool {
        let springboard = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        let deadline = Date().addingTimeInterval(timeout)
        repeat {
            if started() { return true }
            let allow = springboard.alerts.buttons["Allow"]
            if allow.exists { allow.tap() }
            RunLoop.current.run(until: Date().addingTimeInterval(0.5))
        } while Date() < deadline
        return started()
    }

    private func detachDraftNotes(_ app: XCUIApplication) {
        let row = app.buttons["capture-draft-notes"]
        guard row.waitForExistence(timeout: 3) else { return }
        row.swipeLeft()
        let remove = app.buttons["Remove"]
        if remove.waitForExistence(timeout: 3) { remove.tap() }
        XCTAssertTrue(waitForAbsence(row), "the old notes left the draft")
    }

    /// Mean per-channel difference between two screenshots, 0...255, or
    /// infinity when they are not the same size. The simulator does not draw a
    /// translucent control identically every time, so a picture expected to be
    /// unchanged needs a tolerance rather than equal PNG bytes.
    private func meanPixelDifference(_ a: XCUIScreenshot, _ b: XCUIScreenshot) -> Double {
        func rgba(_ shot: XCUIScreenshot) -> (bytes: [UInt8], width: Int, height: Int)? {
            guard let image = shot.image.cgImage else { return nil }
            let width = image.width, height = image.height
            var bytes = [UInt8](repeating: 0, count: width * height * 4)
            guard let context = CGContext(
                data: &bytes, width: width, height: height, bitsPerComponent: 8, bytesPerRow: width * 4,
                space: CGColorSpaceCreateDeviceRGB(), bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
            ) else { return nil }
            context.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
            return (bytes, width, height)
        }
        guard let x = rgba(a), let y = rgba(b), x.width == y.width, x.height == y.height else { return .infinity }
        var total = 0
        for i in x.bytes.indices where i % 4 != 3 {
            total += abs(Int(x.bytes[i]) - Int(y.bytes[i]))
        }
        return Double(total) / Double(x.width * x.height * 3)
    }

    private func waitForAbsence(_ element: XCUIElement) -> Bool {
        let predicate = NSPredicate(format: "exists == false")
        return XCTWaiter().wait(for: [XCTNSPredicateExpectation(predicate: predicate, object: element)], timeout: 5) == .completed
    }

    /// Waits for the canvas's visible frame (x, y, width, height, in canvas
    /// units) to satisfy `check`.
    private func waitForValue(_ element: XCUIElement, _ check: @escaping ([Double]) -> Bool) -> Bool {
        let predicate = NSPredicate { object, _ in
            let frame = ((object as? XCUIElement)?.value as? String ?? "").split(separator: ",").compactMap { Double($0) }
            return frame.count == 4 && check(frame)
        }
        return XCTWaiter().wait(for: [XCTNSPredicateExpectation(predicate: predicate, object: element)], timeout: 5) == .completed
    }

    private func waitForLabel(_ element: XCUIElement, equalTo value: String? = nil, notEqualTo other: String? = nil) -> Bool {
        let format = value != nil ? "label == %@" : "label != %@"
        let predicate = NSPredicate(format: format, value ?? other ?? "")
        return XCTWaiter().wait(for: [XCTNSPredicateExpectation(predicate: predicate, object: element)], timeout: 5) == .completed
    }

    /// A book opens at its chapter, Chapters goes back to the list rather
    /// than pushing another one, so however many chapters are picked, Back
    /// is always chapter → list → library.
    func testChapterBackGoesToTheChapterListOnce() {
        let app = XCUIApplication()
        app.launchArguments.append("-libraryFixture")
        app.launch()
        openMore(app, "Library")
        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        XCTAssertTrue(app.navigationBars["Chapter 4"].waitForExistence(timeout: 10), "opens where it was left")

        let list = app.navigationBars["The Long Way Round"]
        for chapter in ["Chapter 2", "Chapter 5", "Chapter 1"] {
            app.navigationBars.buttons["Chapters"].tap()
            XCTAssertTrue(list.waitForExistence(timeout: 5), "Chapters goes back to the list")
            let row = app.staticTexts[chapter]
            for _ in 0..<6 where !reachable(row) { app.swipeUp() }
            row.tap()
            XCTAssertTrue(app.navigationBars[chapter].waitForExistence(timeout: 10))
        }
        attach(app, "third chapter")

        app.navigationBars["Chapter 1"].buttons.firstMatch.tap()
        XCTAssertTrue(list.waitForExistence(timeout: 5), "Back from a chapter is the chapter list")
        list.buttons.firstMatch.tap()
        XCTAssertTrue(app.navigationBars["Library"].waitForExistence(timeout: 5), "and then the library")
        XCTAssertTrue(book.waitForExistence(timeout: 5))
        // Coming back out and in again resumes once more, with no stale reader:
        // at the Continue bookmark, which outranks the chapter last read.
        book.tap()
        XCTAssertTrue(app.navigationBars["Chapter 4"].waitForExistence(timeout: 10), "reopens at the Continue point")
        app.navigationBars["Chapter 4"].buttons.firstMatch.tap()
        XCTAssertTrue(list.waitForExistence(timeout: 5))
    }

    /// An iPad window in Split View or Slide Over has the iPhone's five-slot
    /// bottom bar. With every destination a tab, iPadOS put the rest in its own
    /// More list, nesting each one's navigation stack inside it: Library and the
    /// reader had two bars and two Backs. A compact iPad gets the iPhone's tabs.
    func testCompactIPadKeepsOneNavigationBar() throws {
        try XCTSkipIf(UIDevice.current.userInterfaceIdiom != .pad)
        let app = XCUIApplication()
        app.launchArguments += ["-libraryFixture", "-compactWidth"]
        app.launch()
        let bar = app.tabBars.firstMatch
        XCTAssertTrue(bar.waitForExistence(timeout: settle))
        XCTAssertEqual(bar.buttons.allElementsBoundByIndex.map(\.label),
                       ["Capture", "Journal", "Chat", "Todo", "More"])

        bar.buttons["More"].tap()
        XCTAssertTrue(app.navigationBars["More"].waitForExistence(timeout: 10))
        for row in ["Study", "Draw", "Library", "Jobs", "Writing", "Learning", "Settings"] {
            XCTAssertTrue(app.buttons["more-\(row)"].exists, "\(row) is in More")
        }
        app.buttons["more-Library"].tap()
        XCTAssertTrue(app.navigationBars["Library"].waitForExistence(timeout: 10))
        XCTAssertEqual(app.navigationBars.count, 1, "one bar over Library")

        let book = app.staticTexts["The Long Way Round"]
        XCTAssertTrue(book.waitForExistence(timeout: 10))
        book.tap()
        XCTAssertTrue(app.navigationBars["Chapter 4"].waitForExistence(timeout: 10))
        XCTAssertEqual(app.navigationBars.count, 1, "one bar over the reader")
        attach(app, "compact reader")

        // Back walks chapter → chapter list → Library → More, one bar each.
        app.navigationBars["Chapter 4"].buttons.firstMatch.tap()
        XCTAssertTrue(app.navigationBars["The Long Way Round"].waitForExistence(timeout: 5))
        app.navigationBars["The Long Way Round"].buttons.firstMatch.tap()
        XCTAssertTrue(app.navigationBars["Library"].waitForExistence(timeout: 5))
        app.navigationBars["Library"].buttons.firstMatch.tap()
        XCTAssertTrue(app.navigationBars["More"].waitForExistence(timeout: 5))
        XCTAssertEqual(app.navigationBars.count, 1)
    }

    private func attach(_ app: XCUIApplication, _ name: String) {
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = name
        shot.lifetime = .keepAlways
        add(shot)
    }
}

private extension XCUIElement {
    /// A segment selected by a swipe updates a beat after the gesture ends.
    func waitForSelection(timeout: TimeInterval) -> Bool {
        let selected = NSPredicate(format: "isSelected == true")
        return XCTWaiter.wait(for: [XCTNSPredicateExpectation(predicate: selected, object: self)],
                              timeout: timeout) == .completed
    }
}

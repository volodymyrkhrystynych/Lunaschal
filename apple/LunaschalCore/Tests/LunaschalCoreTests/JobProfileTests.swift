import Foundation
import XCTest
@testable import LunaschalCore

final class JobProfileTests: XCTestCase {
    // The shape `load_profile` sends: camelCased columns, SQLite nulls, the
    // feed preferences the phone ignores, and `links` in both of the forms
    // that exist in real databases (the seed writes bare URL strings).
    private let serverJSON = """
    {"profile": {"id": 1, "fullName": "Jordan Rivera", "email": "j@example.com", "phone": "555-0100",
                 "location": "Toronto, ON", "headline": "Backend engineer", "summary": null,
                 "links": [{"label": "GitHub", "url": "https://github.com/jr"}, "https://www.example.com/jordan"],
                 "workAuthorization": "Canadian citizen", "salaryExpectation": "", "noticePeriod": "2 weeks",
                 "availabilityDate": "", "relocationWillingness": "", "securityClearance": "", "eeoAnswers": "",
                 "maxDistanceKm": 50.0, "softSalaryFloor": null, "avoidClearanceRoles": false,
                 "companyBlacklist": [], "editedAt": "2026-10-14T13:05:00+00:00",
                 "createdAt": "2026-09-01T00:00:00+00:00", "updatedAt": "2026-10-20T00:00:00+00:00"},
     "roles": [{"id": "R1", "company": "Acme", "title": "Engineer", "location": "", "startLabel": "2021",
                "endLabel": "Present", "ord": 0, "createdAt": "x", "updatedAt": "x",
                "bullets": [{"id": "B1", "roleId": "R1", "text": "Built billing.", "ord": 0, "tags": []},
                            {"id": "B2", "roleId": "R1", "text": "Cut deploys to 5 min.", "ord": 1, "tags": null}]}],
     "skills": [{"id": "S1", "name": "Python", "category": "", "years": 6, "ord": 0},
                {"id": "S2", "name": "Swift", "category": "", "years": null, "ord": 1}],
     "education": [{"id": "E1", "institution": "U of T", "credential": "BSc", "field": "CS",
                    "startLabel": "", "endLabel": "2018", "notes": "", "ord": 0}],
     "answers": [{"id": "A1", "slug": null, "question": "Notice period?", "answer": "Two weeks", "ord": 0, "tags": []}]}
    """

    private func decoded() throws -> JobProfile {
        try JSONDecoder().decode(JobProfile.self, from: Data(serverJSON.utf8))
    }

    func testDecodesTheServersProfile() throws {
        let profile = try decoded()
        XCTAssertEqual(profile.contact.fullName, "Jordan Rivera")
        XCTAssertEqual(profile.contact.summary, "", "null reads as empty, not a failure")
        XCTAssertEqual(profile.roles.first?.bullets.map(\.text), ["Built billing.", "Cut deploys to 5 min."])
        XCTAssertEqual(profile.roles.first?.dates, "2021 – Present")
        XCTAssertEqual(profile.skills.map(\.years), [6, nil])
        XCTAssertEqual(profile.education.first?.credential, "BSc")
        XCTAssertNil(profile.answers.first?.slug)
        XCTAssertFalse(profile.isEmpty)
    }

    func testReadsBothLinkShapes() throws {
        let links = try decoded().contact.links
        XCTAssertEqual(links, [JobProfile.Link(label: "GitHub", url: "https://github.com/jr"),
                               JobProfile.Link(label: "example.com", url: "https://www.example.com/jordan")])
    }

    func testReadsTheEditDate() throws {
        let edited = try XCTUnwrap(try decoded().editedAt)
        XCTAssertEqual(edited, ISO8601DateFormatter().date(from: "2026-10-14T13:05:00Z"))
        XCTAssertNil(JobProfile().editedAt, "never edited")
    }

    func testAFreshProfileDecodesFromAlmostNothing() throws {
        let profile = try JSONDecoder().decode(JobProfile.self, from: Data(#"{"profile": {"id": 1}}"#.utf8))
        XCTAssertTrue(profile.isEmpty)
        XCTAssertNil(profile.editedAt)
    }

    // MARK: Only what changed is sent

    func testContactChangesAreOnlyTheEditedFields() throws {
        let original = try decoded().contact
        var edited = original
        edited.phone = "555-0199"
        edited.noticePeriod = "1 month"
        let changes = edited.changes(from: original)
        XCTAssertEqual(Set(changes.keys), ["phone", "noticePeriod"])
        XCTAssertEqual(changes["phone"] as? String, "555-0199")
    }

    func testAnUnchangedContactSendsNothing() throws {
        let contact = try decoded().contact
        XCTAssertTrue(contact.changes(from: contact).isEmpty)
    }

    func testEditedLinksAreSentAsObjects() throws {
        let original = try decoded().contact
        var edited = original
        edited.links.removeLast()
        let sent = try XCTUnwrap(edited.changes(from: original)["links"] as? [[String: String]])
        XCTAssertEqual(sent, [["label": "GitHub", "url": "https://github.com/jr"]])
    }

    func testRoleAndEducationChanges() throws {
        let profile = try decoded()
        var role = profile.roles[0]
        role.endLabel = "2026"
        XCTAssertEqual(role.changes(from: profile.roles[0]).keys.sorted(), ["endLabel"])
        var school = profile.education[0]
        school.field = "Computer Science"
        XCTAssertEqual(school.changes(from: profile.education[0])["field"] as? String, "Computer Science")
    }

    // MARK: The reminder

    private var calendar: Calendar = {
        var c = Calendar(identifier: .gregorian)
        c.timeZone = TimeZone(identifier: "America/Toronto")!
        return c
    }()

    private func date(_ y: Int, _ m: Int, _ d: Int, _ h: Int = 12, _ min: Int = 0) -> Date {
        calendar.date(from: DateComponents(year: y, month: m, day: d, hour: h, minute: min))!
    }

    func testFirstReminderIsTheMorningThirtyDaysAfterTheEdit() {
        let next = ProfileReminder.next(edited: date(2026, 10, 1, 21), paused: false,
                                        now: date(2026, 10, 2), calendar: calendar)
        XCTAssertEqual(next, date(2026, 10, 31, 10))
    }

    func testOnceDueItRepeatsWeekly() {
        let edited = date(2026, 10, 1)
        // The first reminder (Oct 31 10:00) has passed: next is a week on.
        XCTAssertEqual(ProfileReminder.next(edited: edited, paused: false, now: date(2026, 10, 31, 11), calendar: calendar),
                       date(2026, 11, 7, 10))
        XCTAssertEqual(ProfileReminder.next(edited: edited, paused: false, now: date(2026, 11, 20), calendar: calendar),
                       date(2026, 11, 21, 10))
    }

    func testAnEditPushesItBack() {
        let now = date(2026, 11, 20)
        let stale = ProfileReminder.next(edited: date(2026, 10, 1), paused: false, now: now, calendar: calendar)
        let fresh = ProfileReminder.next(edited: date(2026, 11, 19), paused: false, now: now, calendar: calendar)
        XCTAssertEqual(stale, date(2026, 11, 21, 10))
        XCTAssertEqual(fresh, date(2026, 12, 19, 10))
    }

    func testNoReminderWhenPausedOrNeverEdited() {
        XCTAssertNil(ProfileReminder.next(edited: date(2026, 10, 1), paused: true, now: date(2026, 11, 20), calendar: calendar))
        XCTAssertNil(ProfileReminder.next(edited: nil, paused: false, now: date(2026, 11, 20), calendar: calendar))
    }

    func testTheReminderStaysAtTenAcrossADaylightSavingChange() {
        // Toronto leaves daylight time on Nov 1 2026; a fixed 30×86400 seconds
        // would land at 09:00 instead.
        let next = ProfileReminder.next(edited: date(2026, 10, 20), paused: false, now: date(2026, 10, 21), calendar: calendar)
        XCTAssertEqual(calendar.component(.hour, from: next!), 10)
    }

    func testStalenessCountsCalendarDays() {
        let edited = date(2026, 10, 1, 23)
        XCTAssertEqual(ProfileReminder.daysSince(edited, now: date(2026, 10, 2, 1), calendar: calendar), 1)
        XCTAssertFalse(ProfileReminder.isStale(edited, now: date(2026, 10, 30), calendar: calendar))
        XCTAssertTrue(ProfileReminder.isStale(edited, now: date(2026, 10, 31), calendar: calendar))
        XCTAssertFalse(ProfileReminder.isStale(nil, now: date(2026, 10, 31), calendar: calendar))
    }

    // MARK: The cached copy

    func testTheProfileSurvivesTheCache() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let store = try JobStore(root: root)
        XCTAssertNil(store.cachedProfile())
        let profile = try decoded()
        try store.saveProfile(profile)
        XCTAssertEqual(store.cachedProfile(), profile)
    }
}

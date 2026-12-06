import Foundation
import XCTest
@testable import LunaschalCore

final class JobApplicationsTests: XCTestCase {
    // GET /api/jobs/applications/<id>, trimmed: SQLite's 0/1 flags, the
    // server's filesystem paths (which the phone must not keep), a resume
    // with a reviewer note and one reworded bullet, and fields it ignores.
    private let detailJSON = """
    {"id": "A1", "jobId": "J1", "status": "ready", "steer": "lead with payments", "coverLetter": "",
     "coverLetterRequired": 0, "appliedAt": null, "queuedAt": "2026-12-01T10:00:00+00:00", "queueError": null,
     "company": "Globex", "title": "Backend Engineer", "jobUrl": "https://boards.example/globex/1",
     "location": "Toronto, ON", "description": "We use Python.", "archived": 0,
     "resumes": [{"id": "R2", "label": "Backend Engineer", "pdfPath": "/srv/data/jobs/A1/R2.pdf",
                  "docxPath": null, "purgedAt": null, "createdAt": "2026-12-01T11:00:00+00:00",
                  "html": "<html>…</html>", "keywords": {"matched": ["python"]},
                  "review": {"pdfChecked": true, "issues": ["Low quantified impact"]},
                  "content": {"summary": "Backend engineer.",
                              "selectedBullets": [
                                {"bulletId": "B1", "roleId": "R", "index": 0, "company": "Acme", "roleTitle": "Engineer",
                                 "original": "Helped with the billing service in Python.",
                                 "text": "Led the billing service rewrite in Python and Kafka, cutting costs 40%.",
                                 "rewritten": true},
                                {"bulletId": "B2", "roleId": "R", "index": 1, "company": "Acme", "roleTitle": "Engineer",
                                 "original": "Cut page load time in half.", "text": "Cut page load time in half.",
                                 "rewritten": false}],
                              "emphasis": ["python"], "keywords": {"matched": ["python"], "missing": ["kubernetes"], "coverage": 0.5},
                              "draftReview": ["Leads with impact"]}}],
     "emails": [], "recordedAnswers": [], "fillRuns": [], "statusEvents": []}
    """

    private func detail() throws -> JobApplicationDetail {
        try JSONDecoder().decode(JobApplicationDetail.self, from: Data(detailJSON.utf8))
    }

    func testDecodesTheServersApplication() throws {
        let detail = try detail()
        XCTAssertEqual(detail.application.title, "Backend Engineer")
        XCTAssertEqual(detail.application.jobURL, "https://boards.example/globex/1")
        XCTAssertFalse(detail.application.archived, "0 reads as false")
        XCTAssertFalse(detail.coverLetterRequired)
        XCTAssertFalse(detail.isSent)
        let resume = try XCTUnwrap(detail.latest)
        XCTAssertTrue(resume.hasPDF)
        XCTAssertFalse(resume.purged)
        XCTAssertEqual(resume.issues, ["Low quantified impact"])
        XCTAssertEqual(resume.content.missing, ["kubernetes"])
        XCTAssertEqual(resume.content.draftReview, ["Leads with impact"])
        XCTAssertEqual(resume.content.reworded.map(\.bulletID), ["B1"])
    }

    func testTheCachedCopyKeepsNoServerPath() throws {
        let data = try JSONEncoder().encode(try detail())
        let text = String(decoding: data, as: UTF8.self)
        XCTAssertFalse(text.contains("/srv/data"), "a stored filesystem path must not be cached on the phone")
        let back = try JSONDecoder().decode(JobApplicationDetail.self, from: data)
        XCTAssertEqual(back, try detail())
        XCTAssertTrue(back.latest!.hasPDF, "the flag survives without the path")
    }

    func testTheCacheRoundTrips() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let store = try JobStore(root: root)
        let detail = try detail()
        try store.saveApplication(detail)
        try store.saveApplications([detail.application])
        XCTAssertEqual(store.cachedApplication("A1"), detail)
        XCTAssertEqual(store.cachedApplications(), [detail.application])
        XCTAssertNil(store.cachedApplication("../A1"), "an id never becomes a path")
    }

    // MARK: Grouping

    func testSplitsReadyBuildingAndSent() {
        let apps = [
            JobApplication(id: "1", status: "ready", title: "Older", readyAt: "2026-11-28T10:00:00+00:00"),
            JobApplication(id: "2", status: "ready", title: "Newer", readyAt: "2026-12-01T10:00:00+00:00"),
            JobApplication(id: "3", status: "draft", title: "Being built", queuedAt: "2026-12-01T10:00:00+00:00"),
            JobApplication(id: "4", status: "interview", title: "Talking", appliedAt: "2026-11-01T10:00:00+00:00"),
            JobApplication(id: "5", status: "submitted", title: "Sent", appliedAt: "2026-11-20T10:00:00+00:00"),
            JobApplication(id: "6", status: "rejected", title: "No"),
            JobApplication(id: "7", status: "ready", title: "Expired", archived: true),
        ]
        let groups = ApplicationGroups.split(apps)
        XCTAssertEqual(groups.ready.map(\.title), ["Newer", "Older"])
        XCTAssertEqual(groups.building.map(\.title), ["Being built"])
        XCTAssertEqual(groups.sent.map(\.title), ["Sent", "Talking"])
    }

    // MARK: New claims

    func testFlagsNumbersTechnologiesAndScopeTheOriginalNeverSaid() {
        let added = NewClaims.added(original: "Helped with the billing service in Python.",
                                    rewritten: "Led the billing service rewrite in Python and Kafka, cutting costs 40%.")
        XCTAssertEqual(added, ["Led", "Kafka", "40%"])
    }

    func testAWordHiddenInsideAnOriginalWordIsStillNew() {
        XCTAssertEqual(NewClaims.added(original: "Handled the known billing migrations.",
                                       rewritten: "Led and owned the billing migrations."), ["Led", "owned"])
        XCTAssertEqual(NewClaims.added(original: "Cut costs 40%.", rewritten: "Cut costs by 4 points."), ["4"])
    }

    func testAnUnchangedOrMerelyReorderedBulletFlagsNothing() {
        XCTAssertEqual(NewClaims.added(original: "Built billing in Python; cut costs 40%.",
                                       rewritten: "Cut costs 40% by building billing in Python."), [])
        let bullet = TailoredBullet(bulletID: "B", original: "Same text.", text: "Same text.")
        XCTAssertEqual(bullet.newClaims, [])
    }

    func testKeepsTheSymbolsThatMakeANameAName() {
        XCTAssertEqual(NewClaims.added(original: "Wrote services.", rewritten: "Wrote services in C++ and Node.js."),
                       ["C++", "Node.js"])
        XCTAssertEqual(NewClaims.added(original: "Shipped the CI/CD pipeline.", rewritten: "Shipped the CI/CD pipeline faster."), [])
    }

    func testTheFirstWordIsNotATermJustForBeingCapitalised() {
        XCTAssertEqual(NewClaims.added(original: "made the dashboard faster", rewritten: "Rebuilt the dashboard to be faster"), [])
    }

    // MARK: The Answer Kit

    func testParsesAPastedQuestionList() {
        let pasted = """
        1. Why do you want to work here?
        - Years of Python experience?
        • Salary expectation?

        2) Notice period?
        x
        """
        XCTAssertEqual(AnswerKit.questions(pasted), ["Why do you want to work here?", "Years of Python experience?",
                                                     "Salary expectation?", "Notice period?"])
    }

    func testDecodesAnswers() throws {
        let json = #"{"answers": [{"label": "Email", "type": "text", "options": [], "answer": "a@b.c", "source": "profile"}]}"#
        struct Reply: Decodable { let answers: [KitAnswer] }
        let answers = try JSONDecoder().decode(Reply.self, from: Data(json.utf8)).answers
        XCTAssertEqual(answers, [KitAnswer(label: "Email", answer: "a@b.c", source: "profile")])
        XCTAssertEqual(AnswerKit.sourceLabel("unanswered"), "Needs you")
    }

    // MARK: The downloaded file's name

    func testKeepsTheServersFilenameButNothingUnsafe() {
        XCTAssertEqual(ResumeFile.name(suggested: "Jordan Rivera Resume.pdf"), "Jordan Rivera Resume.pdf")
        XCTAssertEqual(ResumeFile.name(suggested: "../../etc/Resume"), "etcResume.pdf")
        XCTAssertEqual(ResumeFile.name(suggested: nil), "Resume.pdf")
    }
}

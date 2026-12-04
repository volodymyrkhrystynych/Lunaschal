#if DEBUG
import Foundation
import LunaschalCore

/// What the Jobs feed's UI test reads, since UI tests run with no server:
/// launched with `-jobsFeedFixture`, the cached feed is replaced with a few
/// made-up postings covering each kind of card (triaged and not, flagged,
/// remote, located, no salary), and any unsent decisions are cleared so a
/// rerun starts from the full feed. Debug builds only.
enum JobsFixture {
    static let argument = "-jobsFeedFixture"

    static func seedIfAsked(root: URL) throws {
        guard ProcessInfo.processInfo.arguments.contains(argument) else { return }
        let folder = root.appendingPathComponent("jobs", isDirectory: true)
        if FileManager.default.fileExists(atPath: folder.path) { try FileManager.default.removeItem(at: folder) }
        let iso = ISO8601DateFormatter()
        let daysAgo = { (days: Double) in iso.string(from: Date().addingTimeInterval(-days * 86_400)) }
        let reasons = { (matched: [String], missing: [String]) in FeedJob.MatchReasons(matched: matched, missing: missing) }
        let store = try JobStore(root: folder)
        // The top card's body as the server formats it, already on the phone.
        try store.savePosting("01K7ZZZZZZZZZZZZZZZZZZZZJ1", """
            ### About the role

            You will own the **sync engine** that keeps technicians working through dead zones.

            ### What you'll do

            - Design the SQLite schema and its migrations
            - Write the conflict rules
              - per field, not per row
            - Ship *weekly*

            ### How to apply

            1. Send a resume
            2. Talk to the team
            """ + String(repeating: "\n\nWe care about offline-first software that never loses a technician's work.", count: 6))
        try store.saveFeed([
            FeedJob(id: "01K7ZZZZZZZZZZZZZZZZZZZZJ1", title: "Senior iOS Engineer", company: "Northwind Labs",
                    location: "Toronto, ON", salaryMin: 140_000, salaryMax: 170_000, salaryCurrency: "CAD",
                    description: String(repeating: "You will own the sync engine that keeps technicians working "
                        + "through dead zones, from the SQLite schema to the conflict rules. ", count: 6),
                    url: "https://example.com/jobs/ios", matchReasons: reasons(["swift", "swiftui", "sqlite"], ["kotlin"]),
                    postedAt: daysAgo(1), createdAt: daysAgo(1), triageFit: "strong",
                    triageSummary: "Own the offline sync layer of a field-service app. Small team, SwiftUI throughout.",
                    distanceKm: 2.4, distancePrecision: "exact", workLocation: "hybrid"),
            FeedJob(id: "01K7ZZZZZZZZZZZZZZZZZZZZJ2", title: "Backend Developer (Python)", company: "Fable & Finch",
                    location: "Remote - Canada", remote: true, salaryMin: 110_000, salaryCurrency: "CAD",
                    url: "https://example.com/jobs/python", matchReasons: reasons(["python", "flask"], ["django", "aws"]),
                    postedAt: daysAgo(3), createdAt: daysAgo(2), triageFit: "possible",
                    triageSummary: "Flask services behind a scheduling product. Fully remote within Canada.",
                    workLocation: "remote"),
            FeedJob(id: "01K7ZZZZZZZZZZZZZZZZZZZZJ3", title: "Full-Stack Engineer", company: "Harbourfront Health",
                    location: "Mississauga, ON",
                    description: "We are looking for a full-stack engineer to join our patient portal team. You will "
                        + "work across a React front end and Python services, and help us move to a modern CI setup.",
                    url: "https://example.com/jobs/fullstack",
                    matchReasons: reasons(["react", "typescript", "python"], ["java"]),
                    createdAt: daysAgo(0), distanceKm: 27, distancePrecision: "city"),
            FeedJob(id: "01K7ZZZZZZZZZZZZZZZZZZZZJ4", title: "Principal Platform Architect", company: "Meridian Bank",
                    location: "Toronto, ON", salaryMin: 210_000, salaryMax: 250_000, salaryCurrency: "CAD",
                    url: "https://example.com/jobs/principal", matchReasons: reasons(["python"], ["java", "kubernetes", "terraform"]),
                    postedAt: daysAgo(6), createdAt: daysAgo(5), triageFit: "stretch",
                    triageSummary: "Lead platform architecture for a retail bank. Fifteen years' experience expected.",
                    triageFlags: [FeedJob.Flag(kind: "seniority_mismatch", detail: "Asks for 15+ years"),
                                  FeedJob.Flag(kind: "security_clearance", detail: "Reliability clearance")],
                    distanceKm: 0.8, distancePrecision: "district", workLocation: "onsite"),
            FeedJob(id: "01K7ZZZZZZZZZZZZZZZZZZZZJ5", title: "Mobile Developer, 6-month contract", company: "Lakeshore Studio",
                    location: "Hamilton, ON", url: "https://example.com/jobs/contract",
                    matchReasons: reasons(["swift"], ["flutter", "dart", "firebase"]),
                    postedAt: daysAgo(9), createdAt: daysAgo(8), triageFit: "stretch",
                    triageSummary: "Six-month Flutter contract rebuilding a retail app.",
                    triageFlags: [FeedJob.Flag(kind: "contract_only", detail: "Six months, no extension mentioned"),
                                  FeedJob.Flag(kind: "stack_mismatch", detail: "Flutter rather than native")],
                    distanceKm: 58, distancePrecision: "city", workLocation: "onsite"),
        ])
        // A profile last edited 40 days ago, so the feed shows the stale
        // banner and the profile screen has a role to open.
        var contact = JobProfile.Contact()
        contact.fullName = "Jordan Rivera"
        contact.email = "jordan@example.com"
        contact.noticePeriod = "2 weeks"
        // Forty calendar days, not 40 × 86,400 seconds: across a daylight-saving
        // change late in the evening the latter lands on the day after, and the
        // screen correctly says 39.
        contact.editedAt = iso.string(from: Calendar.current.date(byAdding: .day, value: -40, to: Date())!)
        try JobStore(root: folder).saveProfile(JobProfile(
            contact: contact,
            roles: [JobProfile.Role(id: "01K7ZZZZZZZZZZZZZZZZZZZZR1", company: "Acme", title: "Senior Engineer",
                                    startLabel: "2021", endLabel: "Present", bullets: [
                JobProfile.Bullet(id: "01K7ZZZZZZZZZZZZZZZZZZZZB1", roleId: "01K7ZZZZZZZZZZZZZZZZZZZZR1",
                                  text: "Rebuilt the billing pipeline in Python.", ord: 0),
            ])],
            skills: [JobProfile.Skill(id: "01K7ZZZZZZZZZZZZZZZZZZZZS1", name: "Swift")]))
        // Applications: two ready to send (one whose rewrite adds things the
        // original never said), one still being built, one already sent.
        let ready = JobApplication(id: "01K7ZZZZZZZZZZZZZZZZZZZZA1", jobID: "01K7ZZZZZZZZZZZZZZZZZZZZJ1", status: "ready",
                                   title: "Senior iOS Engineer", company: "Northwind Labs", location: "Toronto, ON",
                                   jobURL: "https://example.com/jobs/ios", readyAt: daysAgo(1))
        let applications = [
            ready,
            JobApplication(id: "01K7ZZZZZZZZZZZZZZZZZZZZA2", status: "ready", title: "Backend Developer (Python)",
                           company: "Fable & Finch", readyAt: daysAgo(3)),
            JobApplication(id: "01K7ZZZZZZZZZZZZZZZZZZZZA3", status: "draft", title: "Full-Stack Engineer",
                           company: "Harbourfront Health", queuedAt: daysAgo(0)),
            JobApplication(id: "01K7ZZZZZZZZZZZZZZZZZZZZA4", status: "submitted", title: "Platform Engineer",
                           company: "Meridian Bank", appliedAt: daysAgo(6)),
        ]
        try store.saveApplications(applications)
        try store.saveApplication(JobApplicationDetail(application: ready, resumes: [ResumeVersion(
            id: "01K7ZZZZZZZZZZZZZZZZZZZZV1", label: "Senior iOS Engineer",
            content: TailoredContent(
                summary: "iOS engineer who owns offline sync end to end.",
                selectedBullets: [
                    TailoredBullet(bulletID: "01K7ZZZZZZZZZZZZZZZZZZZZB1", company: "Acme", roleTitle: "Senior Engineer",
                                   original: "Helped rebuild the billing pipeline in Python.",
                                   text: "Led the billing pipeline rebuild in Python and Kafka, cutting costs 40%."),
                    TailoredBullet(bulletID: "01K7ZZZZZZZZZZZZZZZZZZZZB2", company: "Acme", roleTitle: "Senior Engineer",
                                   original: "Shipped the offline sync layer in SwiftUI.",
                                   text: "Shipped the offline sync layer in SwiftUI."),
                ],
                matched: ["swift", "swiftui"], missing: ["kotlin"]),
            createdAt: daysAgo(1))]))
    }
}
#endif

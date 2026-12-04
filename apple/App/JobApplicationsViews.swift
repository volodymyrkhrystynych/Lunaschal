import LunaschalCore
import SwiftUI
import UIKit

/// Jobs → Applications: what you queued, now that it has a resume. The
/// list and each application are read from the server and kept, so the
/// last copies still read offline; every change goes straight to the
/// server, like the profile, since the desktop edits the same rows.
@MainActor
final class JobApplicationsModel: ObservableObject {
    @Published private(set) var applications: [JobApplication]
    @Published private(set) var loading = false
    @Published var error: String?
    let capture: CaptureModel

    init(capture: CaptureModel) {
        self.capture = capture
        applications = capture.jobStore.cachedApplications()
    }

    var groups: (ready: [JobApplication], building: [JobApplication], sent: [JobApplication]) {
        ApplicationGroups.split(applications)
    }

    func refresh() async {
        guard let api = capture.chatAPI() else {
            error = "Showing the last list loaded. Sign in to load new ones."
            return
        }
        loading = true
        defer { loading = false }
        do {
            applications = try await api.jobApplications()
            try? capture.jobStore.saveApplications(applications)
            error = nil
        } catch {
            if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled { return }
            self.error = "Showing the last list loaded. \(error.localizedDescription)"
        }
    }

    /// A sent application moves to Sent here at once, before the next read.
    func markedSent(_ id: String) {
        guard let index = applications.firstIndex(where: { $0.id == id }) else { return }
        applications[index].status = "submitted"
        applications[index].appliedAt = ISO8601DateFormatter().string(from: Date())
        try? capture.jobStore.saveApplications(applications)
    }
}

struct JobApplicationsView: View {
    @StateObject private var model: JobApplicationsModel

    init(capture: CaptureModel) {
        _model = StateObject(wrappedValue: JobApplicationsModel(capture: capture))
    }

    var body: some View {
        let groups = model.groups
        List {
            if let error = model.error {
                Section { Text(error).font(.footnote).foregroundStyle(.secondary) }
            }
            if !groups.ready.isEmpty {
                Section {
                    ForEach(groups.ready) { row($0) }
                } header: {
                    Text("Ready to send (\(groups.ready.count))")
                } footer: {
                    Text("Check the resume, then apply on the job's site. An application left unsent for a week moves to the Archive.")
                }
            }
            if !groups.building.isEmpty {
                Section("Being built (\(groups.building.count))") { ForEach(groups.building) { row($0) } }
            }
            if !groups.sent.isEmpty {
                Section("Sent (\(groups.sent.count))") { ForEach(groups.sent) { row($0) } }
            }
        }
        .overlay {
            if groups.ready.isEmpty && groups.building.isEmpty && groups.sent.isEmpty {
                if model.loading { ProgressView() }
                else {
                    ContentUnavailableView("No applications yet", systemImage: "tray",
                                           description: Text("Queue a posting in Jobs and its tailored resume shows up here."))
                }
            }
        }
        .navigationTitle("Applications")
        .refreshable { await model.refresh() }
        .task { await model.refresh() }
    }

    private func row(_ application: JobApplication) -> some View {
        NavigationLink {
            JobApplicationDetailView(capture: model.capture, application: application,
                                     onSent: { model.markedSent(application.id) })
        } label: {
            VStack(alignment: .leading, spacing: 2) {
                Text(application.title.isEmpty ? "Untitled posting" : application.title)
                Text([application.company, application.location].filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.caption).foregroundStyle(.secondary)
                if let note = Self.note(application) {
                    Text(note).font(.caption2).foregroundStyle(application.queueError == nil ? Color.secondary : Color.orange)
                }
            }
        }
        .accessibilityIdentifier("job-application-\(application.id)")
    }

    private static func note(_ application: JobApplication) -> String? {
        if let error = application.queueError { return "Couldn't build the resume: \(error)" }
        let relative = RelativeDateTimeFormatter()
        switch application.status {
        case "ready":
            return application.readyDate.map { "Ready \(relative.localizedString(for: $0, relativeTo: Date()))" }
        case "draft":
            return application.queuedAt != nil ? "Queued — the resume is being written" : "Draft"
        default:
            let sent = application.appliedDate.map { "Sent \(relative.localizedString(for: $0, relativeTo: Date()))" }
            return [sent, application.status == "submitted" ? nil : application.status.capitalized]
                .compactMap { $0 }.joined(separator: " · ")
        }
    }
}

// MARK: One application

@MainActor
final class JobApplicationDetailModel: ObservableObject {
    @Published private(set) var detail: JobApplicationDetail?
    @Published private(set) var busy = false
    @Published var error: String?
    /// The downloaded PDF, ready to hand to the share sheet.
    @Published private(set) var pdf: URL?
    let capture: CaptureModel
    let id: String

    init(capture: CaptureModel, id: String) {
        self.capture = capture
        self.id = id
        detail = capture.jobStore.cachedApplication(id)
    }

    var signedIn: Bool { capture.chatAPI() != nil }

    func refresh() async {
        guard let api = capture.chatAPI() else { return }
        do {
            keep(try await api.jobApplication(id))
            error = nil
        } catch {
            if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled { return }
            self.error = "Showing the last copy. \(error.localizedDescription)"
        }
    }

    private func keep(_ fresh: JobApplicationDetail) {
        detail = fresh
        try? capture.jobStore.saveApplication(fresh)
    }

    /// Runs one change, then re-reads. False only when the change itself failed.
    @discardableResult
    func perform(_ change: (JournalAPI) async throws -> Void) async -> Bool {
        guard let api = capture.chatAPI() else {
            error = "Sign in to change this application."
            return false
        }
        busy = true
        defer { busy = false }
        let done: Bool
        do {
            try await change(api)
            done = true
            error = nil
        } catch {
            done = false
            self.error = "Not saved: \(error.localizedDescription)"
        }
        do { keep(try await api.jobApplication(id)) } catch {
            if done { self.error = "Saved, but couldn't reload it. Pull to refresh." }
        }
        return done
    }

    func preparePDF() async {
        guard let version = detail?.latest, let api = capture.chatAPI() else {
            error = "Sign in to download the resume."
            return
        }
        busy = true
        defer { busy = false }
        do {
            let folder = FileManager.default.temporaryDirectory.appendingPathComponent("resumes/\(version.id)", isDirectory: true)
            pdf = try await api.downloadResumePDF(version.id, into: folder)
        } catch {
            self.error = "Couldn't download the resume: \(error.localizedDescription)"
        }
    }
}

struct JobApplicationDetailView: View {
    @StateObject private var model: JobApplicationDetailModel
    let summary: JobApplication
    let onSent: () -> Void
    @State private var editing = false
    @State private var confirmSent = false
    @Environment(\.openURL) private var openURL

    init(capture: CaptureModel, application: JobApplication, onSent: @escaping () -> Void) {
        _model = StateObject(wrappedValue: JobApplicationDetailModel(capture: capture, id: application.id))
        summary = application
        self.onSent = onSent
    }

    private var application: JobApplication { model.detail?.application ?? summary }

    var body: some View {
        List {
            if let error = model.error {
                Section { Text(error).font(.footnote).foregroundStyle(.orange) }
            }
            header
            if let detail = model.detail, let resume = detail.latest {
                ResumeReviewSections(resume: resume, sent: detail.isSent)
                actions(detail, resume)
            } else if application.status == "draft" {
                Section { Text("The tailored resume is still being written. Pull to refresh.").foregroundStyle(.secondary) }
            } else if model.detail == nil {
                Section {
                    if model.signedIn { ProgressView() }
                    else { Text("Sign in to load this application.").foregroundStyle(.secondary) }
                }
            }
        }
        .navigationTitle(application.company.isEmpty ? "Application" : application.company)
        .navigationBarTitleDisplayMode(.inline)
        .refreshable { await model.refresh() }
        .task { await model.refresh() }
        .sheet(isPresented: $editing) {
            if let resume = model.detail?.latest {
                ResumeEditView(resume: resume) { summary, bullets in
                    await model.perform { _ = try await $0.editResume(resume.id, summary: summary, bullets: bullets) }
                }
            }
        }
        .confirmationDialog("Mark this application as sent?", isPresented: $confirmSent, titleVisibility: .visible) {
            Button("Mark as sent") {
                Task {
                    if await model.perform({ try await $0.submitApplication(application.id) }) { onSent() }
                }
            }
        } message: {
            Text("Its resume is locked as the record of what the employer received.")
        }
    }

    private var header: some View {
        Section {
            VStack(alignment: .leading, spacing: 4) {
                Text(application.title).font(.headline)
                Text([application.company, application.location].filter { !$0.isEmpty }.joined(separator: " · "))
                    .font(.subheadline).foregroundStyle(.secondary)
            }
            if let url = URL(string: application.jobURL), !application.jobURL.isEmpty {
                Button("Open the posting", systemImage: "safari") { openURL(url) }
                    .accessibilityIdentifier("job-application-open")
            }
        }
    }

    @ViewBuilder private func actions(_ detail: JobApplicationDetail, _ resume: ResumeVersion) -> some View {
        Section {
            if !detail.isSent {
                Button("Fix the wording", systemImage: "pencil") { editing = true }
                    .disabled(model.busy || resume.purged)
                    .accessibilityIdentifier("job-application-edit")
            }
            if resume.hasPDF && !resume.purged {
                if let pdf = model.pdf {
                    ShareLink(item: pdf) { Label("Share or save the PDF", systemImage: "square.and.arrow.up") }
                } else {
                    Button("Get the PDF", systemImage: "arrow.down.doc") { Task { await model.preparePDF() } }
                        .disabled(model.busy)
                        .accessibilityIdentifier("job-application-pdf")
                }
            }
            NavigationLink { AnswerKitView(model: model) } label: {
                Label("Answer the form's questions", systemImage: "text.bubble")
            }
            .accessibilityIdentifier("job-application-answers")
            if !detail.isSent {
                Button("Mark as sent", systemImage: "paperplane") { confirmSent = true }
                    .disabled(model.busy)
                    .accessibilityIdentifier("job-application-sent")
            }
        } footer: {
            if detail.isSent {
                Text("Sent, so this resume is the record of what the employer received and can't be edited.")
            } else if resume.hasPDF && !resume.purged {
                Text("Save the PDF to Files, then pick it from the job site's upload button.")
            }
        }
    }
}

/// What the model did to your resume for this posting, laid out to be
/// checked: every reworded bullet over your original, with anything it
/// added that the original never said marked for a closer look.
struct ResumeReviewSections: View {
    let resume: ResumeVersion
    let sent: Bool

    private var reworded: [TailoredBullet] { resume.content.reworded }
    private var flagged: Int { reworded.filter { !$0.newClaims.isEmpty }.count }

    var body: some View {
        Section {
            if resume.content.summary.isEmpty {
                Text("No summary").foregroundStyle(.secondary)
            } else {
                Text(resume.content.summary)
            }
        } header: {
            Text("Summary")
        } footer: {
            Text("Written by the model for this posting. Check it says nothing your accomplishments don't.")
        }

        Section {
            ForEach(resume.content.selectedBullets) { bullet in
                BulletReviewRow(bullet: bullet)
            }
        } header: {
            Text("On the resume (\(resume.content.selectedBullets.count))")
        } footer: {
            Text(reworded.isEmpty
                 ? "Every bullet is in your own words."
                 : "\(reworded.count) reworded\(flagged > 0 ? ", \(flagged) with something your original didn't say" : ""). Your original is shown under each.")
        }

        if !resume.content.missing.isEmpty || !resume.issues.isEmpty {
            Section("Worth knowing") {
                if !resume.content.missing.isEmpty {
                    Text("The posting asks for \(resume.content.missing.prefix(8).joined(separator: ", ")) — not in your profile, so not claimed.")
                        .font(.callout)
                }
                ForEach(resume.issues, id: \.self) { Text($0).font(.callout).foregroundStyle(.orange) }
            }
        }
    }
}

private struct BulletReviewRow: View {
    let bullet: TailoredBullet

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(bullet.text)
            if bullet.rewritten {
                Text(bullet.original)
                    .font(.caption).foregroundStyle(.secondary).strikethrough()
                let claims = bullet.newClaims
                if !claims.isEmpty {
                    Label("New: \(claims.joined(separator: ", "))", systemImage: "exclamationmark.triangle")
                        .font(.caption.weight(.semibold)).foregroundStyle(.orange)
                        .accessibilityIdentifier("job-bullet-new-claims")
                }
            }
            Text("\(bullet.company) · \(bullet.roleTitle)").font(.caption2).foregroundStyle(.secondary)
        }
        .padding(.vertical, 2)
    }
}

/// Fix the wording: the summary and each bullet's text. Company, role and
/// your original come from the stored version, so an edit can reword an
/// accomplishment but never move it to another job. Emptying a bullet
/// removes it from the resume.
struct ResumeEditView: View {
    let resume: ResumeVersion
    let save: (String, [(id: String, text: String)]) async -> Bool
    @State private var summary: String
    @State private var texts: [String: String]
    @State private var saving = false
    @Environment(\.dismiss) private var dismiss

    init(resume: ResumeVersion, save: @escaping (String, [(id: String, text: String)]) async -> Bool) {
        self.resume = resume
        self.save = save
        _summary = State(initialValue: resume.content.summary)
        _texts = State(initialValue: Dictionary(uniqueKeysWithValues: resume.content.selectedBullets.map { ($0.bulletID, $0.text) }))
    }

    private var removed: Int { texts.values.filter { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }.count }

    var body: some View {
        NavigationStack {
            Form {
                Section("Summary") {
                    TextField("Summary", text: $summary, axis: .vertical).lineLimit(2...8)
                }
                ForEach(resume.content.selectedBullets) { bullet in
                    Section {
                        TextField("Accomplishment", text: Binding(get: { texts[bullet.bulletID] ?? "" },
                                                                   set: { texts[bullet.bulletID] = $0 }),
                                  axis: .vertical)
                            .lineLimit(1...8)
                        if bullet.rewritten {
                            Button("Use my original wording") { texts[bullet.bulletID] = bullet.original }
                                .font(.caption)
                        }
                    } header: {
                        Text("\(bullet.company) · \(bullet.roleTitle)")
                    } footer: {
                        if bullet.rewritten { Text("Originally: \(bullet.original)") }
                    }
                }
                if removed > 0 {
                    Section { Text("\(removed) empty bullet\(removed == 1 ? "" : "s") will be removed.").foregroundStyle(.orange) }
                }
            }
            .navigationTitle("Fix the wording")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        saving = true
                        let bullets = resume.content.selectedBullets.compactMap { bullet -> (id: String, text: String)? in
                            let text = (texts[bullet.bulletID] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                            return text.isEmpty ? nil : (bullet.bulletID, text)
                        }
                        Task {
                            if await save(summary, bullets) { dismiss() }
                            saving = false
                        }
                    }
                    .disabled(saving)
                }
            }
        }
    }
}

// MARK: The Answer Kit

/// Paste the form's questions, get answers to copy. Facts come from your
/// profile and saved answers with no model call; only what neither covers
/// is written for this job, and each answer says which it is.
struct AnswerKitView: View {
    @ObservedObject var model: JobApplicationDetailModel
    @State private var questions = ""
    @State private var answers: [KitAnswer] = []
    @State private var copied: String?
    @State private var working = false
    @State private var problem: String?

    var body: some View {
        Form {
            Section {
                TextField("Why do you want to work here?\nYears of Python experience?", text: $questions, axis: .vertical)
                    .lineLimit(3...10)
                    .accessibilityIdentifier("answer-kit-questions")
                if UIPasteboard.general.hasStrings {
                    Button("Paste from the clipboard", systemImage: "doc.on.clipboard") {
                        questions = [questions, UIPasteboard.general.string ?? ""].filter { !$0.isEmpty }.joined(separator: "\n")
                    }
                }
                Button(working ? "Answering…" : "Answer") { Task { await answer() } }
                    .disabled(working || AnswerKit.questions(questions).isEmpty)
            } header: {
                Text("The form's questions, one per line")
            } footer: {
                if let problem { Text(problem).foregroundStyle(.orange) }
            }
            ForEach(answers) { item in
                Section {
                    if item.answer.isEmpty {
                        Text("No answer — write this one yourself.").italic().foregroundStyle(.secondary)
                    } else {
                        Text(item.answer).textSelection(.enabled)
                        Button(copied == item.label ? "Copied" : "Copy", systemImage: "doc.on.doc") {
                            UIPasteboard.general.string = item.answer
                            copied = item.label
                        }
                    }
                } header: {
                    Text(item.label)
                } footer: {
                    Text(AnswerKit.sourceLabel(item.source))
                        .foregroundStyle(item.source == "generated" ? Color.accentColor
                                         : item.source == "unanswered" ? Color.orange : Color.secondary)
                }
            }
        }
        .navigationTitle("Answer Kit")
        .navigationBarTitleDisplayMode(.inline)
    }

    private func answer() async {
        guard let api = model.capture.chatAPI() else {
            problem = "Sign in to answer questions."
            return
        }
        working = true
        defer { working = false }
        do {
            answers = try await api.answerKit(model.id, questions: AnswerKit.questions(questions))
            problem = nil
        } catch {
            problem = "Couldn't answer: \(error.localizedDescription)"
        }
    }
}

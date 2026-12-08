import LunaschalCore
import SwiftUI
import UserNotifications

/// The monthly "your job profile is getting old" notification, scheduled on
/// the phone. Core's `ProfileReminder` decides when; this only hands that
/// moment to iOS, replacing whatever was scheduled before, so every fresh copy
/// of the profile — from this screen, the Jobs feed or a full sync — moves it.
@MainActor
enum JobProfileReminders {
    static let enabledKey = "jobProfileReminderEnabled"

    /// On unless switched off: the reminder is the point of the feature.
    static var enabled: Bool { UserDefaults.standard.object(forKey: enabledKey) as? Bool ?? true }

    /// Asks for permission the first time Jobs is opened, not at launch.
    static func askIfUndecided() async {
        guard enabled else { return }
        let center = UNUserNotificationCenter.current()
        guard await center.notificationSettings().authorizationStatus == .notDetermined else { return }
        _ = try? await center.requestAuthorization(options: [.alert, .sound, .badge])
    }

    static func reschedule(profile: JobProfile?, paused: Bool, now: Date = Date()) async {
        let center = UNUserNotificationCenter.current()
        center.removePendingNotificationRequests(withIdentifiers: [ProfileReminder.notificationID])
        guard enabled, let profile, let edited = profile.editedAt,
              let at = ProfileReminder.next(edited: edited, paused: paused, now: now)
        else { return }
        let status = await center.notificationSettings().authorizationStatus
        guard status == .authorized || status == .provisional else { return }

        let words = ProfileReminder.message(daysSince: ProfileReminder.daysSince(edited, now: at) ?? ProfileReminder.staleAfterDays)
        let content = UNMutableNotificationContent()
        content.title = words.title
        content.body = words.body
        content.sound = .default
        content.userInfo = ["kind": ProfileReminder.userInfoKind]
        let parts = Calendar.current.dateComponents([.year, .month, .day, .hour, .minute], from: at)
        let request = UNNotificationRequest(identifier: ProfileReminder.notificationID, content: content,
                                            trigger: UNCalendarNotificationTrigger(dateMatching: parts, repeats: false))
        try? await center.add(request)
    }

    nonisolated static func isReminder(_ userInfo: [AnyHashable: Any]) -> Bool {
        userInfo["kind"] as? String == ProfileReminder.userInfoKind
    }
}

/// The profile on screen: the last copy first, then the server's. Every edit
/// goes straight to the server and is followed by a fresh read, so what is
/// shown is always what the server holds — including anything the desktop
/// changed in the meantime.
@MainActor
final class JobProfileModel: ObservableObject {
    @Published private(set) var profile: JobProfile?
    @Published private(set) var paused = false
    @Published private(set) var busy = false
    @Published var error: String?
    private let capture: CaptureModel

    init(capture: CaptureModel) {
        self.capture = capture
        profile = capture.jobStore.cachedProfile()
    }

    var signedIn: Bool { capture.chatAPI() != nil }

    func refresh() async {
        guard let api = capture.chatAPI() else { return }
        do {
            let fresh = try await api.jobProfile()
            paused = (try? await api.jobsPaused()) ?? paused
            keep(fresh)
            error = nil
        } catch {
            if Task.isCancelled || error is CancellationError || (error as? URLError)?.code == .cancelled { return }
            self.error = "Showing the last copy. \(error.localizedDescription)"
        }
    }

    private func keep(_ fresh: JobProfile) {
        profile = fresh
        try? capture.jobStore.saveProfile(fresh)
        let paused = paused
        Task { await JobProfileReminders.reschedule(profile: fresh, paused: paused) }
    }

    /// Runs one write, then re-reads the profile. False only when the write
    /// itself failed: a write that landed is saved, even if the re-read after
    /// it doesn't come back — reporting that as "Not saved" invites a second
    /// tap, and adding a row is not safe to repeat.
    @discardableResult
    func perform(_ write: (JournalAPI) async throws -> Void) async -> Bool {
        guard let api = capture.chatAPI() else {
            error = "Sign in to edit your profile."
            return false
        }
        busy = true
        defer { busy = false }
        let saved: Bool
        do {
            try await write(api)
            saved = true
            error = nil
        } catch {
            saved = false
            self.error = "Not saved: \(error.localizedDescription)"
        }
        // Re-read either way: a role save or a reorder is several writes,
        // and one that failed partway has still changed what the server holds.
        do {
            keep(try await api.jobProfile())
        } catch {
            if saved { self.error = "Saved, but couldn't reload the profile. Pull to refresh." }
        }
        return saved
    }

    func role(_ id: String?) -> JobProfile.Role? { profile?.roles.first { $0.id == id } }

    /// Writes the new order of a list as `ord` on every row whose place changed.
    func reorder(_ section: ProfileSection, ids: [String], previous: [String]) async {
        await perform { api in
            for (index, id) in ids.enumerated() where previous.firstIndex(of: id) != index {
                try await api.updateProfileItem(section, id: id, ["ord": index])
            }
        }
    }
}

// MARK: The profile

struct JobProfileView: View {
    @ObservedObject var model: JobProfileModel
    @State private var draft = JobProfile.Contact()
    @State private var loadedContact: JobProfile.Contact?
    @State private var newSkill = ""
    @State private var newLinkLabel = ""
    @State private var newLinkURL = ""
    @AppStorage(JobProfileReminders.enabledKey) private var remind = true

    private var dirty: Bool { loadedContact.map { !draft.changes(from: $0).isEmpty } ?? false }

    var body: some View {
        Form {
            freshness
            if let error = model.error {
                Section { Text(error).font(.footnote).foregroundStyle(.orange) }
            }
            if model.profile != nil {
                contactSection
                linksSection
                standardAnswersSection
                experienceSection
                skillsSection
                educationSection
                savedAnswersSection
            } else if !model.signedIn {
                Section { Text("Sign in to load your profile.").foregroundStyle(.secondary) }
            } else {
                Section { ProgressView() }
            }
            Section {
                Toggle("Remind me after a month", isOn: $remind)
                    .accessibilityIdentifier("job-profile-reminder")
            } footer: {
                Text("A notification the morning \(ProfileReminder.staleAfterDays) days after the last edit, then weekly until it's updated. None while the job search is paused.")
            }
        }
        .navigationTitle("Profile")
        .toolbar {
            if dirty {
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") { Task { await saveContact() } }
                        .disabled(model.busy)
                        .accessibilityIdentifier("job-profile-save")
                }
            }
        }
        .onAppear { adoptContact() }
        .onChange(of: model.profile?.contact) { _, _ in adoptContact() }
        .onChange(of: remind) { _, on in
            Task {
                if on { await JobProfileReminders.askIfUndecided() }
                await JobProfileReminders.reschedule(profile: model.profile, paused: model.paused)
            }
        }
        .refreshable { await model.refresh() }
        .task { await model.refresh() }
    }

    /// Takes the server's contact block unless there are unsaved edits on
    /// screen, which a background refresh must not wipe.
    private func adoptContact() {
        guard let contact = model.profile?.contact, !dirty else { return }
        draft = contact
        loadedContact = contact
    }

    private func saveContact() async {
        guard let original = loadedContact else { return }
        let changes = draft.changes(from: original)
        guard !changes.isEmpty else { return }
        let saved = await model.perform { api in _ = try await api.updateJobProfile(changes) }
        if saved, let contact = model.profile?.contact {
            draft = contact
            loadedContact = contact
        }
    }

    // MARK: Sections

    @ViewBuilder private var freshness: some View {
        let edited = model.profile?.editedAt
        Section {
            if let days = ProfileReminder.daysSince(edited) {
                Label(days == 0 ? "Updated today" : "Last updated \(days) day\(days == 1 ? "" : "s") ago",
                      systemImage: ProfileReminder.isStale(edited) ? "exclamationmark.circle" : "checkmark.circle")
                    .foregroundStyle(ProfileReminder.isStale(edited) ? .orange : .secondary)
                    .accessibilityIdentifier("job-profile-age")
            } else if model.profile != nil {
                Label("Not edited yet", systemImage: "circle.dashed").foregroundStyle(.secondary)
            }
            if model.paused {
                Text("The job search is paused, so there's no reminder.").font(.footnote).foregroundStyle(.secondary)
            }
        } footer: {
            Text("Every tailored resume is built from this: the model picks and rewords these accomplishments, and can't add any.")
        }
    }

    private var contactSection: some View {
        Section("Contact") {
            field("Full name", $draft.fullName)
            field("Email", $draft.email).keyboardType(.emailAddress).textInputAutocapitalization(.never)
            field("Phone", $draft.phone).keyboardType(.phonePad)
            field("Location", $draft.location)
            field("Street address", $draft.streetAddress)
            field("City", $draft.city)
            field("Province or state", $draft.region)
            field("Postal code", $draft.postalCode)
            field("Country", $draft.country)
            field("Headline", $draft.headline)
            TextField("Default summary", text: $draft.summary, axis: .vertical).lineLimit(2...6)
        }
    }

    private var linksSection: some View {
        Section("Links") {
            ForEach(Array(draft.links.enumerated()), id: \.offset) { index, link in
                VStack(alignment: .leading) {
                    Text(link.label.isEmpty ? link.url : link.label)
                    if !link.label.isEmpty { Text(link.url).font(.caption).foregroundStyle(.secondary) }
                }
                .swipeActions { Button("Remove", role: .destructive) { draft.links.remove(at: index) } }
            }
            HStack {
                TextField("Label", text: $newLinkLabel).frame(maxWidth: 100)
                TextField("https://…", text: $newLinkURL)
                    .keyboardType(.URL).textInputAutocapitalization(.never).autocorrectionDisabled()
                Button("Add") {
                    draft.links.append(JobProfile.Link(label: newLinkLabel.trimmingCharacters(in: .whitespaces),
                                                       url: newLinkURL.trimmingCharacters(in: .whitespaces)))
                    newLinkLabel = ""; newLinkURL = ""
                }
                .disabled(newLinkURL.trimmingCharacters(in: .whitespaces).isEmpty)
            }
        }
    }

    private var standardAnswersSection: some View {
        Section {
            field("Work authorization", $draft.workAuthorization)
            field("Salary expectation", $draft.salaryExpectation)
            field("Notice period", $draft.noticePeriod)
            field("Available from", $draft.availabilityDate)
            field("Relocation", $draft.relocationWillingness)
            field("Security clearance", $draft.securityClearance)
            TextField("Self-identification / EEO", text: $draft.eeoAnswers, axis: .vertical).lineLimit(1...4)
        } header: {
            Text("Standard answers")
        } footer: {
            Text("Filled into application forms word for word. Save with the button at the top.")
        }
    }

    private var experienceSection: some View {
        Section("Experience") {
            ForEach(model.profile?.roles ?? []) { role in
                NavigationLink { RoleEditorView(model: model, roleID: role.id) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(role.title.isEmpty ? "Untitled role" : role.title)
                        Text([role.company, role.dates].filter { !$0.isEmpty }.joined(separator: " · "))
                            .font(.caption).foregroundStyle(.secondary)
                        Text("\(role.bullets.count) accomplishment\(role.bullets.count == 1 ? "" : "s")")
                            .font(.caption2).foregroundStyle(.secondary)
                    }
                }
                .accessibilityIdentifier("job-profile-role")
            }
            .onMove { from, to in
                guard let roles = model.profile?.roles else { return }
                var ids = roles.map(\.id)
                ids.move(fromOffsets: from, toOffset: to)
                Task { await model.reorder(.roles, ids: ids, previous: roles.map(\.id)) }
            }
            NavigationLink { RoleEditorView(model: model, roleID: nil) } label: {
                Label("Add a role", systemImage: "plus")
            }
        }
    }

    private var skillsSection: some View {
        Section("Skills") {
            ForEach(model.profile?.skills ?? []) { skill in
                Text(skill.name)
                    .swipeActions {
                        Button("Delete", role: .destructive) {
                            Task { await model.perform { try await $0.deleteProfileItem(.skills, id: skill.id) } }
                        }
                    }
            }
            TextField("Add a skill", text: $newSkill)
                .onSubmit {
                    let name = newSkill.trimmingCharacters(in: .whitespaces)
                    guard !name.isEmpty else { return }
                    let ord = model.profile?.skills.count ?? 0
                    // Cleared only once it has landed, so a failed add
                    // leaves the text there to try again.
                    Task {
                        if await model.perform({ _ = try await $0.createProfileItem(.skills, ["name": name, "ord": ord]) }),
                           newSkill.trimmingCharacters(in: .whitespaces) == name {
                            newSkill = ""
                        }
                    }
                }
                .submitLabel(.done)
        }
    }

    private var educationSection: some View {
        Section("Education") {
            ForEach(model.profile?.education ?? []) { school in
                NavigationLink { EducationEditorView(model: model, educationID: school.id) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(school.institution.isEmpty ? "Untitled" : school.institution)
                        Text([school.credential, school.field].filter { !$0.isEmpty }.joined(separator: ", "))
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            NavigationLink { EducationEditorView(model: model, educationID: nil) } label: {
                Label("Add education", systemImage: "plus")
            }
        }
    }

    private var savedAnswersSection: some View {
        Section {
            ForEach(model.profile?.answers ?? []) { answer in
                NavigationLink { SavedAnswerEditorView(model: model, answerID: answer.id) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(answer.question.isEmpty ? "Untitled question" : answer.question)
                        Text(answer.answer).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                    }
                }
            }
            NavigationLink { SavedAnswerEditorView(model: model, answerID: nil) } label: {
                Label("Add a question", systemImage: "plus")
            }
        } header: {
            Text("Saved answers")
        } footer: {
            Text("Questions you keep being asked. Forms that ask something close get your answer as written.")
        }
    }

    private func field(_ title: String, _ text: Binding<String>) -> some View {
        TextField(title, text: text)
    }
}

/// Opened from the reminder notification, over whatever was on screen.
struct JobProfileSheet: View {
    @StateObject private var model: JobProfileModel
    @Environment(\.dismiss) private var dismiss

    init(capture: CaptureModel) {
        _model = StateObject(wrappedValue: JobProfileModel(capture: capture))
    }

    var body: some View {
        NavigationStack {
            JobProfileView(model: model)
                .toolbar {
                    ToolbarItem(placement: .cancellationAction) { Button("Done") { dismiss() } }
                }
        }
    }
}

// MARK: One role and its accomplishments

struct RoleEditorView: View {
    @ObservedObject var model: JobProfileModel
    let roleID: String?
    @Environment(\.dismiss) private var dismiss
    @State private var draft = JobProfile.Role(id: "")
    @State private var loaded = false
    @State private var bulletTexts: [String: String] = [:]
    @State private var newBullet = ""
    @State private var confirmDelete = false

    private var stored: JobProfile.Role? { model.role(roleID) }
    private var bullets: [JobProfile.Bullet] { stored?.bullets ?? [] }

    private var changedBullets: [JobProfile.Bullet] {
        bullets.filter { bullet in
            let text = bulletTexts[bullet.id]?.trimmingCharacters(in: .whitespacesAndNewlines)
            return text != nil && text != bullet.text && !(text ?? "").isEmpty
        }
    }

    private var dirty: Bool {
        guard let stored else { return !draft.title.isEmpty || !draft.company.isEmpty }
        return !draft.changes(from: stored).isEmpty || !changedBullets.isEmpty
    }

    var body: some View {
        Form {
            if let error = model.error {
                Section { Text(error).font(.footnote).foregroundStyle(.orange) }
            }
            Section("Role") {
                TextField("Job title", text: $draft.title)
                TextField("Company", text: $draft.company)
                TextField("Location", text: $draft.location)
                TextField("From (e.g. 2021)", text: $draft.startLabel)
                TextField("To (e.g. Present)", text: $draft.endLabel)
            }
            if roleID != nil {
                Section {
                    ForEach(bullets) { bullet in
                        TextField("Accomplishment", text: binding(for: bullet), axis: .vertical)
                            .lineLimit(1...8)
                            .accessibilityIdentifier("job-profile-bullet")
                            .swipeActions {
                                Button("Delete", role: .destructive) {
                                    Task { await model.perform { try await $0.deleteProfileItem(.bullets, id: bullet.id) } }
                                }
                            }
                    }
                    .onMove { from, to in
                        var ids = bullets.map(\.id)
                        ids.move(fromOffsets: from, toOffset: to)
                        Task { await model.reorder(.bullets, ids: ids, previous: bullets.map(\.id)) }
                    }
                    TextField("Add an accomplishment", text: $newBullet, axis: .vertical)
                        .lineLimit(1...8)
                        .onSubmit(addBullet)
                    Button("Add", action: addBullet)
                        .disabled(newBullet.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                } header: {
                    Text("Accomplishments")
                } footer: {
                    Text("One fact each, in your words: what you did and what came of it. Tailoring can reword these but never add one.")
                }
                Section {
                    Button("Delete this role", role: .destructive) { confirmDelete = true }
                }
            }
        }
        .navigationTitle(roleID == nil ? "New role" : (draft.title.isEmpty ? "Role" : draft.title))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("Save") { Task { await save() } }.disabled(!dirty || model.busy)
            }
            if roleID != nil, bullets.count > 1 {
                ToolbarItem(placement: .bottomBar) { EditButton() }
            }
        }
        .confirmationDialog("Delete this role and its \(bullets.count) accomplishments?",
                            isPresented: $confirmDelete, titleVisibility: .visible) {
            Button("Delete", role: .destructive) {
                Task {
                    guard let id = roleID else { return }
                    if await model.perform({ try await $0.deleteProfileItem(.roles, id: id) }) { dismiss() }
                }
            }
        }
        .onAppear {
            guard !loaded else { return }
            loaded = true
            if let stored { draft = stored }
        }
    }

    private func binding(for bullet: JobProfile.Bullet) -> Binding<String> {
        Binding(get: { bulletTexts[bullet.id] ?? bullet.text }, set: { bulletTexts[bullet.id] = $0 })
    }

    private func addBullet() {
        let text = newBullet.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let roleID, !text.isEmpty else { return }
        let ord = bullets.count
        // Cleared only once it has landed: an accomplishment can be a long
        // thing to type twice.
        Task {
            if await model.perform({ _ = try await $0.createProfileItem(.bullets, ["roleId": roleID, "text": text, "ord": ord]) }),
               newBullet.trimmingCharacters(in: .whitespacesAndNewlines) == text {
                newBullet = ""
            }
        }
    }

    private func save() async {
        if let stored {
            let changes = draft.changes(from: stored)
            let edits = changedBullets.map { ($0.id, bulletTexts[$0.id]!.trimmingCharacters(in: .whitespacesAndNewlines)) }
            let saved = await model.perform { api in
                if !changes.isEmpty { try await api.updateProfileItem(.roles, id: stored.id, changes) }
                for (id, text) in edits { try await api.updateProfileItem(.bullets, id: id, ["text": text]) }
            }
            if saved { bulletTexts = [:]; if let fresh = model.role(roleID) { draft = fresh } }
        } else {
            let fields: [String: Any] = [
                "title": draft.title, "company": draft.company, "location": draft.location,
                "startLabel": draft.startLabel, "endLabel": draft.endLabel,
                "ord": model.profile?.roles.count ?? 0,
            ]
            if await model.perform({ _ = try await $0.createProfileItem(.roles, fields) }) { dismiss() }
        }
    }
}

// MARK: Education and saved answers

struct EducationEditorView: View {
    @ObservedObject var model: JobProfileModel
    let educationID: String?
    @Environment(\.dismiss) private var dismiss
    @State private var draft = JobProfile.Education(id: "")
    @State private var loaded = false

    private var stored: JobProfile.Education? { model.profile?.education.first { $0.id == educationID } }

    var body: some View {
        Form {
            if let error = model.error {
                Section { Text(error).font(.footnote).foregroundStyle(.orange) }
            }
            Section {
                TextField("Institution", text: $draft.institution)
                TextField("Credential (e.g. BSc)", text: $draft.credential)
                TextField("Field of study", text: $draft.field)
                TextField("From", text: $draft.startLabel)
                TextField("To", text: $draft.endLabel)
                TextField("Notes", text: $draft.notes, axis: .vertical).lineLimit(1...4)
            }
            if let stored {
                Section {
                    Button("Delete", role: .destructive) {
                        Task { if await model.perform({ try await $0.deleteProfileItem(.education, id: stored.id) }) { dismiss() } }
                    }
                }
            }
        }
        .navigationTitle(educationID == nil ? "New education" : "Education")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("Save") { Task { await save() } }
                    .disabled(model.busy || (stored.map { draft.changes(from: $0).isEmpty }
                                             ?? draft.institution.trimmingCharacters(in: .whitespaces).isEmpty))
            }
        }
        .onAppear {
            guard !loaded else { return }
            loaded = true
            if let stored { draft = stored }
        }
    }

    private func save() async {
        let saved: Bool
        if let stored {
            let changes = draft.changes(from: stored)
            saved = await model.perform { try await $0.updateProfileItem(.education, id: stored.id, changes) }
        } else {
            var fields = draft.changes(from: JobProfile.Education(id: ""))
            fields["ord"] = model.profile?.education.count ?? 0
            saved = await model.perform { _ = try await $0.createProfileItem(.education, fields) }
        }
        if saved { dismiss() }
    }
}

struct SavedAnswerEditorView: View {
    @ObservedObject var model: JobProfileModel
    let answerID: String?
    @Environment(\.dismiss) private var dismiss
    @State private var question = ""
    @State private var answer = ""
    @State private var loaded = false

    private var stored: JobProfile.SavedAnswer? { model.profile?.answers.first { $0.id == answerID } }

    var body: some View {
        Form {
            if let error = model.error {
                Section { Text(error).font(.footnote).foregroundStyle(.orange) }
            }
            Section("Question") { TextField("e.g. Why do you want to work here?", text: $question, axis: .vertical) }
            Section("Your answer") { TextField("Answer", text: $answer, axis: .vertical).lineLimit(3...12) }
            if let stored {
                Section {
                    Button("Delete", role: .destructive) {
                        Task { if await model.perform({ try await $0.deleteProfileItem(.answers, id: stored.id) }) { dismiss() } }
                    }
                }
            }
        }
        .navigationTitle(answerID == nil ? "New answer" : "Saved answer")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .confirmationAction) {
                Button("Save") { Task { await save() } }
                    .disabled(model.busy || question.trimmingCharacters(in: .whitespaces).isEmpty
                              || (stored?.question == question && stored?.answer == answer))
            }
        }
        .onAppear {
            guard !loaded else { return }
            loaded = true
            question = stored?.question ?? ""
            answer = stored?.answer ?? ""
        }
    }

    private func save() async {
        let fields: [String: Any] = ["question": question, "answer": answer]
        let saved: Bool
        if let stored {
            saved = await model.perform { try await $0.updateProfileItem(.answers, id: stored.id, fields) }
        } else {
            var create = fields
            create["ord"] = model.profile?.answers.count ?? 0
            saved = await model.perform { _ = try await $0.createProfileItem(.answers, create) }
        }
        if saved { dismiss() }
    }
}

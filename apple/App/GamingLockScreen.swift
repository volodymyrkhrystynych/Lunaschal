import SwiftUI
import LunaschalCore

/// Settings → Coach → Gaming lock: the switch, the workdays, where today
/// stands — time left and the stop time once a session is open — an hour
/// more for a finished to-do, and the override. The normal way to unlock is
/// to tell the chat you're done with work (or, on a day off, that you want to
/// play); the override is deliberately a typed reason, and it shows up in
/// tomorrow's review.
struct GamingLockScreen: View {
    @ObservedObject private var reminders = CoachReminders.shared
    @State private var status: GamingStatus?
    @State private var problem: String?
    @State private var overriding = false
    @State private var reason = ""
    @State private var pauseInference = true
    @State private var busy = false
    /// Why the last change or override didn't go through; cleared on the next try.
    @State private var failure: String?

    var body: some View {
        Form {
            if let status {
                Section {
                    Toggle("Gaming lock", isOn: Binding(
                        get: { status.settings.enabled },
                        set: { on in save(["enabled": on]) }))
                        .accessibilityIdentifier("gaming-lock-enabled")
                    if status.settings.enabled {
                        Text("Workdays").font(.caption).foregroundStyle(.secondary)
                        HStack(spacing: 6) {
                            ForEach(0..<7, id: \.self) { day in
                                let on = status.settings.days.contains(day)
                                Button(GamingStatus.weekdayLabels[day]) { toggle(day) }
                                    .buttonStyle(.bordered).tint(on ? .accentColor : .secondary)
                                    .font(.caption)
                                    .accessibilityAddTraits(on ? .isSelected : [])
                            }
                        }
                        Toggle("Exercise before each unlock and hour", isOn: Binding(
                            get: { status.settings.exercise != false },
                            set: { on in save(["exercise": on]) }))
                            .accessibilityIdentifier("gaming-exercise-enabled")
                    }
                } footer: {
                    Text("Your server closes Steam, Battle.net, Lutris and Heroic until a session is open. On workdays you open one by telling the chat you're done with work, and finishing a to-do; on other days by asking to play. A session is two hours of play, then an hour per finished to-do — up to five hours on a workday, ten on a day off — and ends at the stop time you pick. Habits marked “Required before gaming” (hold one in the habit list) have to be ticked first, every day. Every unlock and every extra hour also costs three home exercises (two 20 lb dumbbells at most, each shown with how to do it), a little more over time — log them in the workout log and they tick off.")
                }
                Section("Today") {
                    Text(status.summary()).accessibilityIdentifier("gaming-lock-status")
                    if let exercise = status.exercise {
                        Text(exercise.step == 0 ? "Exercise to unlock — log these in your workouts:"
                             : "Exercise for the next hour — log these in your workouts:")
                            .font(.caption).foregroundStyle(.secondary)
                        ForEach(exercise.items) { item in
                            Label(item.line, systemImage: item.met ? "checkmark.circle.fill" : "circle")
                                .accessibilityIdentifier("gaming-exercise")
                            if let guide = item.guide, !item.met { ExerciseHowTo(guide: guide) }
                        }
                    }
                    if let failure, !overriding {
                        Text(failure).foregroundStyle(.red).accessibilityIdentifier("gaming-lock-failure")
                    }
                    if let session = status.session, session.canExtend, !(status.choices ?? []).isEmpty {
                        Text("Finish one of these, then buy an hour:").font(.caption).foregroundStyle(.secondary)
                        ForEach(status.choices ?? []) { choice in
                            Button("Another hour for “\(choice.title)”") { extend(choice) }
                                .disabled(busy)
                                .accessibilityIdentifier("gaming-extend")
                        }
                    }
                    if let session = status.session, session.canExtend, let skips = status.skips, skips.left > 0 {
                        Button("Another hour with a skip point") { skipForHour() }
                            .disabled(busy)
                            .accessibilityIdentifier("gaming-skip-hour")
                    }
                    if status.locked && status.session == nil {
                        Button("Unlock without the review…") { overriding = true }
                            .foregroundStyle(.red)
                    }
                }
                if let skips = status.skips {
                    Section {
                        Text(skips.line).accessibilityIdentifier("gaming-skips")
                        if let reason = skips.reason {
                            Text("Coach: \(reason)").font(.caption).foregroundStyle(.secondary)
                        }
                        ForEach(skips.history.dropFirst(), id: \.week) { week in
                            LabeledContent("Week of \(week.week)", value: "\(week.used) of \(week.allowance)")
                                .font(.caption)
                        }
                    } header: {
                        Text("Skip points")
                    } footer: {
                        Text("A skip point, spent on a gaming card, buys that unlock or hour without its habits, to-do or exercise. Your coach sets how many you get each week from how you use them — ask in the chat.")
                    }
                }
            } else if let problem {
                Text(problem).foregroundStyle(.secondary)
            } else {
                ProgressView()
            }
        }
        .navigationTitle("Gaming lock")
        .task { await load() }
        .sheet(isPresented: $overriding) { overrideSheet }
    }

    private var overrideSheet: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Why now, without closing out work?", text: $reason, axis: .vertical)
                        .lineLimit(2...5)
                    Toggle("Also pause GPU inference", isOn: $pauseInference)
                    if let failure {
                        Text(failure).foregroundStyle(.red).accessibilityIdentifier("gaming-override-failure")
                    }
                } footer: {
                    Text("This counts as a missed item in today's review, and the reason is shown with it.")
                }
            }
            .navigationTitle("Unlock anyway")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Cancel") { overriding = false; failure = nil }
                }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Unlock") { submitOverride() }
                        .disabled(busy || !GamingStatus.acceptableReason(reason))
                }
            }
        }
    }

    private func load() async {
        if let fixture = GamingFixture.statusIfAsked() { status = fixture; return }
        guard let api = reminders.api else { problem = "Sign in to change the gaming lock."; return }
        do {
            status = try await api.gamingStatus()
        } catch {
            problem = "Couldn't reach your server."
        }
    }

    private func toggle(_ day: Int) {
        guard var days = status?.settings.days else { return }
        if let index = days.firstIndex(of: day) { days.remove(at: index) } else { days.append(day) }
        save(["days": days.sorted()])
    }

    private func save(_ changes: [String: Any]) {
        failure = nil
        Task {
            guard let api = reminders.api else { failure = "Sign in to change the gaming lock."; return }
            do {
                status = try await api.updateGamingSettings(changes)
            } catch {
                failure = Self.describe(error)
            }
        }
    }

    /// An hour for a to-do finished in the to-do list; the server refuses
    /// one that isn't done yet, in its own words.
    private func extend(_ choice: GamingChoice) {
        busy = true
        failure = nil
        Task {
            defer { busy = false }
            guard let api = reminders.api else { failure = "Sign in to change the gaming lock."; return }
            do {
                status = try await api.extendGaming(with: choice)
            } catch {
                failure = Self.describe(error)
            }
        }
    }

    /// An hour for a skip point instead of a to-do and the exercise.
    private func skipForHour() {
        busy = true
        failure = nil
        Task {
            defer { busy = false }
            guard let api = reminders.api else { failure = "Sign in to change the gaming lock."; return }
            do {
                status = try await api.skipForGamingHour()
            } catch {
                failure = Self.describe(error)
            }
        }
    }

    private func submitOverride() {
        busy = true
        failure = nil
        Task {
            defer { busy = false }
            guard let api = reminders.api else { failure = "Sign in to change the gaming lock."; return }
            do {
                status = try await api.overrideGamingLock(reason: reason, pauseInference: pauseInference)
                overriding = false
                reason = ""
            } catch {
                failure = Self.describe(error)
            }
        }
    }

    /// The server's refusal in its own words; anything else is the network.
    private static func describe(_ error: Error) -> String {
        if let refusal = error as? GamingLockRefusal { return refusal.message }
        if error is HTTPFailure { return error.localizedDescription }
        return "Couldn't reach your server."
    }
}

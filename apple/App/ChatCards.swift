import SwiftUI
import LunaschalCore

// MARK: Confirm cards

/// Whatever screen a card's reply belongs to: the Chat tab, or a Writing
/// discussion. Both resolve through the same route; each refreshes its own
/// transcript afterwards. Returns why it failed, or nil.
@MainActor
protocol ProposalResolver: AnyObject {
    func resolve(messageID: String, proposal: ChatProposal, accept: Bool, data: [String: JSONValue]) async -> String?
    /// Tick one of a gaming card's to-dos off (so the card can then be
    /// accepted), or back on when `done` is false.
    func finish(_ choice: GamingChoice, done: Bool) async -> String?
    /// Log `reps` of one of a gaming card's exercises (0 takes back what the
    /// card logged). Answers with the exercise as it now stands, or why not.
    func logExercise(_ item: GamingExerciseItem, reps: Int, step: Int?) async -> Result<GamingExercise, CardProblem>
}

/// Why a card action failed, as the card shows it.
struct CardProblem: Error { let message: String }

extension ProposalResolver {
    func finish(_ choice: GamingChoice, done: Bool) async -> String? { "Tick it off in the Chat tab." }
    func logExercise(_ item: GamingExerciseItem, reps: Int, step: Int?) async -> Result<GamingExercise, CardProblem> {
        .failure(CardProblem(message: "Log it in the Chat tab."))
    }
}

extension ChatModel: ProposalResolver {}

/// The delegate's confirm cards for one reply (DelegateProposals.tsx). Each is
/// editable, because its values are a model's reading of a sentence; the
/// server checks whatever is accepted the same way either way.
struct ProposalCards: View {
    let resolver: ProposalResolver
    let messageID: String
    let proposals: [ChatProposal]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            if proposals.contains(where: { $0.reconstructionDay != nil }) {
                Text("Suggested events from yesterday").font(.subheadline.bold())
            }
            if proposals.contains(where: { $0.carriedFrom != nil }) {
                Text("Carried over from yesterday — keep or dismiss").font(.subheadline.bold())
            }
            ForEach(proposals) { proposal in
                if proposal.isPending {
                    PendingCard(resolver: resolver, messageID: messageID, proposal: proposal)
                } else {
                    Text(proposal.resolvedLabel).font(.subheadline).foregroundStyle(.secondary)
                        .padding(.horizontal, 10).padding(.vertical, 6)
                        .overlay(RoundedRectangle(cornerRadius: 8).stroke(.quaternary))
                        .accessibilityIdentifier("chat-card-resolved")
                }
            }
        }
    }
}

private struct PendingCard: View {
    let resolver: ProposalResolver
    let messageID: String
    let proposal: ChatProposal
    // Seeded once from what was staged; nothing is sent until accept.
    @State private var data: [String: JSONValue] = [:]
    @State private var seeded = false
    @State private var busy = false
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(proposal.headline).font(.subheadline.bold())
            if let evidence = proposal.evidence { Text(evidence).font(.caption).foregroundStyle(.secondary) }
            if !proposal.sources.isEmpty {
                DisclosureGroup("Supporting entries") {
                    ForEach(proposal.sources, id: \.id) { Text("\($0.label) · \($0.recordedAt)").frame(maxWidth: .infinity, alignment: .leading) }
                }
                .font(.caption).foregroundStyle(.secondary)
            }
            ProposalForm(kind: proposal.kind, data: $data, reconstructed: proposal.reconstructionDay != nil)
            if proposal.isGamingCard {
                GamingCardFields(resolver: resolver, kind: proposal.kind, choices: proposal.gamingChoices,
                                 required: proposal.gamingRequired,
                                 exercise: proposal.gamingExercise, skips: proposal.gamingSkips, data: $data)
            }
            HStack {
                Spacer()
                Button(proposal.dismissLabel) { resolve(accept: false) }.disabled(busy)
                Button(busy ? "Saving…" : proposal.acceptLabel) { resolve(accept: true) }
                    .buttonStyle(.borderedProminent).disabled(busy || missingStopTime)
                    .accessibilityIdentifier("chat-card-accept")
            }
            if let error { Text(error).font(.caption).foregroundStyle(.red) }
        }
        .padding(12)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
        .onAppear { if !seeded { data = proposal.data; seeded = true } }
    }

    /// The unlock and start cards cannot be accepted until a stop time is picked.
    private var missingStopTime: Bool {
        ["unlock_gaming", "start_gaming"].contains(proposal.kind) && (data["stopAt"]?.string ?? "").isEmpty
    }

    private func resolve(accept: Bool) {
        busy = true
        Task {
            // A card that failed validation stays open with the edits intact.
            error = await resolver.resolve(messageID: messageID, proposal: proposal, accept: accept, data: data)
            busy = false
        }
    }
}

private struct ProposalForm: View {
    let kind: String
    @Binding var data: [String: JSONValue]
    let reconstructed: Bool

    var body: some View {
        switch kind {
        case "calendar": calendar
        case "calorie":
            field("Description", "description")
            numberField("Calories", "calories")
        case "food":
            field("Dish", "dish")
            field("Place", "place")
            numberField("Calories", "calories")
            numberField("Rating (1–5)", "rating")
            TextField("What you said about it", text: text("notes"), axis: .vertical).lineLimit(2...4)
                .textFieldStyle(.roundedBorder)
            // Neither is editable: both come off the message when it's accepted.
            Text("Your photo and exactly what you said are saved with it.").font(.caption).foregroundStyle(.secondary)
        case "recipe":
            field("Title", "title")
            TextField("Content", text: text("content"), axis: .vertical).lineLimit(4...12).textFieldStyle(.roundedBorder)
            TextField("Tags (comma, separated)", text: tags).textFieldStyle(.roundedBorder).font(.caption)
        case "recipe_link":
            Text("\(data["dish"]?.text ?? "") → \(data["recipeTitle"]?.text ?? "")").font(.subheadline.weight(.medium))
        case "habit":
            // A habit the morning briefing suggests, with an if-then cue.
            field("Habit", "title")
            field("Cue", "cue")
            if let why = data["why"]?.string, !why.isEmpty {
                Text(why).font(.caption).foregroundStyle(.secondary)
            }
        case "habit_plan":
            // An if-then plan for an obstacle that keeps coming back; it becomes the habit's cue.
            if let obstacle = data["obstacle"]?.string, !obstacle.isEmpty {
                Text("Keeps getting in the way: \(obstacle)").font(.caption).foregroundStyle(.secondary)
            }
            TextField("Cue", text: text("cue"), axis: .vertical).lineLimit(1...3).textFieldStyle(.roundedBorder)
        case "unlock_gaming":
            // The end of the workday: today's provisional review, then games.
            let rating = data["rating"]?.int.map { max(1, min(5, $0)) }
            Text(rating.map { "Today so far: \(String(repeating: "★", count: $0))\(String(repeating: "☆", count: 5 - $0))" }
                 ?? "Nothing tracked today")
                .font(.subheadline.weight(.medium))
            let open = (data["open"]?.array ?? []).compactMap(\.string)
            if !open.isEmpty {
                Text("Still open: \(open.joined(separator: ", "))").font(.caption).foregroundStyle(.secondary)
            }
            if let end = data["workEnd"]?.string {
                Text("Work was down to end at \(end).").font(.caption).foregroundStyle(.secondary)
            }
            Toggle("Also pause GPU inference", isOn: Binding(get: { data["pauseInference"]?.bool ?? true },
                                                             set: { data["pauseInference"] = .bool($0) }))
                .font(.caption)
        case "todo":
            // Yesterday's unfinished bar item, carried over by the morning
            // briefing, or something heard in a journal entry.
            field("Title", "title")
            if let notes = data["notes"]?.string, !notes.isEmpty {
                Text(notes).font(.caption).foregroundStyle(.secondary)
            }
            if let reason = data["reason"]?.string, !reason.isEmpty {
                Text(reason).font(.caption).foregroundStyle(.secondary)
            }
        case "todo_review":
            // Skipped day after day in the bar: keep it (the quiet button), or one of these.
            Text(data["title"]?.string ?? "").font(.subheadline)
            Text("Left undone \(data["streak"]?.int ?? 0) days running.").font(.caption).foregroundStyle(.secondary)
            ForEach(ChatProposal.todoReviewChoices, id: \.value) { choice in
                let chosen = (data["choice"]?.string ?? "drop") == choice.value
                Button { data["choice"] = .string(choice.value) } label: {
                    Label(choice.label, systemImage: chosen ? "largecircle.fill.circle" : "circle")
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .buttonStyle(.borderless)
                .accessibilityAddTraits(chosen ? .isSelected : [])
            }
        case "flashcards":
            field("Topic", "topic")
            Text("I'll generate atomic cards and queue them for your approval in the Learning tab.")
                .font(.caption).foregroundStyle(.secondary)
        case "writing_note":
            field("Title", "title")
            Picker("Type", selection: Binding(get: { data["docType"]?.string ?? "note" },
                                              set: { data["docType"] = .string($0) })) {
                ForEach(WritingDocType.all, id: \.id) { Text($0.label).tag($0.id) }
            }
            .pickerStyle(.segmented)
            TextField("Content", text: text("content"), axis: .vertical).lineLimit(3...12).textFieldStyle(.roundedBorder)
                .accessibilityLabel("Content")
        case "writing_note_update":
            let replace = data["mode"]?.string == "replace"
            let reason = data["reason"]?.text ?? ""
            Text("\(replace ? "Replaces the whole of" : "Adds to the end of") “\(data["title"]?.text ?? "")”"
                 + (reason.isEmpty ? "" : " — \(reason)"))
                .font(.caption).foregroundStyle(.secondary)
            TextField("Content", text: text("content"), axis: .vertical).lineLimit(3...12).textFieldStyle(.roundedBorder)
                .accessibilityLabel("Content")
            Toggle("Replace the note instead of adding to it", isOn: Binding(
                get: { replace }, set: { data["mode"] = .string($0 ? "replace" : "append") }))
                .font(.caption)
        case "screenshot_titles": screenshotTitles
        case "writing_chapter_update":
            let replace = data["mode"]?.string == "replace_passage"
            let reason = data["reason"]?.text ?? ""
            Text("\(replace ? "Replaces a passage of" : "Adds to the end of") “\(data["title"]?.text ?? "")”"
                 + (reason.isEmpty ? "" : " — \(reason)"))
                .font(.caption).foregroundStyle(.secondary)
            if replace {
                Text(data["find"]?.text ?? "").font(.caption).foregroundStyle(.secondary).strikethrough()
                    .padding(.leading, 8)
                    .accessibilityLabel("Replaces: \(data["find"]?.text ?? "")")
            }
            TextField("Content", text: text("content"), axis: .vertical).lineLimit(3...12).textFieldStyle(.roundedBorder)
                .accessibilityLabel("Content")
        default:
            EmptyView()
        }
    }

    /// One name per run, each under when it was taken. A run can be taken off
    /// the card; the last one can't, since Dismiss already says "none of these".
    @ViewBuilder private var screenshotTitles: some View {
        let items = data["items"]?.array ?? []
        ForEach(items.indices, id: \.self) { index in
            let item = items[index].object ?? [:]
            VStack(alignment: .leading, spacing: 4) {
                Text(ChatProposal.screenshotRunLabel(item)).font(.caption).foregroundStyle(.secondary)
                HStack {
                    TextField("Name", text: screenshotTitle(index)).textFieldStyle(.roundedBorder)
                        .accessibilityLabel("Name for \(ChatProposal.screenshotRunLabel(item))")
                    if items.count > 1 {
                        Button { removeScreenshotRun(index) } label: { Image(systemName: "minus.circle") }
                            .buttonStyle(.borderless).foregroundStyle(.secondary)
                            .accessibilityLabel("Leave out \(ChatProposal.screenshotRunLabel(item))")
                    }
                }
            }
        }
    }

    private func screenshotTitle(_ index: Int) -> Binding<String> {
        Binding(get: {
            let items = data["items"]?.array ?? []
            return items.indices.contains(index) ? items[index]["title"]?.text ?? "" : ""
        }, set: { value in
            var items = data["items"]?.array ?? []
            guard items.indices.contains(index), var item = items[index].object else { return }
            item["title"] = .string(value)
            items[index] = .object(item)
            data["items"] = .array(items)
        })
    }

    private func removeScreenshotRun(_ index: Int) {
        var items = data["items"]?.array ?? []
        guard items.indices.contains(index) else { return }
        items.remove(at: index)
        data["items"] = .array(items)
    }

    @ViewBuilder private var calendar: some View {
        let allDay = data["allDay"]?.bool == true
        field("Title", "title")
        TextField("More information…", text: text("description")).textFieldStyle(.roundedBorder).font(.caption)
        if data["location"] != nil { field("Location", "location") }
        DatePicker("Date", selection: date("date"), displayedComponents: .date)
        // All day is the whole day, not merely untimed, so it clears the clocks.
        if !reconstructed {
            Toggle("All day", isOn: Binding(get: { allDay }, set: { on in
                data["allDay"] = .bool(on)
                if on { data["time"] = .null; data["endTime"] = .null }
            }))
        }
        if !allDay {
            TimeField(label: "From", value: clock("time"))
            TimeField(label: "To", value: clock("endTime"))
        }
        TextField("Tags (comma, separated)", text: tags).textFieldStyle(.roundedBorder).font(.caption)
        // The calendar's six colour categories, ticked by hand: a suggested
        // event has no description yet for the classifier to read.
        ScrollView(.horizontal, showsIndicators: false) {
            HStack {
                ForEach(EventCategories.all, id: \.id) { category in
                    let on = categories.contains(category.id)
                    Button(category.label) {
                        let next = on ? categories.filter { $0 != category.id } : categories + [category.id]
                        data["categoryTags"] = .array(next.map(JSONValue.string))
                    }
                    .buttonStyle(.bordered).tint(on ? .accentColor : .secondary).font(.caption)
                    .accessibilityAddTraits(on ? .isSelected : [])
                }
            }
        }
    }

    private var categories: [String] { data["categoryTags"]?.array?.compactMap(\.string) ?? [] }

    private func field(_ label: String, _ key: String) -> some View {
        TextField(label, text: text(key)).textFieldStyle(.roundedBorder).accessibilityLabel(label)
    }

    private func numberField(_ label: String, _ key: String) -> some View {
        LabeledContent(label) {
            TextField("—", text: Binding(get: { data[key]?.text ?? "" }, set: { value in
                data[key] = Double(value.trimmingCharacters(in: .whitespaces)).map(JSONValue.number) ?? .null
            }))
            .keyboardType(.numberPad).multilineTextAlignment(.trailing).frame(maxWidth: 100)
            .accessibilityLabel(label)
        }
    }

    private func text(_ key: String) -> Binding<String> {
        Binding(get: { data[key]?.text ?? "" }, set: { data[key] = .string($0) })
    }

    private var tags: Binding<String> {
        Binding(get: { (data["tags"]?.array ?? []).compactMap(\.string).joined(separator: ", ") }, set: { value in
            data["tags"] = .array(value.split(separator: ",").map { $0.trimmingCharacters(in: .whitespaces) }
                .filter { !$0.isEmpty }.map(JSONValue.string))
        })
    }

    private static let dayFormat: DateFormatter = {
        let format = DateFormatter()
        format.calendar = Calendar(identifier: .gregorian)
        format.locale = Locale(identifier: "en_US_POSIX")
        format.dateFormat = "yyyy-MM-dd"
        return format
    }()

    private func date(_ key: String) -> Binding<Date> {
        Binding(get: { data[key]?.string.flatMap(Self.dayFormat.date(from:)) ?? Date() },
                set: { data[key] = .string(Self.dayFormat.string(from: $0)) })
    }

    /// "HH:mm", or nil when no time is set.
    private func clock(_ key: String) -> Binding<String?> {
        Binding(get: { data[key]?.string.flatMap { $0.isEmpty ? nil : $0 } },
                set: { data[key] = $0.map(JSONValue.string) ?? .null })
    }
}

/// What a gaming card costs: when play stops (unlock and start), and one of
/// the listed to-dos finished (unlock and extend), each with a button that
/// ticks it off right here. The server checks the to-do again on accept.
private struct GamingCardFields: View {
    let resolver: ProposalResolver
    let kind: String
    let choices: [GamingChoice]
    /// Habits the user marked as required before gaming, still open when the
    /// card was staged: every one must be ticked before it unlocks.
    var required: [GamingChoice] = []
    /// The exercise this step costs, counted from the workout log; the server
    /// redraws it on every read, so the card shows reps as they are logged.
    var exercise: GamingExercise?
    /// The week's skip points; one spent here buys the step without the rest.
    var skips: GamingCardSkips?
    @Binding var data: [String: JSONValue]
    /// To-dos ticked (true) or unticked (false) here since the card was drawn.
    @State private var toggled: [String: Bool] = [:]
    @State private var working: String?
    @State private var problem: String?
    /// The exercise as the last log answered it, until the chat redraws the card.
    @State private var logged: GamingExercise?
    @State private var repsText: [String: String] = [:]
    @FocusState private var focused: String?

    private var shownExercise: GamingExercise? { logged ?? exercise }

    var body: some View {
        if kind != "extend_gaming" {
            TimeField(label: "Stop playing at", value: Binding(
                get: { data["stopAt"]?.string.flatMap { $0.isEmpty ? nil : $0 } },
                set: { data["stopAt"] = $0.map(JSONValue.string) ?? .null }), suggested: "23:00")
            .accessibilityIdentifier("gaming-stop-time")
            Text(kind == "start_gaming" ? "Two hours of play; more hours cost a to-do each."
                 : "Two hours of play, then an hour per to-do.")
                .font(.caption).foregroundStyle(.secondary)
        }
        if let skips {
            Toggle(isOn: Binding(get: { skipping }, set: { data["skip"] = $0 ? .bool(true) : nil })) {
                VStack(alignment: .leading, spacing: 2) {
                    Text("Use a skip point")
                    Text(skips.line).font(.caption).foregroundStyle(.secondary)
                }
            }
            .disabled(!skips.canSkip && !skipping)
            .accessibilityIdentifier("gaming-skip")
            if skipping {
                Text("Skips the habits, the to-do and the exercise for this step. If they're already done, no point is spent.")
                    .font(.caption).foregroundStyle(.secondary)
                    .accessibilityIdentifier("gaming-skip-note")
            }
        }
        if !skipping { requirements }
        if let problem { Text(problem).font(.caption).foregroundStyle(.red) }
    }

    private var skipping: Bool { data["skip"]?.bool == true }

    /// What the step costs when no skip point is spent.
    @ViewBuilder private var requirements: some View {
        if !required.isEmpty && kind != "extend_gaming" {
            Text("Do these habits before gaming:").font(.caption.weight(.medium))
            ForEach(required) { tick($0, id: "gaming-required") }
        }
        if !choices.isEmpty {
            Text(kind == "extend_gaming" ? "Finish one of these for another hour:" : "Finish one of these first:")
                .font(.caption.weight(.medium))
            ForEach(choices) { tick($0, id: "gaming-choice") }
        }
        if let exercise = shownExercise {
            Text(exercise.met ? "Exercise done:" : "Do this exercise — tick it, or type the reps you did:")
                .font(.caption.weight(.medium))
                // Once the chat redraws the card, its copy is the newer one.
                .onChange(of: self.exercise) { _, _ in logged = nil }
            ForEach(exercise.items) { item in exerciseRow(item, step: exercise.step) }
        }
    }

    /// One exercise: a box that logs the target as asked (or takes back what
    /// the card logged), a reps field for what was really done (80% of the
    /// target counts, more is better), and how to do it while it is owed.
    private func exerciseRow(_ item: GamingExerciseItem, step: Int) -> some View {
        let field = repsText[item.name] ?? item.repsFieldText
        let typed = GamingExerciseItem.reps(from: field)
        // The tap matches the box: an open box ticks (logging only what is
        // missing), a ticked one takes back what the card logged, and one
        // ticked by the workout log alone does nothing.
        let boxReps = item.boxReps
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 8) {
                Button {
                    if let boxReps { Task { await log(item, reps: boxReps, step: step) } }
                } label: {
                    Label(item.line, systemImage: item.met ? "checkmark.circle.fill" : "circle")
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                .buttonStyle(.borderless)
                .disabled(working != nil || boxReps == nil)
                .foregroundStyle(item.met ? .secondary : .primary)
                .accessibilityIdentifier("gaming-exercise")
                .accessibilityLabel("\(item.line), \(item.met ? "done" : "not done")")
                .accessibilityHint(boxReps == nil ? "" : item.met ? "Takes back the reps this card logged"
                                   : "Logs \(item.tickReps - (item.logged ?? 0)) more reps")
                TextField("reps", text: Binding(get: { field }, set: { repsText[item.name] = $0 }))
                    .keyboardType(.numberPad)
                    .multilineTextAlignment(.trailing)
                    .frame(width: 56)
                    .textFieldStyle(.roundedBorder)
                    .focused($focused, equals: item.name)
                    .accessibilityLabel("Reps of \(item.label)")
                    .accessibilityIdentifier("gaming-exercise-reps")
                if let typed, field != item.repsFieldText {
                    Button("Log") { Task { await log(item, reps: typed, step: step) } }
                        .buttonStyle(.bordered).controlSize(.small)
                        .disabled(working != nil)
                        .accessibilityIdentifier("gaming-exercise-log")
                }
            }
            if let typed, field != item.repsFieldText, typed > 0 {
                Text(GamingExerciseItem.hint(reps: typed, target: item.target, needed: item.repsNeeded))
                    .font(.caption2).foregroundStyle(typed >= item.repsNeeded ? Color.secondary : Color.orange)
            }
            if let guide = item.guide, !item.met { ExerciseHowTo(guide: guide) }
        }
    }

    private func log(_ item: GamingExerciseItem, reps: Int, step: Int) async {
        working = item.name
        focused = nil
        switch await resolver.logExercise(item, reps: reps, step: step) {
        case .success(let exercise):
            logged = exercise
            repsText[item.name] = nil
            problem = nil
        case .failure(let failure):
            problem = failure.message
        }
        working = nil
    }

    private func tick(_ choice: GamingChoice, id: String) -> some View {
        let done = toggled[choice.id] ?? choice.isDone
        return Button {
            Task { await finish(choice, done: !done) }
        } label: {
            Label(choice.label, systemImage: done ? "checkmark.circle.fill" : "circle")
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .buttonStyle(.borderless)
        .disabled(working != nil)
        .foregroundStyle(done ? .secondary : .primary)
        .accessibilityIdentifier(id)
        .accessibilityHint(done ? "Marks it not done" : "Marks it done")
    }

    private func finish(_ choice: GamingChoice, done: Bool) async {
        working = choice.id
        problem = await resolver.finish(choice, done: done)
        if problem == nil { toggled[choice.id] = done }
        working = nil
    }
}

/// An optional "HH:mm" time: a wheel when set, an Add button when not.
private struct TimeField: View {
    let label: String
    @Binding var value: String?
    /// What Add time starts from.
    var suggested = "09:00"

    private static let format: DateFormatter = {
        let format = DateFormatter()
        format.locale = Locale(identifier: "en_US_POSIX")
        format.dateFormat = "HH:mm"
        return format
    }()

    var body: some View {
        if let value, let time = Self.format.date(from: String(value.prefix(5))) {
            HStack {
                DatePicker(label, selection: Binding(get: { time }, set: { self.value = Self.format.string(from: $0) }),
                           displayedComponents: .hourAndMinute)
                Button { self.value = nil } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.borderless).foregroundStyle(.secondary).accessibilityLabel("Clear \(label)")
            }
        } else {
            LabeledContent(label) {
                Button("Add time") { self.value = suggested }.buttonStyle(.borderless)
            }
        }
    }
}

// MARK: Today's to-dos

/// The bar above the composer: today's to-dos the assistant or the morning
/// briefing wrote, to tick, rename, dismiss or send to the permanent list.
struct ChatTodoBar: View {
    @ObservedObject var chat: ChatModel
    @State private var expanded = false
    @State private var promoting: ChatTodo?

    var body: some View {
        VStack(spacing: 0) {
            Divider()
            Button { withAnimation { expanded.toggle() } } label: {
                HStack {
                    Text(ChatTodo.summary(chat.todos))
                    Spacer()
                    Image(systemName: "chevron.down").rotationEffect(.degrees(expanded ? 180 : 0))
                }
                .font(.subheadline).foregroundStyle(.secondary)
                .padding(.horizontal).padding(.vertical, 8)
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityIdentifier("chat-todos")
            if let problem = chat.todoProblem {
                Text(problem).font(.caption).foregroundStyle(.secondary)
                    .padding(.horizontal)
            }
            if expanded {
                ScrollView {
                    VStack(spacing: 6) {
                        if chat.todos.isEmpty {
                            Text("Nothing added yet today.").font(.caption).foregroundStyle(.secondary)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                        ForEach(chat.todos) { todo in
                            TodoRow(chat: chat, todo: todo) { promoting = todo }
                        }
                    }
                    .padding(.horizontal).padding(.bottom, 8)
                }
                .frame(maxHeight: 220)
            }
        }
        .background(.bar)
        .onChange(of: chat.todos.map(\.id)) { old, new in
            if !Set(new).subtracting(old).isEmpty { expanded = true }
        }
        .sheet(item: $promoting) { todo in PromoteTodo(chat: chat, todo: todo) }
    }
}

private struct TodoRow: View {
    @ObservedObject var chat: ChatModel
    let todo: ChatTodo
    let promote: () -> Void
    @State private var title = ""
    @State private var open = false
    @FocusState private var editing: Bool

    var body: some View {
        HStack(spacing: 10) {
            Button { Task { await chat.toggle(todo) } } label: {
                Image(systemName: todo.done ? "checkmark.square.fill" : "square").font(.title3)
            }
            .buttonStyle(.borderless)
            .accessibilityLabel(todo.done ? "Mark not done" : "Mark done")
            VStack(alignment: .leading, spacing: 2) {
                // A row with more to read shows its title as text until it is
                // opened, so a tap anywhere on it expands rather than starting
                // an edit; open, the title is the editable field. A short row
                // with nothing more keeps the field, so a tap still renames.
                if todo.hasMoreToShow && !open {
                    Text(todo.title).lineLimit(2).multilineTextAlignment(.leading)
                        .strikethrough(todo.done)
                        .foregroundStyle(todo.done ? Color.secondary : (todo.authoredTitle?.fieldColor ?? .primary))
                } else {
                    TextField("Title", text: $title, axis: .vertical)
                        .focused($editing)
                        .strikethrough(todo.done)
                        .foregroundStyle(todo.done ? Color.secondary : (todo.authoredTitle?.fieldColor ?? .primary))
                        .submitLabel(.done)
                        .onSubmit { Task { await chat.rename(todo, to: title) } }
                        .onChange(of: editing) { _, now in if !now { Task { await chat.rename(todo, to: title) } } }
                        // A vertical field takes Return as a new line; a title is one line.
                        .onChange(of: title) { _, value in
                            if value.contains("\n") {
                                title = value.replacingOccurrences(of: "\n", with: " ").trimmingCharacters(in: .whitespaces)
                                editing = false
                            }
                        }
                }
                if let notes = todo.notes, !notes.isEmpty {
                    Text(notes).font(.caption).foregroundStyle(.secondary).lineLimit(open ? nil : 1)
                }
                if !todo.why.isEmpty {
                    Text(todo.why).font(.caption).foregroundStyle(.secondary).lineLimit(open ? nil : 1)
                        .accessibilityIdentifier("chat-todo-why")
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
            .onTapGesture {
                guard todo.hasMoreToShow else { return }
                // Folding removes the title field, and its save on losing focus
                // with it, so a title being edited is saved here.
                if open { Task { await chat.rename(todo, to: title) } }
                withAnimation { open.toggle() }
            }
            .accessibilityAddTraits(todo.hasMoreToShow ? .isButton : [])
            .accessibilityHint(todo.hasMoreToShow ? (open ? "Collapses the to-do" : "Shows the whole to-do") : "")
            // A row tied to a to-do or habit already is one; sending it would
            // make a second copy.
            if !todo.isLinked {
                Button("→ Permanent", action: promote).font(.caption2).buttonStyle(.bordered)
            }
            Button { Task { await chat.dismiss(todo) } } label: { Image(systemName: "xmark") }
                .buttonStyle(.borderless).foregroundStyle(.secondary).accessibilityLabel("Dismiss")
        }
        .padding(8)
        .background(Color(.secondarySystemBackground).opacity(todo.done ? 0.5 : 1), in: RoundedRectangle(cornerRadius: 10))
        .onAppear { title = todo.title }
        .onChange(of: todo.title) { _, value in title = value }
    }
}

/// "Save and send to permanent": the permanent list's fields, then the chat
/// to-do is replaced by a real one.
private struct PromoteTodo: View {
    @ObservedObject var chat: ChatModel
    let todo: ChatTodo
    @Environment(\.dismiss) private var dismiss
    @State private var title = ""
    @State private var notes = ""
    @State private var hasDue = false
    @State private var due = Date()
    @State private var priority = 3
    @State private var list = "todo"
    @State private var repeats = false
    @State private var every = 1
    @State private var unit = "week"
    @State private var saving = false

    var body: some View {
        NavigationStack {
            Form {
                TextField("Title…", text: $title)
                TextField("More information…", text: $notes, axis: .vertical)
                Toggle("Due date", isOn: $hasDue)
                if hasDue { DatePicker("Due", selection: $due, displayedComponents: .date) }
                Picker("List", selection: $list) {
                    Text("To-do").tag("todo")
                    Text("Archive").tag("archive")
                }
                Toggle("Repeats", isOn: $repeats)
                if repeats {
                    Stepper("Every \(every)", value: $every, in: 1...365)
                    Picker("Unit", selection: $unit) {
                        Text("days").tag("day"); Text("weeks").tag("week"); Text("months").tag("month")
                    }
                    .pickerStyle(.segmented)
                }
                Picker("Priority", selection: $priority) {
                    ForEach(1...5, id: \.self) { Text("\($0) — \(ChatTodo.priorities[$0] ?? "")").tag($0) }
                }
            }
            .navigationTitle("Send to permanent")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button(saving ? "Saving…" : "Save") {
                        saving = true
                        Task {
                            let trimmedNotes = notes.trimmingCharacters(in: .whitespacesAndNewlines)
                            let done = await chat.promote(todo, TodoPromotion(
                                title: title.trimmingCharacters(in: .whitespacesAndNewlines),
                                notes: trimmedNotes.isEmpty ? nil : trimmedNotes,
                                due: hasDue ? TodoPromotion.dueSeconds(due) : nil, priority: priority, list: list,
                                repeatInterval: repeats ? every : nil, repeatUnit: repeats ? unit : nil))
                            saving = false
                            if done { dismiss() }
                        }
                    }
                    .disabled(saving || title.trimmingCharacters(in: .whitespaces).isEmpty)
                }
            }
            .onAppear {
                title = todo.title
                notes = todo.notes ?? ""
                priority = todo.priority
                if let iso = todo.due, let date = ISO8601DateFormatter().date(from: iso) { hasDue = true; due = date }
            }
        }
    }
}

// MARK: Coach

/// Yesterday, item by item, under the briefing's review line. "Explain" starts
/// a message naming what was missed; the agent records the reason and the
/// review and streaks are re-scored.
struct ReviewCard: View {
    let review: DayReview
    let explain: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("Yesterday").font(.subheadline.bold())
                if !review.stars.isEmpty { Text(review.stars).foregroundStyle(.orange) }
                Spacer()
                Text(review.tally).font(.caption).foregroundStyle(.secondary)
            }
            ForEach(review.items, id: \.identity) { item in
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Image(systemName: Self.symbol(item)).foregroundStyle(Self.tint(item))
                        .accessibilityLabel(item.status)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(item.title).font(.subheadline)
                        if let excuse = item.excuse {
                            Text(excuse).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                }
            }
            if let reason = review.overrideReason, review.rating != review.computedRating {
                Text("Adjusted from \(review.computedRating ?? 0)★: \(reason)").font(.caption).foregroundStyle(.secondary)
            }
            if review.items.contains(where: { $0.done == false && !$0.excused }) {
                Button("Explain", systemImage: "text.bubble", action: explain)
                    .font(.subheadline)
                    .accessibilityIdentifier("review-explain")
            }
        }
        .padding(12)
        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 12))
        .accessibilityIdentifier("review-card")
    }

    static func symbol(_ item: DayReview.Item) -> String {
        switch item.status {
        case "done": return "checkmark.circle.fill"
        case "excused": return "moon.circle"
        case "unknown": return "questionmark.circle"
        default: return "xmark.circle"
        }
    }

    static func tint(_ item: DayReview.Item) -> Color {
        switch item.status {
        case "done": return .green
        case "missed": return .red
        default: return .secondary
        }
    }
}

/// The evening check-in and a goal period closing: a nudge to answer, and
/// for a rollover a way to the Todo tab to set the next goals.
struct CoachCard: View {
    let message: CoachMessage
    let reply: (String) -> Void
    @Environment(\.openURL) private var openURL

    var body: some View {
        switch message {
        case let .checkin(_, open):
            if !open.isEmpty {
                Button("Tell me about today", systemImage: "text.bubble") {
                    reply("About today — \(open.map(\.title).joined(separator: ", ")): ")
                }
                .font(.subheadline)
                .accessibilityIdentifier("coach-checkin-reply")
            }
        case let .rollover(_, horizons, _):
            if !horizons.isEmpty {
                Button("Set \(horizons.map { "this \($0.rawValue)'s" }.joined(separator: " and ")) goals",
                       systemImage: "scope") {
                    openURL(TodoWidgetFiles.openURL)
                }
                .font(.subheadline)
                .accessibilityIdentifier("coach-set-goals")
            }
        }
    }
}

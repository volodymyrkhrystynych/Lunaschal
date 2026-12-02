import LunaschalCore
import SwiftUI
#if canImport(UIKit)
import UIKit
#endif

// The Chaos Gacha and the Celestial Grimoire on the phone. Every roll is the
// server's (backend/writing/rolls.py), so these read and ask over the network
// the way canon does; the fixture stands in for the server in UI tests.

extension WritingModel {
    func project(_ id: String) -> WritingProject? { projects.first { $0.id == id } }

    func loadGacha(project id: String) async {
        if let fixture {
            if gacha[id] == nil { gacha[id] = fixture.gachaState(id) }
            return
        }
        guard let api = api() else { return report(needing: "The Chaos Gacha") }
        do { gacha[id] = try await api.writingGacha(projectID: id) } catch { report(error) }
    }

    func loadGrimoire(project id: String) async {
        if let fixture {
            if grimoire[id] == nil { grimoire[id] = fixture.grimoireState(id) }
            return
        }
        guard let api = api() else { return report(needing: "The Celestial Grimoire") }
        do { grimoire[id] = try await api.writingGrimoire(projectID: id) } catch { report(error) }
    }

    @discardableResult
    func rollGacha(project id: String, tier: String, category: String) async -> WritingRoll? {
        if fixture != nil {
            var state = gacha[id] ?? GachaState()
            let template = WritingFixture.gachaPool[state.kept.count % WritingFixture.gachaPool.count]
            let roll = WritingRoll(id: ULID.make(), system: "gacha", category: template.category,
                                   requestedCategory: category, tier: tier, name: template.name,
                                   rarity: template.rarity, rarityName: template.rarityName,
                                   colour: template.colour, description: template.description)
            state.kept.insert(roll, at: 0)
            gacha[id] = state
            return roll
        }
        guard let api = api() else { report(needing: "Rolling"); return nil }
        do {
            let roll = try await api.rollWritingGacha(projectID: id, tier: tier, category: category)
            problem = nil
            await loadGacha(project: id)
            return roll
        } catch { report(error); return nil }
    }

    @discardableResult
    func rollGrimoire(project id: String, domain: String?) async -> WritingRoll? {
        if fixture != nil {
            guard var state = grimoire[id] else { return nil }
            let held = Set(state.kept.compactMap(\.entryId))
            guard let entry = state.entries.first(where: {
                !held.contains($0.id) && $0.cost <= state.points.available
                    && (domain == nil || domain == "" || $0.domain == domain)
            }) else { problem = "Not enough points for anything there"; return nil }
            let roll = WritingRoll(id: ULID.make(), system: "grimoire", category: entry.domain,
                                   requestedCategory: domain, name: entry.name, cost: entry.cost,
                                   description: entry.description, entryId: entry.id)
            state.kept.insert(roll, at: 0)
            state.points.spent += entry.cost
            state.points.available -= entry.cost
            grimoire[id] = state
            return roll
        }
        guard let api = api() else { report(needing: "Rolling"); return nil }
        do {
            let roll = try await api.rollWritingGrimoire(projectID: id, domain: domain)
            problem = nil
            await loadGrimoire(project: id)
            return roll
        } catch { report(error); return nil }
    }

    func reroll(project id: String, _ roll: WritingRoll) async {
        if fixture != nil {
            if roll.system == "gacha", var state = gacha[id], let i = state.kept.firstIndex(of: roll) {
                state.kept.remove(at: i)
                state.rerolled.insert(roll, at: 0)
                gacha[id] = state
                await rollGacha(project: id, tier: roll.tier ?? "gold", category: roll.requestedCategory ?? roll.category)
            } else if var state = grimoire[id], let i = state.kept.firstIndex(of: roll) {
                state.kept.remove(at: i)
                state.rerolled.insert(roll, at: 0)
                state.points.spent -= roll.cost ?? 0
                state.points.available += roll.cost ?? 0
                grimoire[id] = state
                await rollGrimoire(project: id, domain: roll.requestedCategory)
            }
            return
        }
        guard let api = api() else { return report(needing: "Rerolling") }
        do {
            _ = try await api.rerollWriting(projectID: id, rollID: roll.id)
            problem = nil
        } catch { report(error) }
        if roll.system == "gacha" { await loadGacha(project: id) } else { await loadGrimoire(project: id) }
    }

    func note(project id: String, _ roll: WritingRoll, _ note: String) async {
        func apply(_ rolls: inout [WritingRoll]) {
            if let i = rolls.firstIndex(where: { $0.id == roll.id }) { rolls[i].note = note }
        }
        if roll.system == "gacha" { apply(&gacha[id, default: GachaState()].kept) }
        else { apply(&grimoire[id, default: GrimoireState()].kept) }
        guard fixture == nil else { return }
        guard let api = api() else { return report(needing: "Saving a note") }
        do { try await api.noteWritingRoll(projectID: id, rollID: roll.id, note: note) } catch { report(error) }
    }

    func saveGrimoireEntry(project id: String, _ entry: GrimoireEntry, isNew: Bool) async {
        if fixture != nil {
            var state = grimoire[id] ?? GrimoireState()
            if let i = state.entries.firstIndex(where: { $0.id == entry.id }) { state.entries[i] = entry }
            else { state.entries.append(entry) }
            grimoire[id] = state
            return
        }
        guard let api = api() else { return report(needing: "Changing the Grimoire") }
        do {
            if isNew {
                _ = try await api.createGrimoireEntry(projectID: id, name: entry.name, domain: entry.domain,
                                                      cost: entry.cost, description: entry.description)
            } else {
                try await api.updateGrimoireEntry(projectID: id, entry)
            }
            await loadGrimoire(project: id)
        } catch { report(error) }
    }

    func deleteGrimoireEntry(project id: String, _ entry: GrimoireEntry) async {
        if fixture != nil {
            grimoire[id]?.entries.removeAll { $0.id == entry.id }
            return
        }
        guard let api = api() else { return report(needing: "Changing the Grimoire") }
        do {
            try await api.deleteGrimoireEntry(projectID: id, entryID: entry.id)
            await loadGrimoire(project: id)
        } catch { report(error) }
    }

    /// Turns the systems on or off and tunes them; the book list carries the
    /// flags, so it is what decides which sections a book shows.
    func setRollSettings(_ project: WritingProject, _ settings: WritingRollSettings) async {
        var updated = project
        if let v = settings.gachaEnabled { updated.gachaEnabled = v }
        if let v = settings.gachaFilters { updated.gachaFilters = v }
        if let v = settings.grimoireEnabled { updated.grimoireEnabled = v }
        if let v = settings.grimoirePointsPer1000 { updated.grimoirePointsPer1000 = v }
        if let v = settings.grimoireBonusPoints { updated.grimoireBonusPoints = v }
        if fixture != nil {
            try? store.saveProjects(store.projects().map { $0.id == project.id ? updated : $0 })
            await loadProjects()
            return
        }
        guard let api = api() else { return report(needing: "Changing a book") }
        do {
            try await api.setWritingRollSettings(projectID: project.id, settings)
            try? store.saveProjects(store.projects().map { $0.id == project.id ? updated : $0 })
            await loadProjects()
            gacha[project.id] = nil
            grimoire[project.id] = nil
        } catch { report(error) }
    }
}

extension Color {
    /// A roll's "#rrggbb", or the given fallback.
    init(rollHex hex: String?, fallback: Color = .primary) {
        if let rgb = WritingRolls.rgb(hex) { self = Color(red: rgb.red, green: rgb.green, blue: rgb.blue) }
        else { self = fallback }
    }
}

/// One rolled thing: name in its rarity colour, what it does, the author's
/// note. Swipe to reroll; long-press to copy.
private struct WritingRollRow: View {
    @ObservedObject var writing: WritingModel
    let project: String
    let roll: WritingRoll
    var active = true
    @State private var editingNote = false
    @State private var noteText = ""

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline) {
                Text(roll.name).font(.headline).foregroundStyle(Color(rollHex: roll.colour))
                Spacer()
                Text(roll.headline).font(.caption).foregroundStyle(.secondary)
            }
            Text(roll.description).font(.subheadline)
            if !roll.note.isEmpty {
                Text(roll.note).font(.caption).foregroundStyle(.secondary).italic()
            }
        }
        .opacity(active ? 1 : 0.55)
        .accessibilityIdentifier(active ? "writing-roll" : "writing-roll-rerolled")
        .contextMenu {
            Button { copy() } label: { Label("Copy", systemImage: "doc.on.doc") }
            if active {
                Button { noteText = roll.note; editingNote = true } label: {
                    Label("Note", systemImage: "square.and.pencil")
                }
            }
        }
        .swipeActions {
            if active {
                Button("Reroll") { Task { await writing.reroll(project: project, roll) } }
                    .tint(.purple)
                    .accessibilityIdentifier("writing-reroll")
                Button("Note") { noteText = roll.note; editingNote = true }.tint(.blue)
            }
        }
        .alert("Note", isPresented: $editingNote) {
            TextField("Where it shows up in the story", text: $noteText)
            Button("Save") { Task { await writing.note(project: project, roll, noteText) } }
            Button("Cancel", role: .cancel) {}
        }
    }

    private func copy() {
        #if canImport(UIKit)
        UIPasteboard.general.string = roll.copyText
        #endif
    }
}

@ViewBuilder
private func rolledRows(_ writing: WritingModel, project: String, kept: [WritingRoll],
                        rerolled: [WritingRoll]) -> some View {
    if kept.isEmpty { Text("Nothing rolled yet").foregroundStyle(.secondary) }
    ForEach(kept) { WritingRollRow(writing: writing, project: project, roll: $0) }
    if !rerolled.isEmpty {
        DisclosureGroup("Rerolled (\(rerolled.count))") {
            ForEach(rerolled) { WritingRollRow(writing: writing, project: project, roll: $0, active: false) }
        }
        .accessibilityIdentifier("writing-rerolled")
    }
}

/// The book's Chaos Gacha, as rows of its List: pick a ticket and a category,
/// roll, and the result joins what the book has.
struct WritingGachaSection: View {
    @ObservedObject var writing: WritingModel
    let project: WritingProject
    @AppStorage("writing.gacha.tier") private var tier = "gold"
    @AppStorage("writing.gacha.category") private var category = "random"
    @State private var rolling = false

    private var state: GachaState? { writing.gacha[project.id] }

    var body: some View {
        Group {
            if let state {
                Picker("Ticket", selection: $tier) {
                    ForEach(state.tiers) { tier in
                        Text(tier.label).foregroundStyle(Color(rollHex: tier.colour)).tag(tier.name)
                    }
                }
                .accessibilityIdentifier("writing-gacha-ticket")
                Picker("Category", selection: $category) {
                    ForEach(state.categories, id: \.self) { category in
                        Text(WritingRolls.categoryLabel(category)
                             + (state.counts[category].map { " (\($0))" } ?? "")).tag(category)
                    }
                }
                .accessibilityIdentifier("writing-gacha-category")
                Button {
                    rolling = true
                    Task {
                        await writing.rollGacha(project: project.id, tier: tier, category: category)
                        rolling = false
                    }
                } label: {
                    Label(rolling ? "Rolling…" : "Roll", systemImage: "dice")
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .disabled(rolling)
                .accessibilityIdentifier("writing-gacha-roll")

                Section("Rolled") {
                    rolledRows(writing, project: project.id, kept: state.kept, rerolled: state.rerolled)
                }
                Text(state.credit).font(.caption2).foregroundStyle(.secondary)
            } else {
                ProgressView()
            }
        }
        .task { await writing.loadGacha(project: project.id) }
    }
}

/// The book's Celestial Grimoire: points from the words written, spent on rolls
/// from the author's own list.
struct WritingGrimoireSection: View {
    @ObservedObject var writing: WritingModel
    let project: WritingProject
    @State private var domain = ""
    @State private var rolling = false

    private var state: GrimoireState? { writing.grimoire[project.id] }

    var body: some View {
        Group {
            if let state {
                VStack(alignment: .leading, spacing: 4) {
                    HStack(alignment: .firstTextBaseline) {
                        Text(state.points.available.formatted()).font(.largeTitle.bold()).monospacedDigit()
                            .accessibilityIdentifier("writing-grimoire-available")
                        Text("points").foregroundStyle(.secondary)
                    }
                    Text("\(state.points.earned.formatted()) earned · \(state.points.spent.formatted()) spent")
                        .font(.subheadline).foregroundStyle(.secondary)
                    Text("\(state.points.words.formatted()) words at \(state.points.rate) per 1000"
                         + (state.points.bonus != 0 ? ", bonus \(state.points.bonus)" : ""))
                        .font(.caption).foregroundStyle(.secondary)
                }
                let domains = WritingRolls.domains(state.entries)
                if !domains.isEmpty {
                    Picker("Domain", selection: $domain) {
                        Text("Any").tag("")
                        ForEach(domains, id: \.self) { Text($0).tag($0) }
                    }
                }
                Button {
                    rolling = true
                    Task {
                        await writing.rollGrimoire(project: project.id, domain: domain)
                        rolling = false
                    }
                } label: {
                    Label(rolling ? "Rolling…" : "Roll", systemImage: "sparkles")
                        .frame(maxWidth: .infinity)
                }
                .buttonStyle(.borderedProminent)
                .disabled(rolling || state.entries.isEmpty)
                .accessibilityIdentifier("writing-grimoire-roll")

                Section("Rolled") {
                    rolledRows(writing, project: project.id, kept: state.kept, rerolled: state.rerolled)
                }
                NavigationLink {
                    GrimoireEntriesView(writing: writing, project: project)
                } label: {
                    LabeledContent("Entries", value: state.entries.count.formatted())
                }
                .accessibilityIdentifier("writing-grimoire-entries")
            } else {
                ProgressView()
            }
        }
        .task { await writing.loadGrimoire(project: project.id) }
    }
}

/// The author's list the Grimoire rolls from.
private struct GrimoireEntriesView: View {
    @ObservedObject var writing: WritingModel
    let project: WritingProject
    @State private var editing: GrimoireEntry?
    @State private var isNew = false

    private var entries: [GrimoireEntry] { writing.grimoire[project.id]?.entries ?? [] }

    var body: some View {
        List {
            ForEach(entries) { entry in
                Button {
                    isNew = false
                    editing = entry
                } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack {
                            Text(entry.name).foregroundStyle(.primary)
                            Spacer()
                            Text("\(entry.cost) pts").foregroundStyle(.secondary).monospacedDigit()
                        }
                        if !entry.domain.isEmpty { Text(entry.domain).font(.caption).foregroundStyle(.secondary) }
                        if !entry.description.isEmpty {
                            Text(entry.description).font(.caption).foregroundStyle(.secondary).lineLimit(2)
                        }
                    }
                }
                .swipeActions {
                    Button("Delete", role: .destructive) {
                        Task { await writing.deleteGrimoireEntry(project: project.id, entry) }
                    }
                }
            }
            if entries.isEmpty {
                Text("Add what the Grimoire can grant — a name, a cost in points, what it does.")
                    .foregroundStyle(.secondary)
            }
        }
        .navigationTitle("Grimoire entries")
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button {
                    isNew = true
                    editing = GrimoireEntry(id: ULID.make(), name: "", domain: entries.last?.domain ?? "",
                                            cost: entries.last?.cost ?? 100)
                } label: { Label("New entry", systemImage: "plus") }
                .accessibilityIdentifier("writing-grimoire-add")
            }
        }
        .sheet(item: $editing) { entry in
            GrimoireEntrySheet(entry: entry, isNew: isNew) { saved in
                Task { await writing.saveGrimoireEntry(project: project.id, saved, isNew: isNew) }
            }
        }
    }
}

private struct GrimoireEntrySheet: View {
    @State var entry: GrimoireEntry
    let isNew: Bool
    let onSave: (GrimoireEntry) -> Void
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                TextField("Name", text: $entry.name).accessibilityIdentifier("writing-grimoire-name")
                TextField("Domain", text: $entry.domain)
                LabeledContent("Cost") {
                    TextField("Points", value: $entry.cost, format: .number)
                        .keyboardType(.numberPad).multilineTextAlignment(.trailing)
                        .accessibilityIdentifier("writing-grimoire-cost")
                }
                Section("What it does") {
                    TextField("Description", text: $entry.description, axis: .vertical).lineLimit(3...10)
                }
            }
            .navigationTitle(isNew ? "New entry" : "Entry")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        entry.name = entry.name.trimmingCharacters(in: .whitespacesAndNewlines)
                        entry.cost = max(0, entry.cost)
                        onSave(entry)
                        dismiss()
                    }
                    .disabled(entry.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                    .accessibilityIdentifier("writing-grimoire-save")
                }
            }
        }
    }
}

/// The book-details half: which systems this book uses, and how.
struct WritingRollSettingsSection: View {
    @Binding var gachaEnabled: Bool
    @Binding var filters: GachaFilters
    @Binding var grimoireEnabled: Bool
    @Binding var rate: Int
    @Binding var bonus: Int

    var body: some View {
        Section {
            Toggle("Chaos Gacha", isOn: $gachaEnabled).accessibilityIdentifier("writing-gacha-toggle")
            if gachaEnabled {
                Toggle("PG mode (no NSFW)", isOn: $filters.noNsfw)
                Toggle("No sci-fi", isOn: $filters.noTech)
                Toggle("Classic familiars only", isOn: $filters.noCharacterFamiliars)
            }
        } header: { Text("Rolls") } footer: {
            Text("Roll on Bronzdeck's Chaos Gacha with a ticket and category you choose.")
        }
        Section {
            Toggle("Celestial Grimoire", isOn: $grimoireEnabled).accessibilityIdentifier("writing-grimoire-toggle")
            if grimoireEnabled {
                LabeledContent("Points per 1000 words") {
                    TextField("100", value: $rate, format: .number)
                        .keyboardType(.numberPad).multilineTextAlignment(.trailing)
                }
                LabeledContent("Bonus points") {
                    TextField("0", value: $bonus, format: .number)
                        .keyboardType(.numbersAndPunctuation).multilineTextAlignment(.trailing)
                }
            }
        } footer: {
            Text("Points come from the words in the book as it stands, and buy rolls from your own list.")
        }
    }
}

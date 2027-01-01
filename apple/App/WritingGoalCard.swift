import LunaschalCore
import SwiftUI

/// The one writing goal across every book. Tapping changes it.
struct WritingGoalCard: View {
    @ObservedObject var writing: WritingModel
    @State private var editing = false

    var body: some View {
        let today = writing.goalToday
        Button { editing = true } label: {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Text("Today").foregroundStyle(.primary)
                    Spacer()
                    Text(today.amount == nil ? "\(today.summary) · set a goal" : today.summary)
                        .foregroundStyle(.secondary).monospacedDigit()
                }
                .font(.subheadline)
                if let progress = today.progress {
                    ProgressView(value: progress)
                    HStack(spacing: 3) {
                        ForEach(writing.goal?.days ?? [], id: \.day) { day in
                            RoundedRectangle(cornerRadius: 2)
                                .fill(day.met ? Color.accentColor : Color.secondary.opacity(0.2))
                                .frame(height: 8)
                        }
                    }
                    .accessibilityHidden(true)
                    if today.streak > 0 {
                        Text("\(today.streak)-day streak").font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
        }
        .accessibilityIdentifier("writing-goal")
        .sheet(isPresented: $editing) { WritingGoalSheet(writing: writing) }
        .task { await writing.loadGoal() }
    }
}

private struct WritingGoalSheet: View {
    @ObservedObject var writing: WritingModel
    @State private var unit = WritingGoalUnit.words
    @State private var amount = ""
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    Picker("Measured in", selection: $unit) {
                        Text("Words").tag(WritingGoalUnit.words)
                        Text("Minutes").tag(WritingGoalUnit.minutes)
                    }
                    .pickerStyle(.segmented)
                    TextField(unit == .words ? "Words a day" : "Minutes a day", text: $amount)
                        .keyboardType(.numberPad)
                        .accessibilityIdentifier("writing-goal-amount")
                } footer: {
                    Text("One goal for every book. Minutes count while a chapter or note is open and you're working in it. Leave it empty for no goal.")
                }
                if let problem = writing.problem { Text(problem).font(.caption).foregroundStyle(.red) }
            }
            .navigationTitle("Daily goal")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        let value = Int(amount.trimmingCharacters(in: .whitespaces)).flatMap { $0 > 0 ? $0 : nil }
                        Task {
                            if await writing.setGoal(unit: value == nil ? nil : unit, amount: value) { dismiss() }
                        }
                    }
                    .accessibilityIdentifier("writing-goal-save")
                }
            }
            .onAppear {
                unit = writing.goal?.unit ?? .words
                amount = writing.goal?.amount.map(String.init) ?? ""
            }
        }
        .presentationDetents([.medium])
    }
}

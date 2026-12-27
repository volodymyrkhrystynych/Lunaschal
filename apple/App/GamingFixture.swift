import Foundation
import LunaschalCore

/// Demo data for the gaming lock's skip points, since UI tests run with no
/// server. `-gamingChatFixture` makes today's chat one Another hour card with
/// a to-do on offer and two of three skip points left; `-gamingLockFixture`
/// opens Settings → Gaming lock on a running session with the same points.
/// Nothing is fetched, so accepting the card or buying the hour fails the way
/// it would offline.
enum GamingFixture {
    static let chatArgument = "-gamingChatFixture"
    static let lockArgument = "-gamingLockFixture"

    static func conversationIfAsked() -> ChatConversation? {
        #if DEBUG
        guard ProcessInfo.processInfo.arguments.contains(chatArgument) else { return nil }
        return ChatConversation(id: "01K7GAMINGFIXTURECONVERSA1", messages: [
            ChatMessage(id: "01K7GAMINGFIXTUREMESSAGE01", role: "user", content: "Can I have another hour?",
                        metadata: nil, status: nil, createdAt: "2026-11-11T21:00:00+00:00"),
            ChatMessage(id: "01K7GAMINGFIXTUREMESSAGE02", role: "assistant",
                        content: "Finish one of these and the hour is yours.",
                        metadata: metadata, status: "done", createdAt: "2026-11-11T21:01:00+00:00"),
        ])
        #else
        return nil
        #endif
    }

    static func statusIfAsked() -> GamingStatus? {
        #if DEBUG
        guard ProcessInfo.processInfo.arguments.contains(lockArgument) else { return nil }
        return try? JSONDecoder().decode(GamingStatus.self, from: Data(status.utf8))
        #else
        return nil
        #endif
    }

    private static let metadata = #"""
    {"proposals": [{"id": "g1", "kind": "extend_gaming", "status": "pending",
      "data": {"day": "2026-11-11", "stagedAt": 1794438000,
               "choices": [{"kind": "todo", "id": "01K7GAMINGFIXTURETODO00001", "title": "Wash the dishes"}],
               "skips": {"left": 2, "allowance": 3}}}]}
    """#

    private static let status = #"""
    {"day": "2026-11-11", "applies": true, "workday": true, "locked": false, "method": "review",
     "session": {"stopAt": "23:00", "playedMinutes": 40, "budgetMinutes": 120, "capMinutes": 300,
                 "remainingMinutes": 80, "limitedBy": "time", "over": false, "overReason": null,
                 "canExtend": true, "extensions": 0},
     "choices": [],
     "skips": {"week": "2026-11-09", "allowance": 3, "used": 1, "left": 2,
               "history": [{"week": "2026-11-09", "allowance": 3, "used": 1},
                           {"week": "2026-11-02", "allowance": 3, "used": 3}],
               "reason": "Three skips used two weeks running; trying two.", "changedAt": 1794437000},
     "settings": {"enabled": true, "days": [0, 1, 2, 3, 4], "patterns": ["steam"], "exercise": true}}
    """#
}

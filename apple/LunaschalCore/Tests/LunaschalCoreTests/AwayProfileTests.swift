import XCTest
@testable import LunaschalCore

final class AwayProfileTests: XCTestCase {
    private func status(applied: String = "home", mode: String = "auto", pending: String = "null",
                        apps: String = "[]", model: String = "null", desktop: Bool = true) throws -> AwayStatus {
        try JSONDecoder().decode(AwayStatus.self, from: Data("""
        {"settings":{"enabled":true,"mode":"\(mode)","afterMinutes":20,"awayModel":"qwen4-away","closeApps":true},
         "state":{"applied":"\(applied)","appliedAt":null,"pendingSince":\(pending),"homeModel":\(model),
                  "closedApps":\(apps),"lastError":null},
         "presence":{"state":"away","reason":"at a fix outside Home","at":1800000000.5},
         "desktopFeatures":\(desktop)}
        """.utf8))
    }

    func testItSaysWhatTheDesktopIsDoing() throws {
        let now = Date(timeIntervalSince1970: 1_800_000_000)
        XCTAssertEqual(try status().summary(now: now), "The desktop is as you left it.")
        XCTAssertEqual(try status(pending: "1799999700").summary(now: now), "Switching to the away profile in 15 min.")
        XCTAssertEqual(try status(pending: "1799990000").summary(now: now),
                       "Switching to the away profile once the model is idle.")
        XCTAssertEqual(try status(mode: "home", pending: "1799999700").summary(now: now), "The desktop is as you left it.")
        XCTAssertEqual(try status(applied: "away", apps: #"["discord","steam"]"#, model: #""qwen4""#).summary(now: now),
                       "The desktop is on the away profile. Closed: discord, steam. Running the away model.")
        XCTAssertTrue(try status(desktop: false).summary(now: now).contains("isn't the desktop"))
    }

    func testPresenceSaysWhy() throws {
        XCTAssertEqual(try status().presenceSummary, "Away from home: at a fix outside Home")
    }

    func testOnlyWhatChangedIsSent() throws {
        let sent = try JSONSerialization.jsonObject(with: JSONEncoder().encode(AwayChange(mode: .home))) as? [String: String]
        XCTAssertEqual(sent, ["mode": "home"])
    }
}

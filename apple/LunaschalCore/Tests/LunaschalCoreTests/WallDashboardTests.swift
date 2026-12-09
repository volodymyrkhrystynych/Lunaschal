import XCTest
@testable import LunaschalCore

final class WallDashboardTests: XCTestCase {
    func testDecodesBothModes() throws {
        for mode in WallMode.allCases {
            let data = Data(#"{"mode":"\#(mode.rawValue)"}"#.utf8)
            XCTAssertEqual(try JSONDecoder().decode(WallSettings.self, from: data).mode, mode)
        }
    }

    func testAnUnknownModeFailsToDecodeRatherThanGuessing() {
        let data = Data(#"{"mode":"party"}"#.utf8)
        XCTAssertThrowsError(try JSONDecoder().decode(WallSettings.self, from: data))
    }

    func testUpdatePatchesTheModeToTheWallSettingsRoute() throws {
        let api = try JournalAPI(server: URL(string: "https://server.tailnet.ts.net")!, token: "tok", allowCellular: true)
        let request = try api.wallSettingsRequest(.display)
        XCTAssertEqual(request.url?.absoluteString, "https://server.tailnet.ts.net/api/wall/settings")
        XCTAssertEqual(request.httpMethod, "PATCH")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Cookie"), "lunaschal_token=tok")
        XCTAssertEqual(request.value(forHTTPHeaderField: "Content-Type"), "application/json")
        let body = try JSONSerialization.jsonObject(with: XCTUnwrap(request.httpBody)) as? [String: String]
        XCTAssertEqual(body, ["mode": "display"])
    }
}

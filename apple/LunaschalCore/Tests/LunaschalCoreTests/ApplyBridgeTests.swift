import Foundation
import XCTest
@testable import LunaschalCore

final class ApplyBridgeTests: XCTestCase {
    func testAJobsCallBecomesARequest() throws {
        let call = try ApplyBridge.call(from: [
            "type": "api", "method": "post", "path": "/api/jobs/applications/A1/answers",
            "body": ["questions": [["label": "Email"]], "mode": "facts"],
        ])
        XCTAssertEqual(call.method, "POST")
        XCTAssertEqual(call.path, "api/jobs/applications/A1/answers")
        let body = try XCTUnwrap(call.body)
        let parsed = try XCTUnwrap(JSONSerialization.jsonObject(with: body) as? [String: Any])
        XCTAssertEqual(parsed["mode"] as? String, "facts")
    }

    func testKeepsTheQueryString() throws {
        let call = try ApplyBridge.call(from: ["type": "api", "path": "/api/jobs/applications/for-url?url=https%3A%2F%2Fx.test%2F1"])
        XCTAssertEqual(call.method, "GET")
        XCTAssertEqual(call.path, "api/jobs/applications/for-url?url=https%3A%2F%2Fx.test%2F1")
        XCTAssertNil(call.body)
    }

    /// Only the jobs routes: a page's content script must not be able to
    /// reach the journal or the settings through the extension.
    func testRefusesAnythingOutsideTheJobsRoutes() {
        for path in ["/api/journal/entries", "/api/settings", "/api/jobs/../settings",
                     "/api/jobs/%2E%2E/settings", "/api/jobs\\..\\settings", "https://evil.test/api/jobs/x",
                     "/api/jobsx", "/api/jobs/x#frag"] {
            XCTAssertThrowsError(try ApplyBridge.call(from: ["type": "api", "path": path]), path)
        }
    }

    func testRefusesOtherMethodsAndOtherMessages() {
        XCTAssertThrowsError(try ApplyBridge.call(from: ["type": "api", "method": "DELETE", "path": "/api/jobs/applications/A1"]))
        XCTAssertThrowsError(try ApplyBridge.call(from: ["type": "status"]))
        XCTAssertThrowsError(try ApplyBridge.call(from: [:]))
    }

    func testRepliesWithJSONOrBase64() throws {
        let json = ApplyBridge.reply(status: 200, contentType: "application/json", data: Data(#"{"answers":[]}"#.utf8))
        XCTAssertEqual(json["status"] as? Int, 200)
        XCTAssertNotNil((json["json"] as? [String: Any])?["answers"])

        let pdf = Data("%PDF-1.7".utf8)
        let file = ApplyBridge.reply(status: 200, contentType: "application/pdf", data: pdf)
        XCTAssertEqual(file["base64"] as? String, pdf.base64EncodedString())
        XCTAssertEqual(file["contentType"] as? String, "application/pdf")

        let error = ApplyBridge.reply(status: 404, contentType: "application/json", data: Data(#"{"error":"Not found"}"#.utf8))
        XCTAssertEqual((error["json"] as? [String: Any])?["error"] as? String, "Not found")
    }

    func testSignedOutSaysWhatToDo() {
        XCTAssertEqual(ApplyBridge.signedOut["status"] as? Int, 401)
        XCTAssertTrue((ApplyBridge.signedOut["error"] as? String)?.contains("Sign in") == true)
    }
}

import Foundation
#if canImport(FoundationNetworking)
import FoundationNetworking
#endif

/// The Safari extension's way to Lunaschal: a message from its background
/// script (`browser.runtime.sendNativeMessage`) becomes one request made with
/// the app's own sign-in, and the response goes back as a plain dictionary.
///
/// Going through the app rather than `fetch` from the extension is what keeps
/// the password out of the extension, avoids CORS (Flask sends no headers for
/// it), and sidesteps the cookie a browser extension cannot set. It is also why
/// the scope is narrow: only the handful of routes `lib/apply.js` and the
/// Safari `background.js` use (see `isAllowed`), each with the one or two
/// methods it needs, rather than everything under `/api/jobs/`. The
/// extension's own code is the only sender, but a content script runs inside
/// pages nobody vetted, and nothing it relays should be able to reach the
/// journal, the chat or the settings through this door.
public enum ApplyBridge {
    public struct Call: Equatable {
        public let method: String
        /// Relative to the server, without the leading slash, query included.
        public let path: String
        public let body: Data?
    }

    public enum Refusal: Error, Equatable {
        case notAMessage
        case notAllowed(String)
    }

    static let allowedMethods: Set<String> = ["GET", "POST"]
    static let allowedPrefix = "api/jobs/"

    /// A resume PDF larger than this is refused rather than base64'd into a
    /// native message (about a third bigger again, and held in memory twice).
    public static let maxBinaryBytes = 10 * 1024 * 1024

    private static func isId(_ s: String) -> Bool {
        !s.isEmpty && s.count <= 64
            && s.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-" || $0 == "_") }
    }

    /// The exact routes the extension calls, by method. `segments` are the
    /// path after `api/jobs/`, query already removed and percent-decoded.
    static func isAllowed(method: String, segments s: [String]) -> Bool {
        let get = method == "GET", post = method == "POST"
        if s.count == 1 { return get && (s[0] == "profile" || s[0] == "applications") }
        if s.count == 2 { return get && s[0] == "applications" && (s[1] == "for-url" || isId(s[1])) }
        guard s.count == 3, isId(s[1]) else { return false }
        if s[0] == "applications" {
            if post { return ["answers", "recorded-answers", "fill-runs"].contains(s[2]) }
            return get && s[2] == "recorded-answers"
        }
        if s[0] == "resumes", get {
            let parts = s[2].split(separator: ".", omittingEmptySubsequences: false)
            return parts.count == 2 && parts[0] == "download" && ["pdf", "docx", "txt"].contains(String(parts[1]))
        }
        return false
    }

    /// The one message type there is: `{type: "api", method, path, body}`.
    public static func call(from message: [String: Any]) throws -> Call {
        guard message["type"] as? String == "api", let rawPath = message["path"] as? String else {
            throw Refusal.notAMessage
        }
        let method = ((message["method"] as? String) ?? "GET").uppercased()
        guard allowedMethods.contains(method) else { throw Refusal.notAllowed(method) }

        var path = rawPath
        while path.hasPrefix("/") { path.removeFirst() }
        let pathOnly = path.split(separator: "?", maxSplits: 1).first.map(String.init) ?? path
        let decoded = pathOnly.removingPercentEncoding ?? pathOnly
        let pieces = decoded.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
        guard pathOnly.hasPrefix(allowedPrefix),
              !pieces.contains(".."), !pieces.contains("."), !pieces.contains(""),
              !decoded.contains("\\"),
              !path.contains("#"),
              isAllowed(method: method, segments: Array(pieces.dropFirst(2)))
        else { throw Refusal.notAllowed(rawPath) }

        var body: Data?
        if let value = message["body"], !(value is NSNull) {
            guard JSONSerialization.isValidJSONObject(value) else { throw Refusal.notAMessage }
            body = try JSONSerialization.data(withJSONObject: value)
        }
        return Call(method: method, path: path, body: body)
    }

    /// The response as the background script reads it: parsed JSON for JSON,
    /// base64 for anything else (the resume PDF), with the status either way
    /// so the script can say what the server said rather than "failed".
    public static func reply(status: Int, contentType: String?, data: Data) -> [String: Any] {
        var out: [String: Any] = ["status": status]
        if data.count > maxBinaryBytes {
            return failure("The reply is too large to pass to Safari (\(data.count / 1024 / 1024) MB).", status: 413)
        }
        let type = (contentType ?? "").lowercased()
        if type.contains("json") || type.isEmpty {
            if data.isEmpty {
                out["json"] = NSNull()
            } else if let parsed = try? JSONSerialization.jsonObject(with: data, options: [.fragmentsAllowed]) {
                out["json"] = parsed
            } else {
                out["base64"] = data.base64EncodedString()
                out["contentType"] = contentType ?? "application/octet-stream"
            }
        } else {
            out["base64"] = data.base64EncodedString()
            out["contentType"] = contentType ?? "application/octet-stream"
        }
        return out
    }

    public static func failure(_ message: String, status: Int = 0) -> [String: Any] {
        ["status": status, "error": message]
    }

    public static let signedOut = failure("Sign in to Lunaschal on this phone first, then come back to this page.", status: 401)
}

extension JournalAPI {
    /// One bridged request. Never throws for an HTTP error status — the
    /// extension wants the server's own message — only for a request that
    /// could not be made at all.
    public func perform(_ call: ApplyBridge.Call) async throws -> (status: Int, contentType: String?, data: Data) {
        var base = server.absoluteString
        while base.hasSuffix("/") { base.removeLast() }
        guard let url = URL(string: "\(base)/\(call.path)") else { throw CaptureError.invalidResponse }
        var req = request("")
        req.url = url
        req.httpMethod = call.method
        req.setValue(nil, forHTTPHeaderField: "Accept")
        if let body = call.body {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = body
        }
        let (data, response) = try await session.data(for: req)
        guard let http = response as? HTTPURLResponse else { throw CaptureError.invalidResponse }
        return (http.statusCode, http.value(forHTTPHeaderField: "Content-Type"), data)
    }
}

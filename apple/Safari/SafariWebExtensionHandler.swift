import Foundation
import LunaschalCore
import SafariServices

/// The native half of the Safari extension: each message its background
/// script sends with `browser.runtime.sendNativeMessage` is one request to
/// Lunaschal, made with the sign-in the app keeps in the App Group
/// (`SharedSignIn`). Which requests are allowed, and the reply's shape, are
/// Core's `ApplyBridge`, tested there.
final class SafariWebExtensionHandler: NSObject, NSExtensionRequestHandling {
    func beginRequest(with context: NSExtensionContext) {
        let item = context.inputItems.first as? NSExtensionItem
        let message = item?.userInfo?[SFExtensionMessageKey] as? [String: Any]
        Task {
            let reply = await Self.handle(message)
            let response = NSExtensionItem()
            response.userInfo = [SFExtensionMessageKey: reply]
            context.completeRequest(returningItems: [response], completionHandler: nil)
        }
    }

    static func handle(_ message: [String: Any]?) async -> [String: Any] {
        guard let message else { return ApplyBridge.failure("The extension sent nothing.") }
        let call: ApplyBridge.Call
        do {
            call = try ApplyBridge.call(from: message)
        } catch {
            return ApplyBridge.failure("Lunaschal doesn't allow that request from Safari.", status: 403)
        }
        // An unsigned simulator build has no App Group, so this is always
        // "signed out" there; on a phone it is the app's own session.
        guard let signIn = SharedSignIn.read(),
              let api = try? JournalAPI(server: signIn.server, token: signIn.token, allowCellular: true)
        else { return ApplyBridge.signedOut }
        do {
            let result = try await api.perform(call)
            return ApplyBridge.reply(status: result.status, contentType: result.contentType, data: result.data)
        } catch {
            return ApplyBridge.failure("Couldn't reach Lunaschal: \(error.localizedDescription)")
        }
    }
}

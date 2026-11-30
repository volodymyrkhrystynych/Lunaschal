import SwiftUI
import UIKit

extension View {
    /// Turns off the navigation stack's swipe back while this view is on
    /// screen. Since iOS 26 that swipe starts anywhere on the content, not
    /// just the left edge, so a screen whose own gesture is a sideways drag
    /// would also be taken away under it. The Back button stays.
    func disablesSwipeBack() -> some View {
        background(SwipeBackBlocker().frame(width: 0, height: 0).accessibilityHidden(true))
    }
}

private struct SwipeBackBlocker: UIViewControllerRepresentable {
    func makeUIViewController(context: Context) -> Controller { Controller() }
    func updateUIViewController(_ controller: Controller, context: Context) {}

    final class Controller: UIViewController {
        private var disabled: [UIGestureRecognizer] = []

        /// SwiftUI's navigation stack. A representable's controller is not
        /// always parented under it, so `navigationController` can be nil;
        /// the responder chain from the view always reaches it.
        private var hostNavigation: UINavigationController? {
            var responder: UIResponder? = view
            while let current = responder {
                if let stack = current as? UINavigationController { return stack }
                responder = current.next
            }
            return navigationController
        }

        // Re-applied on every appearance: a screen pushed on top gets its
        // swipe back, and coming back here takes it away again.
        override func viewDidAppear(_ animated: Bool) {
            super.viewDidAppear(animated)
            guard disabled.isEmpty, let stack = hostNavigation else { return }
            var swipes = [stack.interactivePopGestureRecognizer]
            if #available(iOS 26.0, *) { swipes.append(stack.interactiveContentPopGestureRecognizer) }
            for case let recognizer? in swipes where recognizer.isEnabled {
                recognizer.isEnabled = false
                disabled.append(recognizer)
            }
        }

        override func viewWillDisappear(_ animated: Bool) {
            super.viewWillDisappear(animated)
            for recognizer in disabled { recognizer.isEnabled = true }
            disabled = []
        }
    }
}

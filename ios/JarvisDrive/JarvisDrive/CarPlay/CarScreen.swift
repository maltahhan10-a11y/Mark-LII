import UIKit
import WebKit

// The car's screen: car/car.html (the desktop's reactor.js + skins, a night map
// and the turn banner) in a web view on the CarPlay window. Swift talks to it
// through window.car; it answers through webkit.messageHandlers.car.

@MainActor final class CarScreen: UIViewController, WKScriptMessageHandler, WKNavigationDelegate {
    private var web: WKWebView!
    private var ready = false
    private var pending: [String] = []
    var onMessage: (([String: Any]) -> Void)?

    override func loadView() {
        let cfg = WKWebViewConfiguration()
        cfg.userContentController.add(WeakHandler(self), name: "car")
        cfg.mediaTypesRequiringUserActionForPlayback = []
        web = WKWebView(frame: .zero, configuration: cfg)
        web.isOpaque = false
        web.backgroundColor = .black
        web.scrollView.isScrollEnabled = false
        web.scrollView.contentInsetAdjustmentBehavior = .never
        web.navigationDelegate = self
        view = web
        if let page = Bundle.main.url(forResource: "car", withExtension: "html", subdirectory: "car") {
            web.loadFileURL(page, allowingReadAccessTo: page.deletingLastPathComponent())
        }
    }

    /// car.<fn>(<arg as JSON>) -- queued until the page is up.
    func call(_ fn: String, _ arg: Any? = nil) {
        var a = "null"
        if let arg {
            if let s = arg as? String, let d = try? JSONSerialization.data(withJSONObject: [s]), let j = String(data: d, encoding: .utf8) {
                a = String(j.dropFirst().dropLast())
            } else if JSONSerialization.isValidJSONObject(arg), let d = try? JSONSerialization.data(withJSONObject: arg) {
                a = String(data: d, encoding: .utf8) ?? "null"
            } else {
                a = "\(arg)"
            }
        }
        let js = "window.car && car.\(fn)(\(a))"
        if ready { web.evaluateJavaScript(js) } else { pending.append(js) }
    }

    func callEncoded<T: Encodable>(_ fn: String, _ value: T) {
        guard let d = try? JSONEncoder().encode(value), let j = String(data: d, encoding: .utf8) else { return }
        let js = "window.car && car.\(fn)(\(j))"
        if ready { web.evaluateJavaScript(js) } else { pending.append(js) }
    }

    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        guard let msg = m.body as? [String: Any] else { return }
        if msg["type"] as? String == "ready" {
            ready = true
            pending.forEach { web.evaluateJavaScript($0) }
            pending.removeAll()
        }
        onMessage?(msg)
    }
}

/// The content controller holds its handlers strongly; this breaks the cycle.
private final class WeakHandler: NSObject, WKScriptMessageHandler {
    weak var target: WKScriptMessageHandler?
    init(_ t: WKScriptMessageHandler) { target = t }
    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        target?.userContentController(c, didReceive: m)
    }
}

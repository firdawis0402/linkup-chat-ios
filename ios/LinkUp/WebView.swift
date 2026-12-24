import SwiftUI
import WebKit

struct WebView: UIViewRepresentable {
    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeUIView(context: Context) -> WKWebView {
        let configuration = WKWebViewConfiguration()
        configuration.defaultWebpagePreferences.allowsContentJavaScript = true
        configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
        configuration.websiteDataStore = .default()
        configuration.userContentController.add(context.coordinator, name: "linkup")

        let webView = WKWebView(frame: .zero, configuration: configuration)
        webView.isOpaque = false
        webView.backgroundColor = UIColor(red: 247 / 255, green: 248 / 255, blue: 246 / 255, alpha: 1)
        webView.scrollView.backgroundColor = webView.backgroundColor
        webView.scrollView.contentInsetAdjustmentBehavior = .never
        webView.scrollView.keyboardDismissMode = .interactive
        webView.navigationDelegate = context.coordinator
        webView.uiDelegate = context.coordinator
        context.coordinator.webView = webView
        context.coordinator.loadInitial()
        return webView
    }

    func updateUIView(_ uiView: WKWebView, context: Context) {}

    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
        weak var webView: WKWebView?
        private let service = LinkUpService()

        func loadInitial() {
            if let server = service.serverURL() { loadRemote(server) }
            else { loadSetup() }
        }

        func loadSetup() {
            guard let webView = webView,
                  let index = Bundle.main.url(forResource: "setup", withExtension: "html", subdirectory: "web") else {
                assertionFailure("Bundled web/setup.html is missing")
                return
            }
            webView.loadFileURL(index, allowingReadAccessTo: index.deletingLastPathComponent())
        }

        func loadRemote(_ server: String) {
            guard let url = URL(string: server) else { loadSetup(); return }
            webView?.load(URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 25))
        }

        func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
            if service.serverURL() == nil { loadSetup() }
        }

        func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
            if service.serverURL() == nil { loadSetup() }
        }

        func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { loadInitial() }

        func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
            if let url = navigationAction.request.url { webView.load(URLRequest(url: url)) }
            return nil
        }

        func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType, decisionHandler: @escaping (WKPermissionDecision) -> Void) {
            decisionHandler(.grant)
        }

        func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.name == "linkup", let body = message.body as? [String: Any],
                  let id = body["id"] as? String, let action = body["action"] as? String else { return }
            let payload = body["payload"] as? [String: Any] ?? [:]
            var result = service.handle(action: action, payload: payload)
            result["id"] = id
            let data = (try? JSONSerialization.data(withJSONObject: result)) ?? Data("{\"ok\":false}".utf8)
            let json = String(data: data, encoding: .utf8) ?? "{}"
            let script = "window.LinkUpNativeResult && window.LinkUpNativeResult(\(json));"
            webView?.evaluateJavaScript(script, completionHandler: nil)
            if action == "setServer", (result["ok"] as? Bool) == true,
               let data = result["data"] as? [String: Any], let server = data["url"] as? String {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) { [weak self] in self?.loadRemote(server) }
            } else if action == "clearServer" {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) { [weak self] in self?.loadSetup() }
            }
        }
    }
}

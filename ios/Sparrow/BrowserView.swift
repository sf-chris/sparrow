import SafariServices
import SwiftUI
@preconcurrency import WebKit

/// The household's Sparrow, full screen. The bars above and below take the
/// page's own colours; a page that can't load says so, with a way back.
struct BrowserScreen: View {
  let start: URL
  @ObservedObject var model: AppModel
  @StateObject private var page = PageState()

  var body: some View {
    ZStack {
      VStack(spacing: 0) {
        page.top
        page.bottom
      }
      .ignoresSafeArea()
      WebView(start: start, model: model, page: page)
        .ignoresSafeArea(.keyboard)  // the page moves for the keyboard itself, as in Safari
      if let failure = page.failure {
        FailureView(
          host: start.host ?? "", detail: failure,
          retry: { page.retry() },
          change: { model.forget() })
      }
    }
    .preferredColorScheme(page.darkTop ? .dark : .light)
  }
}

/// What the page shows that the app follows: its colours, and whether it loaded.
@MainActor
final class PageState: ObservableObject {
  @Published var top = Color(red: 0x15 / 255, green: 0x60 / 255, blue: 0x68 / 255)
  @Published var bottom = Color(red: 0xEA / 255, green: 0xE9 / 255, blue: 0xE5 / 255)
  @Published var darkTop = true
  @Published var failure: String?
  weak var webView: WKWebView?
  var start: URL?

  func colours(top: UIColor?, bottom: UIColor?) {
    if let top {
      self.top = Color(top)
      var white: CGFloat = 0
      var alpha: CGFloat = 0
      top.getWhite(&white, alpha: &alpha)
      darkTop = white < 0.6
    }
    if let bottom { self.bottom = Color(bottom) }
  }

  func retry() {
    failure = nil
    guard let webView else { return }
    if webView.backForwardList.currentItem == nil, let start {
      webView.load(URLRequest(url: start))  // it never loaded
    } else {
      webView.reload()
    }
  }
}

private struct FailureView: View {
  let host: String
  let detail: String
  let retry: () -> Void
  let change: () -> Void

  var body: some View {
    VStack(spacing: 18) {
      Image(systemName: "wifi.exclamationmark")
        .font(.system(size: 44, weight: .semibold))
        .foregroundStyle(.secondary)
      Text("Can’t reach Sparrow")
        .font(.title2.weight(.heavy))
      Text("\(host) didn’t answer. \(detail)")
        .multilineTextAlignment(.center)
        .foregroundStyle(.secondary)
      Button(action: retry) {
        Text("Try again").font(.headline).frame(maxWidth: 280, minHeight: 48)
      }
      .buttonStyle(.borderedProminent)
      .clipShape(Capsule())
      Button("Change server", action: change)
        .font(.headline)
    }
    .padding(32)
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .background(Color(.systemBackground))
  }
}

private struct WebView: UIViewRepresentable {
  let start: URL
  let model: AppModel
  let page: PageState

  func makeCoordinator() -> Coordinator { Coordinator(model: model, page: page) }

  func makeUIView(context: Context) -> WKWebView {
    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .default()  // stays signed in
    configuration.allowsInlineMediaPlayback = true  // as Safari: the page's own player
    configuration.allowsAirPlayForMediaPlayback = true
    configuration.allowsPictureInPictureMediaPlayback = true
    configuration.mediaTypesRequiringUserActionForPlayback = []
    configuration.applicationNameForUserAgent = "Mobile/15E148 Safari/604.1 SparrowApp/1"
    if #available(iOS 16.4, *) { configuration.preferences.isElementFullscreenEnabled = true }
    configuration.userContentController.add(
      WeakMessages(context.coordinator), name: "sparrow")

    let view = WKWebView(frame: .zero, configuration: configuration)
    view.navigationDelegate = context.coordinator
    view.uiDelegate = context.coordinator
    view.allowsBackForwardNavigationGestures = true
    view.isOpaque = false
    view.backgroundColor = .clear
    view.scrollView.backgroundColor = .clear
    view.scrollView.contentInsetAdjustmentBehavior = .never
    #if DEBUG
      if #available(iOS 16.4, *) { view.isInspectable = true }
    #endif
    context.coordinator.attach(view)
    CastBridge.shared.webView = view
    page.webView = view
    page.start = start
    view.load(URLRequest(url: start))
    return view
  }

  func updateUIView(_ view: WKWebView, context: Context) {}

  static func dismantleUIView(_ view: WKWebView, coordinator: Coordinator) {
    view.configuration.userContentController.removeScriptMessageHandler(forName: "sparrow")
  }

  @MainActor
  final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
    let model: AppModel
    let page: PageState
    private var watching: [NSKeyValueObservation] = []
    private let refresh = UIRefreshControl()
    private weak var view: WKWebView?

    init(model: AppModel, page: PageState) {
      self.model = model
      self.page = page
    }

    func attach(_ view: WKWebView) {
      self.view = view
      refresh.addAction(UIAction { [weak view] _ in view?.reload() }, for: .valueChanged)
      view.scrollView.refreshControl = refresh
      watching = [
        view.observe(\.themeColor, options: [.initial, .new]) { [weak self] view, _ in
          Task { @MainActor in self?.page.colours(top: view.themeColor, bottom: nil) }
        },
        view.observe(\.underPageBackgroundColor, options: [.initial, .new]) {
          [weak self] view, _ in
          Task { @MainActor in self?.page.colours(top: nil, bottom: view.underPageBackgroundColor) }
        },
        // No pull to reload while watching: the player's own gestures come first.
        view.observe(\.url, options: [.new]) { [weak self] view, _ in
          Task { @MainActor in
            guard let self else { return }
            let watching = view.url?.path.hasPrefix("/watch") ?? false
            view.scrollView.refreshControl = watching ? nil : self.refresh
          }
        },
      ]
    }

    // MARK: Messages from the page

    func userContentController(
      _ controller: WKUserContentController, didReceive message: WKScriptMessage
    ) {
      guard let body = message.body as? [String: Any], let op = body["op"] as? String,
        message.frameInfo.isMainFrame, isServer(message.frameInfo.request.url)
      else { return }
      if op == "server" {
        model.forget()
      } else if op.hasPrefix("cast.") {
        CastBridge.shared.handle(body)
      }
    }

    // MARK: Where the page goes

    /// This Sparrow's pages stay here; a sign-in link to another address of
    /// it (its secure one) is followed and kept; anything else opens in Safari.
    func webView(
      _ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
      decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
      guard let url = action.request.url, let scheme = url.scheme?.lowercased() else {
        return decisionHandler(.cancel)
      }
      if ["about", "blob", "data"].contains(scheme) || isServer(url) {
        return decisionHandler(.allow)
      }
      if (scheme == "https" || scheme == "http"), action.targetFrame?.isMainFrame == true,
        url.fragment?.contains("signin=") == true
      {
        model.moved(to: url)
        return decisionHandler(.allow)
      }
      if action.targetFrame?.isMainFrame == false {
        return decisionHandler(.allow)  // a frame inside a page of ours
      }
      openOutside(url)
      decisionHandler(.cancel)
    }

    /// Links that open a new window.
    func webView(
      _ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
      for action: WKNavigationAction, windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
      if let url = action.request.url {
        if isServer(url) { webView.load(action.request) } else { openOutside(url) }
      }
      return nil
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
      refresh.endRefreshing()
      page.failure = nil
    }

    func webView(
      _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!,
      withError error: Error
    ) {
      refresh.endRefreshing()
      let code = (error as NSError).code
      if code == NSURLErrorCancelled || code == 102 { return }  // replaced, or handed elsewhere
      page.failure =
        (error as NSError).domain == NSURLErrorDomain
        ? "Check this phone is online, and on the same Wi-Fi if Sparrow is at home."
        : error.localizedDescription
    }

    func webView(
      _ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error
    ) {
      refresh.endRefreshing()
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
      webView.reload()
    }

    private func isServer(_ url: URL?) -> Bool {
      guard let url, let here = AppModel.origin(of: url) else { return false }
      if here == model.server { return true }
      // The page's own address, after a move to the secure one.
      return view?.url.flatMap(AppModel.origin(of:)) == here
    }

    private func openOutside(_ url: URL) {
      let scheme = url.scheme?.lowercased()
      if scheme == "https" || scheme == "http",
        let top = UIApplication.shared.connectedScenes
          .compactMap({ ($0 as? UIWindowScene)?.keyWindow?.rootViewController }).first
      {
        var shown = top
        while let next = shown.presentedViewController { shown = next }
        shown.present(SFSafariViewController(url: url), animated: true)
      } else {
        UIApplication.shared.open(url)
      }
    }
  }
}

/// The page's messages, without the web view keeping its coordinator alive.
private final class WeakMessages: NSObject, WKScriptMessageHandler {
  private weak var target: WKScriptMessageHandler?
  init(_ target: WKScriptMessageHandler) { self.target = target }
  func userContentController(
    _ controller: WKUserContentController, didReceive message: WKScriptMessage
  ) {
    target?.userContentController(controller, didReceive: message)
  }
}

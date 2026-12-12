import AVFoundation
import SwiftUI

/// Sparrow on an iPhone: the household's own Sparrow in a web view, with
/// Google Cast added (Apple's browsers can't cast to a Chromecast). Everything
/// else, requests, approvals and managing the library, is the site itself.
@main
struct SparrowApp: App {
  @UIApplicationDelegateAdaptor(AppDelegate.self) private var delegate
  @StateObject private var model = AppModel()

  var body: some Scene {
    WindowGroup {
      Group {
        if let server = model.server {
          BrowserScreen(start: model.opening ?? server, model: model)
            .id(server)
        } else {
          SetupView(model: model)
        }
      }
    }
  }
}

final class AppDelegate: NSObject, UIApplicationDelegate {
  func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]? = nil
  ) -> Bool {
    CastBridge.configure()
    // Sound plays with the ringer switch off, as in Safari, and on in the background.
    try? AVAudioSession.sharedInstance().setCategory(.playback, mode: .moviePlayback)
    return true
  }
}

/// Which Sparrow this phone opens, kept between launches.
@MainActor
final class AppModel: ObservableObject {
  private static let key = "server"
  /// The server's address (scheme, host and port).
  @Published private(set) var server: URL?
  /// The first page to open there: a scanned sign-in link, once.
  @Published private(set) var opening: URL?

  init() {
    server = UserDefaults.standard.url(forKey: Self.key)
  }

  /// Open `page`, and its server from now on.
  func open(_ page: URL) {
    guard let origin = Self.origin(of: page) else { return }
    opening = page
    server = origin
    UserDefaults.standard.set(origin, forKey: Self.key)
  }

  /// The page moved to another address of the same Sparrow (its secure one,
  /// signed in): open that from now on.
  func moved(to page: URL) {
    guard let origin = Self.origin(of: page), origin != server else { return }
    UserDefaults.standard.set(origin, forKey: Self.key)
  }

  /// Back to the first screen, to open another Sparrow.
  func forget() {
    UserDefaults.standard.removeObject(forKey: Self.key)
    opening = nil
    server = nil
  }

  static func origin(of page: URL) -> URL? {
    guard var parts = URLComponents(url: page, resolvingAgainstBaseURL: false),
      let scheme = parts.scheme?.lowercased(), scheme == "https" || scheme == "http",
      parts.host?.isEmpty == false
    else { return nil }
    parts.path = "/"
    parts.query = nil
    parts.fragment = nil
    parts.user = nil
    parts.password = nil
    return parts.url
  }

  /// What someone typed, as an address: https unless it's plainly on the
  /// home network (an IP address, a .local name, a bare name or a port).
  static func address(from typed: String) -> URL? {
    let text = typed.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !text.isEmpty, !text.contains(" ") else { return nil }
    if text.lowercased().hasPrefix("http://") || text.lowercased().hasPrefix("https://") {
      return URL(string: text).flatMap(origin(of:))
    }
    let host = text.split(separator: "/").first.map(String.init) ?? text
    let name = host.split(separator: ":").first.map(String.init) ?? host
    let local =
      host.contains(":") || name == "localhost" || name.hasSuffix(".local")
      || !name.contains(".") || name.allSatisfy { $0.isNumber || $0 == "." }
    return URL(string: (local ? "http://" : "https://") + text).flatMap(origin(of:))
  }
}

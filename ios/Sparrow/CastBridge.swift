import GoogleCast
@preconcurrency import WebKit

/// Google Cast for the page: Google's iOS sender, driven by the page through
/// `frontend/src/product/nativeApp.ts`, which puts it behind the same calls as
/// Google's web sender. The TV fetches the video itself from the playback
/// session's cast links; this only connects, sends and controls.
///
/// One for the app: a TV keeps playing while pages come and go, and a page
/// that loads meanwhile picks it up again from `ready`.
final class CastBridge: NSObject, GCKSessionManagerListener, GCKRemoteMediaClientListener,
  GCKRequestDelegate
{
  static let shared = CastBridge()

  /// The page to answer.
  weak var webView: WKWebView?
  private var listening = false
  private var castState: NSKeyValueObservation?
  private var clock: Timer?
  /// Loads and track changes waiting on the TV, with the page's number for each.
  private var waiting: [ObjectIdentifier: (request: GCKRequest, id: Int)] = [:]

  private var context: GCKCastContext { GCKCastContext.sharedInstance() }
  private var client: GCKRemoteMediaClient? {
    context.sessionManager.currentCastSession?.remoteMediaClient
  }

  /// Once, as the app starts. Discovery (and with it the local network
  /// question) waits until a page has something to play.
  static func configure() {
    let criteria = GCKDiscoveryCriteria(applicationID: kGCKDefaultMediaReceiverApplicationID)
    let options = GCKCastOptions(discoveryCriteria: criteria)
    options.disableDiscoveryAutostart = true
    options.physicalVolumeButtonsWillControlDeviceVolume = true
    GCKCastContext.setSharedInstanceWith(options)
  }

  // MARK: The page's calls

  func handle(_ message: [String: Any]) {
    guard let op = message["op"] as? String else { return }
    switch op {
    case "cast.start":
      start()
    case "cast.choose":
      context.presentCastDialog()
    case "cast.end":
      context.sessionManager.endSessionAndStopCasting(message["stop"] as? Bool ?? true)
    case "cast.load":
      load(id: message["id"] as? Int ?? 0, message["request"] as? [String: Any] ?? [:])
    case "cast.play":
      client?.play()
    case "cast.pause":
      client?.pause()
    case "cast.seek":
      let options = GCKMediaSeekOptions()
      options.interval = number(message["to"]) ?? 0
      client?.seek(with: options)
    case "cast.mute":
      client?.setStreamMuted(message["muted"] as? Bool ?? false)
    case "cast.tracks":
      let ids = (message["ids"] as? [Any] ?? []).compactMap { number($0) }.map {
        NSNumber(value: Int($0))
      }
      guard let request = client?.setActiveTrackIDs(ids) else {
        return answer(message["id"] as? Int ?? 0, ok: false, error: "no_session")
      }
      wait(request, id: message["id"] as? Int ?? 0)
    default:
      break
    }
  }

  /// A page is ready to cast: listen (once), look for TVs, and say where
  /// things stand, so a page loaded while the TV plays joins it.
  private func start() {
    if !listening {
      listening = true
      context.sessionManager.add(self)
      castState = context.observe(\.castState, options: [.new]) { [weak self] _, _ in
        DispatchQueue.main.async { self?.sendState() }
      }
      if let session = context.sessionManager.currentCastSession { attach(session) }
    }
    context.discoveryManager.startDiscovery()
    send([
      "type": "ready",
      "castState": stateName(),
      "device": deviceName(),
      "connected": context.sessionManager.hasConnectedCastSession(),
      "media": media() ?? NSNull(),
    ])
  }

  private func load(id: Int, _ request: [String: Any]) {
    let media = request["media"] as? [String: Any] ?? [:]
    guard let client, let address = media["contentId"] as? String,
      let url = URL(string: address)
    else { return answer(id, ok: false, error: "load_media_failed") }
    let info = GCKMediaInformationBuilder(contentURL: url)
    info.contentID = address
    info.contentType = media["contentType"] as? String ?? "video/mp4"
    info.streamType = .buffered
    if let duration = number(media["duration"]) { info.streamDuration = duration }
    // As the receiver names them (GCKHLSSegmentFormat.h, GCKHLSVideoSegmentFormat.h).
    switch media["hlsSegmentFormat"] as? String {
    case "fmp4": info.hlsSegmentFormat = GCKHLSSegmentFormat(rawValue: 7) ?? info.hlsSegmentFormat
    case "ts": info.hlsSegmentFormat = GCKHLSSegmentFormat(rawValue: 4) ?? info.hlsSegmentFormat
    default: break
    }
    switch media["hlsVideoSegmentFormat"] as? String {
    case "fmp4":
      info.hlsVideoSegmentFormat = GCKHLSVideoSegmentFormat(rawValue: 2) ?? info.hlsVideoSegmentFormat
    case "mpeg2_ts":
      info.hlsVideoSegmentFormat = GCKHLSVideoSegmentFormat(rawValue: 1) ?? info.hlsVideoSegmentFormat
    default: break
    }
    if let about = media["metadata"] as? [String: Any] {
      let episode = (about["metadataType"] as? Int) == 2
      // GCKMediaMetadataTypeTVShow (2) or GCKMediaMetadataTypeMovie (1).
      let metadata = GCKMediaMetadata(
        metadataType: GCKMediaMetadataType(rawValue: episode ? 2 : 1) ?? .movie)
      if let title = about["title"] as? String { metadata.setString(title, forKey: kGCKMetadataKeyTitle) }
      if let series = about["seriesTitle"] as? String {
        metadata.setString(series, forKey: kGCKMetadataKeySeriesTitle)
      }
      if let season = about["season"] as? Int {
        metadata.setInteger(season, forKey: kGCKMetadataKeySeasonNumber)
      }
      if let number = about["episode"] as? Int {
        metadata.setInteger(number, forKey: kGCKMetadataKeyEpisodeNumber)
      }
      for image in about["images"] as? [[String: Any]] ?? [] {
        if let address = image["url"] as? String, let url = URL(string: address) {
          metadata.addImage(GCKImage(url: url, width: 500, height: 750))
        }
      }
      info.metadata = metadata
    }
    info.mediaTracks = (media["tracks"] as? [[String: Any]] ?? []).compactMap { track in
      GCKMediaTrack(
        identifier: track["trackId"] as? Int ?? 0,
        contentIdentifier: track["trackContentId"] as? String,
        contentType: track["trackContentType"] as? String ?? "text/vtt",
        type: .text,
        textSubtype: .subtitles,
        name: track["name"] as? String,
        languageCode: track["language"] as? String,
        customData: nil)
    }
    info.customData = media["customData"]
    let options = GCKMediaLoadOptions()
    options.playPosition = number(request["currentTime"]) ?? 0
    options.autoplay = request["autoplay"] as? Bool ?? true
    options.activeTrackIDs = (request["activeTrackIds"] as? [Any] ?? []).compactMap { number($0) }
      .map { NSNumber(value: Int($0)) }
    wait(client.loadMedia(info.build(), with: options), id: id)
  }

  private func wait(_ request: GCKRequest, id: Int) {
    request.delegate = self
    waiting[ObjectIdentifier(request)] = (request, id)
  }

  // MARK: What the page hears

  private func answer(_ id: Int, ok: Bool, error: String? = nil) {
    var event: [String: Any] = ["type": "result", "id": id, "ok": ok]
    if let error { event["error"] = error }
    if let media = media() { event["media"] = media }
    send(event)
  }

  private func sendState() {
    send(["type": "state", "castState": stateName(), "device": deviceName()])
  }

  private func sendMedia() {
    send(["type": "media", "media": media() ?? NSNull()])
  }

  private func send(_ event: [String: Any]) {
    var event = event
    if !JSONSerialization.isValidJSONObject(event), var media = event["media"] as? [String: Any] {
      media["customData"] = NSNull()
      event["media"] = media
    }
    guard let webView, JSONSerialization.isValidJSONObject(event),
      let data = try? JSONSerialization.data(withJSONObject: event),
      let json = String(data: data, encoding: .utf8)
    else { return }
    webView.evaluateJavaScript("window.__sparrowCast && window.__sparrowCast(\(json))")
  }

  private func stateName() -> String {
    switch context.castState {
    case .noDevicesAvailable: return "NO_DEVICES_AVAILABLE"
    case .connecting: return "CONNECTING"
    case .connected: return "CONNECTED"
    default: return "NOT_CONNECTED"
    }
  }

  private func deviceName() -> String {
    context.sessionManager.currentCastSession?.device.friendlyName ?? ""
  }

  /// What the TV plays, as Google's web sender's remote player tells it.
  private func media() -> [String: Any]? {
    guard let client, let status = client.mediaStatus, let info = status.mediaInformation else {
      return nil
    }
    let player: String
    switch status.playerState {
    case .playing: player = "PLAYING"
    case .paused: player = "PAUSED"
    case .buffering: player = "BUFFERING"
    case .loading: player = "LOADING"
    default: player = "IDLE"
    }
    let idle: Any
    switch status.idleReason {
    case .finished: idle = "FINISHED"
    case .cancelled: idle = "CANCELLED"
    case .interrupted: idle = "INTERRUPTED"
    case .error: idle = "ERROR"
    default: idle = NSNull()
    }
    let position = client.approximateStreamPosition()
    return [
      "playerState": player,
      "idleReason": idle,
      "currentTime": position.isFinite ? position : 0,
      "duration": info.streamDuration.isFinite ? info.streamDuration : 0,
      "paused": status.playerState == .paused,
      "muted": status.isMuted,
      "activeTrackIds": (status.activeTrackIDs ?? []).map { $0.intValue },
      "customData": info.customData ?? NSNull(),
    ]
  }

  // MARK: The TV

  private func attach(_ session: GCKSession) {
    session.remoteMediaClient?.add(self)
    clock?.invalidate()
    // Its place, about every second while connected (Google's web sender does the same).
    clock = Timer.scheduledTimer(withTimeInterval: 1, repeats: true) { [weak self] _ in
      guard let self, self.client?.mediaStatus?.playerState == .playing else { return }
      self.sendMedia()
    }
  }

  func sessionManager(_ sessionManager: GCKSessionManager, didStart session: GCKSession) {
    attach(session)
    send(["type": "session", "sessionState": "SESSION_STARTED", "device": deviceName()])
    sendState()
  }

  func sessionManager(_ sessionManager: GCKSessionManager, didResumeSession session: GCKSession) {
    attach(session)
    send(["type": "session", "sessionState": "SESSION_RESUMED", "device": deviceName()])
    sendState()
  }

  func sessionManager(
    _ sessionManager: GCKSessionManager, didEnd session: GCKSession, withError error: Error?
  ) {
    clock?.invalidate()
    clock = nil
    send(["type": "session", "sessionState": "SESSION_ENDED", "device": ""])
    sendState()
  }

  func sessionManager(
    _ sessionManager: GCKSessionManager, didFailToStart session: GCKSession, withError error: Error
  ) {
    sendState()
  }

  func remoteMediaClient(_ client: GCKRemoteMediaClient, didUpdate mediaStatus: GCKMediaStatus?) {
    sendMedia()
  }

  func requestDidComplete(_ request: GCKRequest) {
    guard let call = waiting.removeValue(forKey: ObjectIdentifier(request)) else { return }
    answer(call.id, ok: true)
  }

  func request(_ request: GCKRequest, didFailWithError error: GCKError) {
    guard let call = waiting.removeValue(forKey: ObjectIdentifier(request)) else { return }
    answer(call.id, ok: false, error: "load_media_failed")
  }

  func request(_ request: GCKRequest, didAbortWith abortReason: GCKRequestAbortReason) {
    guard let call = waiting.removeValue(forKey: ObjectIdentifier(request)) else { return }
    answer(call.id, ok: false, error: "cancel")
  }

  private func number(_ value: Any?) -> Double? {
    (value as? NSNumber)?.doubleValue
  }
}

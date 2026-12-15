# Sparrow for TV

Sparrow's own TV app for Android TV, Google TV and Fire TV: for a TV an iPhone
can't cast to (a parent's, say), and for anyone who'd rather not need a
Chromecast. Kotlin, Media3's player, no web view.

- **Connecting**: the app connects out to its Sparrow server (the address the
  install script gives it), shows a six-character code and a QR code for
  `<server>/tv?code=…`. A signed-in phone enters or scans it once, and names
  the TV.
- **Playing**: Play on TV in any browser lists the TV. Choosing it sends what
  plays there; the TV fetches the session's cast links from the server itself
  (direct MP4/WebM, or the HLS stream), with Sparrow's own WebVTT subtitles,
  and reports where it is every few seconds, which saves the place. The phone
  is the remote: pause, seek, subtitles, mute, stop, Play here.
- **On the TV's remote**: OK or play/pause pauses, left/right go back 10 s or
  forward 30 s, Back stops.
- **Listening**: a foreground service keeps the connection (started at boot),
  and the app comes to the front when something is sent, once the install
  script has allowed that (`appops SYSTEM_ALERT_WINDOW`).
- **Updating**: when idle, the app asks `/api/v1/tv/app` for the server's
  version and installs a newer one through Android's own prompt (one OK).

The server side is `backend/agents/screens.py` (codes, commands, reports) and
`tv_app.py` (the APK, signed by each server with its own key by
`apk_sign.py`, and the install script). The server image builds the app
unsigned (the Dockerfile's `tv-app` stage).

## Installing on a TV

On the TV: Settings › Device Preferences › About, press OK on **Build** seven
times; then Developer options › **USB debugging** on. Note the TV's address
(Settings › Network & Internet › the Wi-Fi). On a Mac or Linux laptop on the
TV's Wi-Fi:

```sh
curl -fsSL <your Sparrow's address>/api/v1/tv/install.sh | sh -s <the TV's address>
```

It fetches Android's `adb` if the laptop has none, connects (the TV asks to
allow it: tick Always allow, OK), installs the app, allows it to open itself
and update itself, and starts it with the server's address. Connect a TV in
Sparrow shows the same command for its own address.

## Building

`./build.sh` makes the unsigned release APK the server signs;
`./build.sh debug` makes a debug-signed one for an emulator. Needs JDK 17, the
Android SDK (platform 35, build-tools 35.0.0) and Gradle 8.10. `VERSION` is
the version code; raise it for each change so TVs update themselves.
`tools/fake_server.py` stands in for the server's TV routes;
`tools/make_assets.py` makes the icons, banner and fonts.

# Brief: build Sparrow for iPhone on a Mac and put it on TestFlight

For an agent (or person) on Chris's Mac. Read `ios/README.md` first for what
the app is.

## Where things stand

- Branch `feat/iphone-app` of github.com/sf-chris/sparrow, PR #72. It holds two
  things: the iPhone app (`ios/`) and requests that wait for an
  administrator's OK (backend and web).
- The app is a SwiftUI shell: a WKWebView showing the household's Sparrow
  server, plus Google's iOS Cast SDK. The page drives Cast through
  `frontend/src/product/nativeApp.ts` (a stand-in for Google's web sender) →
  `window.webkit.messageHandlers.sparrow` → `ios/Sparrow/CastBridge.swift`.
- **It has never been compiled for iOS.** It type-checks against Mac
  Catalyst's UIKit/WebKit/SwiftUI and the Cast SDK 4.8.6 headers with no
  errors or warnings at iOS 16.0. XcodeGen generates the project and
  `pod install` succeeds (manifest goes in as a resource; `-ObjC` is set).
  Expect at most small fixes once real Xcode builds it.
- The web side of PR #72 is **not deployed** on the Sparrow server. Until it
  is, the app shows the live site fine, but Play on TV in the app offers
  AirPlay only. Approvals aren't live either. Deploying happens on the server
  machine, not this Mac: ask Chris.

## Rules

1. Work on `feat/iphone-app` only. Commit and push fixes there. Never merge
   PR #72 and never deploy or touch the Sparrow server.
2. Change `ios/` only. If a web change seems needed, describe it in the PR
   instead (the web side is tested on the server machine).
3. Never commit the `.p8` key, a team id, or the generated
   `Sparrow.xcodeproj` / `Sparrow.xcworkspace` / `Pods/` (all gitignored).
   The team id comes from the environment (`SPARROW_TEAM_ID`), because
   `build.sh` regenerates the project each time and settings made in Xcode's
   UI would be lost.
4. Chris types his own passwords: macOS admin (`sudo`), Apple ID, two-factor
   codes. Ask him at those steps; don't work around them.

## 1. Set up the Mac (once)

```sh
# Xcode: install from the App Store (about 15 GB), open it once, then:
sudo xcode-select -s /Applications/Xcode.app/Contents/Developer
sudo xcodebuild -license accept
xcodebuild -runFirstLaunch
xcodebuild -downloadPlatform iOS          # the iOS platform, needed to build
# Homebrew (https://brew.sh) if missing, then:
brew install cocoapods xcodegen
git clone https://github.com/sf-chris/sparrow.git && cd sparrow
git checkout feat/iphone-app
```

## 2. Make it compile

```sh
cd ios && ./build.sh        # generates the project, pod install, simulator build
```

Fix any errors in `ios/Sparrow/*.swift` and run it again until it prints
"Builds for the simulator." Then commit and push. Where errors are likeliest:

- Swift concurrency checks in a newer Xcode (`@MainActor` on the delegate and
  coordinator classes; the KVO closures already hop with `Task { @MainActor }`).
  `SWIFT_VERSION` is 5.0 on purpose; don't move to Swift 6 mode.
- Google Cast names in `CastBridge.swift`: the enums are mapped from the
  4.8.6 headers. If one doesn't exist, look it up in
  `Pods/google-cast-sdk/**/GoogleCast.framework/Headers`; don't guess.
- If a CocoaPods script phase fails with a sandbox error, check that
  `ENABLE_USER_SCRIPT_SANDBOXING: NO` is still in `project.yml`.

## 3. Run it on Chris's iPhone

1. Xcode › Settings › Accounts: Chris adds his Apple ID. His team id is shown
   there (or at developer.apple.com › Account › Membership details).
2. `export SPARROW_TEAM_ID=<team id>`, then `./build.sh` again so the project
   carries the team.
3. iPhone: plug it in and tap Trust. Turn on Settings › Privacy & Security ›
   Developer Mode (the phone restarts).
4. `open Sparrow.xcworkspace` (the workspace, not the project). Choose the
   iPhone as the destination and press Run. Without the paid Developer
   Program the install lasts 7 days.

### What to check on the phone

1. The first screen shows the bird, "Scan the code" and an address field.
   Scanning the code from Sparrow on a computer (You › Add a phone) opens
   Sparrow signed in. The camera question appears the first time.
2. The status bar matches the page colour (teal on the default theme), the
   bottom bar sits above the home indicator, back-swipe works, and pull down
   reloads (except while watching).
3. Browse, open a title, and request it. As an admin it starts.
4. Play something: the page's player works, full screen and AirPlay come from
   the player, and sound plays with the ringer switch off.
5. Play on TV (needs the server deployed with PR #72, and the phone on the
   home Wi-Fi):
   - The local network question appears.
   - Google's list shows the Chromecast, and the film plays on it.
   - Pause, seek, subtitles and the phone's volume buttons drive the TV.
   - Going back shows the mini player, and Play here instead ends the TV.
6. A link to another site opens in a Safari sheet.
7. Preferences › App reads "Sparrow's iPhone app, connected to …", and
   Change server returns to the first screen.
8. With Wi-Fi off, "Can't reach Sparrow" appears with Try again and Change
   server.

## 4. TestFlight

Chris does a, c (the app record) and the tester invitations in his browser.
The rest can be scripted.

a. **Developer Program**: developer.apple.com/programs, paid yearly; it can
   take a day to activate.

b. **API key**: App Store Connect › Users and Access › Integrations › App
   Store Connect API › Team Keys › +, role App Manager. Download the `.p8`
   (Apple shows it only once) to `~/.appstoreconnect/private_keys/`. Note
   the Key ID and the Issuer ID shown above the list.

c. **The app's record**:
   - The bundle id `com.streamsparrow.sparrow` is registered by the first
     signed build. You can also register it by hand: developer.apple.com ›
     Certificates, IDs & Profiles › Identifiers › + › App IDs › App,
     explicit id, no extra capabilities.
   - Then App Store Connect › Apps › + › New App:
     - iOS, name "Sparrow". Names are unique across the App Store; if it's
       taken, use something like "Sparrow Home". The name under the icon
       stays Sparrow.
     - English, the bundle id above, SKU `sparrow-ios`, full access.

d. **Upload**:
   ```sh
   cd ios
   SPARROW_TEAM_ID=… ASC_KEY_ID=… ASC_ISSUER_ID=… \
   ASC_KEY_PATH=~/.appstoreconnect/private_keys/AuthKey_….p8 ./build.sh testflight
   ```
   Each build is numbered by its UTC time. Encryption export compliance is
   answered in the app (`ITSAppUsesNonExemptEncryption` = NO), and the
   privacy manifest is included.

e. **Testers**: once processing finishes (10–30 minutes, Apple emails):
   - **Internal group:** Chris and up to 100 people with App Store Connect
     access. No review.
   - **External group:** friends by email or a public link. The first build
     goes through Beta App Review, about a day. In Test Information, give a
     description, a feedback email and **sign-in information**. Reviewers
     can't use the app without a Sparrow to open, so give them:
     - the Sparrow Connect address;
     - a requester account Chris makes for them under People;
     - a note: "type this address on the first screen and sign in".
   - Testers install TestFlight from the App Store and open the invitation.
     Builds expire after 90 days; run step d again for a new one.

## Report back

What you changed (commits on `feat/iphone-app`), the results of each check
in step 3 (numbered as above), the build number uploaded, and anything
Chris still needs to do.

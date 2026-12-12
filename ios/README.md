# Sparrow for iPhone

The household's Sparrow in an app: the site itself in a web view, plus
Google Cast. Apple's browsers can't cast to a Chromecast (Google's web sender
only runs in Chrome on a computer or Android), so on an iPhone the TV button
only offered AirPlay. The app carries Google's iOS sender, and the page drives
it through the same calls it makes in Chrome (`frontend/src/product/nativeApp.ts`
stands in for Google's web library; `Sparrow/CastBridge.swift` answers it).
Everything else, requesting, approving, managing computers and people, is
the site, at phone size.

- **First screen**: scan the code from You › Add a phone on a computer (opens
  Sparrow signed in, at its Sparrow Connect address), or type the address.
  The app remembers it; Preferences › App › Change server goes back.
- **Watching**: the site's own player (full screen, AirPlay and picture in
  picture as in Safari). Play on TV lists Chromecasts in reach (Google's own
  list); with none, AirPlay. The phone's volume buttons set the TV's volume.
  Casting needs the secure (https) address, as in Chrome: the code from Add a
  phone is that address.
- **Links** to other sites open in a Safari sheet; the bars above and below
  the page take its theme's colours.

## Building

The step-by-step brief for a Mac, from installing Xcode to TestFlight, is
`TESTFLIGHT.md`.

Needs a Mac with Xcode (App Store) and CocoaPods (`brew install cocoapods`).
`./build.sh` generates the project (XcodeGen, from `project.yml`), installs
Google Cast (`Podfile`) and builds for the simulator. `./build.sh testflight`
archives, signs and uploads it to App Store Connect; it needs an Apple
Developer account, the app's record in App Store Connect and an API key (see
the top of `build.sh`). Each upload is numbered by its time, so builds never
clash. Open `Sparrow.xcworkspace` (not the project) in Xcode to run it on a
phone.

The Swift is checked without Xcode on a Mac with the command line tools by
type-checking against Mac Catalyst's UIKit and the Cast SDK's headers; the
browser journey `tests/browser/app.cjs` checks the page's side of the bridge
against a stand-in for the app.

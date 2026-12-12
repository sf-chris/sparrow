#!/usr/bin/env bash
# Build Sparrow for iPhone. Needs a Mac with Xcode (from the App Store) and
# CocoaPods; installs XcodeGen with Homebrew if it's missing.
#
#   ./build.sh            builds for the simulator, unsigned: checks it compiles
#   ./build.sh testflight archives, signs and uploads to App Store Connect
#
# testflight needs an Apple Developer account and an App Store Connect API key
# (Users and Access › Integrations › App Store Connect API, role App Manager):
#   SPARROW_TEAM_ID    the team's 10-character id (Membership details)
#   ASC_KEY_ID         the key's id
#   ASC_ISSUER_ID      the issuer id shown above the keys
#   ASC_KEY_PATH       the downloaded AuthKey_<id>.p8
#   SPARROW_BUNDLE_ID  optional; com.streamsparrow.sparrow unless set. The
#                      first signed build registers it; the app's record in
#                      App Store Connect (My Apps › +) must use the same id.
set -euo pipefail
cd "$(dirname "$0")"
export SPARROW_BUNDLE_ID="${SPARROW_BUNDLE_ID:-com.streamsparrow.sparrow}"
export SPARROW_TEAM_ID="${SPARROW_TEAM_ID:-}"

command -v xcodegen >/dev/null || brew install xcodegen
xcodegen generate --quiet
pod install

case "${1:-check}" in
  check)
    xcodebuild -workspace Sparrow.xcworkspace -scheme Sparrow -configuration Debug \
      -destination 'generic/platform=iOS Simulator' CODE_SIGNING_ALLOWED=NO build -quiet
    echo "Builds for the simulator."
    ;;
  testflight)
    : "${SPARROW_TEAM_ID:?Set SPARROW_TEAM_ID}" "${ASC_KEY_ID:?Set ASC_KEY_ID}"
    : "${ASC_ISSUER_ID:?Set ASC_ISSUER_ID}" "${ASC_KEY_PATH:?Set ASC_KEY_PATH}"
    build=$(date -u +%Y%m%d%H%M)
    auth=(-allowProvisioningUpdates -authenticationKeyPath "$ASC_KEY_PATH"
      -authenticationKeyID "$ASC_KEY_ID" -authenticationKeyIssuerID "$ASC_ISSUER_ID")
    rm -rf build
    xcodebuild -workspace Sparrow.xcworkspace -scheme Sparrow -configuration Release \
      -destination 'generic/platform=iOS' -archivePath build/Sparrow.xcarchive \
      CURRENT_PROJECT_VERSION="$build" "${auth[@]}" archive -quiet
    xcodebuild -exportArchive -archivePath build/Sparrow.xcarchive \
      -exportOptionsPlist ExportOptions.plist -exportPath build/export "${auth[@]}"
    echo "Uploaded build $build. It shows in TestFlight once Apple has processed it (10-30 minutes)."
    ;;
  *)
    echo "usage: ./build.sh [check|testflight]" >&2
    exit 2
    ;;
esac

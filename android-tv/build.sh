#!/bin/sh
# Build Sparrow for TV. Needs JDK 17 and the Android SDK (platform 35,
# build-tools 35). `./build.sh` makes the unsigned release APK the server
# signs; `./build.sh debug` makes a debug-signed one for an emulator.
set -eu
cd "$(dirname "$0")"
GRADLE="$(command -v gradle || true)"
[ -n "$GRADLE" ] || GRADLE="$HOME/opt/gradle-8.10.2/bin/gradle"
[ -n "${JAVA_HOME:-}" ] || { [ -d "$HOME/opt/jdk-17" ] && export JAVA_HOME="$HOME/opt/jdk-17"; }
[ -n "${ANDROID_HOME:-}" ] || { [ -d "$HOME/opt/android-sdk" ] && export ANDROID_HOME="$HOME/opt/android-sdk"; }
if [ "${1:-}" = "debug" ]; then
  "$GRADLE" --no-daemon -q assembleDebug
  echo "app/build/outputs/apk/debug/app-debug.apk"
else
  "$GRADLE" --no-daemon -q assembleRelease
  echo "app/build/outputs/apk/release/app-release-unsigned.apk"
fi

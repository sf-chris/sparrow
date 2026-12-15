"""Sparrow's TV app (android-tv/) as this server hands it out: the APK, signed
here with this server's own key, its version for the app's self-update, and
the script a laptop on the TV's network runs to install it.

The image carries the app unsigned (SPARROW_TV_APP, with a VERSION file
beside it). The first download signs it (apk_sign.py) with a key made once
and kept in the data folder, so every update from this server installs over
the last one. Nothing here is secret: the TV becomes yours only when a
signed-in phone enters the code it shows (screens.py).
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

from . import apk_sign

PACKAGE = "com.streamsparrow.tv"
ROOT = Path(__file__).resolve().parents[2]
# Where the unsigned app is: the image's copy, else a local build.
CANDIDATES = (
    Path("/opt/sparrow/tv/sparrow-tv.apk"),
    ROOT / "android-tv/app/build/outputs/apk/release/app-release-unsigned.apk",
)


def unsigned_app() -> Path | None:
    configured = os.environ.get("SPARROW_TV_APP")
    for path in (Path(configured),) if configured else CANDIDATES:
        if path.is_file():
            return path
    return None


def app_version(apk: Path | None) -> int | None:
    for path in ((apk.parent / "VERSION") if apk else None, ROOT / "android-tv/VERSION"):
        try:
            return int(path.read_text().strip()) if path else None
        except (OSError, ValueError):
            continue
    return None


class TvApp:
    def __init__(self, data_dir):
        self.folder = Path(data_dir) / "tv-app"
        self.lock = threading.Lock()

    def key(self) -> tuple[bytes, bytes]:
        key, certificate = self.folder / "signing-key.pem", self.folder / "signing-cert.der"
        if not key.exists():
            self.folder.mkdir(parents=True, exist_ok=True)
            pem, der = apk_sign.new_key()
            fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(pem)
            certificate.write_bytes(der)
        return key.read_bytes(), certificate.read_bytes()

    def signed(self) -> Path:
        source = unsigned_app()
        if not source:
            raise HTTPException(404, "This server has no TV app. It comes with Sparrow's server image.")
        raw = source.read_bytes()
        name = f"sparrow-tv-{hashlib.sha256(raw).hexdigest()[:16]}.apk"
        target = self.folder / name
        with self.lock:
            if not target.exists():
                key, certificate = self.key()
                part = target.with_suffix(".part")
                part.write_bytes(apk_sign.sign(raw, key, certificate))
                part.replace(target)
                for old in self.folder.glob("sparrow-tv-*.apk"):
                    if old != target:
                        old.unlink(missing_ok=True)
        return target


def install_script(server: str) -> str:
    """The laptop's side: find or fetch adb, connect to the TV, install the
    app, let it open itself when a phone sends something, and start it with
    this server's address. POSIX sh, for a Mac or Linux laptop."""
    return SCRIPT.replace("@SERVER@", server).replace("@PACKAGE@", PACKAGE)


SCRIPT = r"""#!/bin/sh
# Sparrow on a TV: installs Sparrow's TV app on an Android TV, Google TV or
# Fire TV on this network, from this computer.
#
#   curl -fsSL @SERVER@/api/v1/tv/install.sh | sh -s <the TV's address>
#
# First, on the TV: Settings > Device Preferences > About, press OK on Build
# seven times; then Developer options > USB debugging on. The TV's address is
# under Settings > Network & Internet > your Wi-Fi.
set -eu
SERVER='@SERVER@'
PACKAGE='@PACKAGE@'
TV="${1:-}"
HOME_DIR="${HOME:-/tmp}/.sparrow-tv"
mkdir -p "$HOME_DIR"
say() { printf '%s\n' "$*"; }
ask() { printf '%s' "$1" > /dev/tty; read -r REPLY < /dev/tty; }

# adb: Android's own tool for installing apps over the network.
if command -v adb >/dev/null 2>&1; then
  ADB=adb
else
  ADB="$HOME_DIR/platform-tools/adb"
  if [ ! -x "$ADB" ]; then
    case "$(uname -s)" in
      Darwin) OS=darwin ;;
      Linux) OS=linux ;;
      *) say "This script runs on a Mac or Linux. On Windows, install Android's platform tools and run: adb connect <TV>, adb install sparrow-tv.apk"; exit 1 ;;
    esac
    say "Fetching Android's install tool (adb) from Google..."
    curl -fsSL -o "$HOME_DIR/platform-tools.zip" "https://dl.google.com/android/repository/platform-tools-latest-$OS.zip"
    (cd "$HOME_DIR" && unzip -qo platform-tools.zip && rm -f platform-tools.zip)
  fi
fi

if [ -z "$TV" ]; then
  ask "The TV's address (Settings > Network & Internet > your Wi-Fi), like 192.168.1.50: "
  TV="$REPLY"
fi
case "$TV" in *:*) SERIAL="$TV" ;; *) SERIAL="$TV:5555" ;; esac

"$ADB" start-server >/dev/null 2>&1 || true
connected=no
if "$ADB" connect "$SERIAL" 2>&1 | grep -q "connected to"; then connected=yes; fi
if [ "$connected" = no ]; then
  say ""
  say "The TV didn't answer on $SERIAL. If its Developer options have Wireless debugging:"
  say "  turn it on, choose 'Pair device with pairing code', and type what it shows."
  ask "Pairing address and port shown on the TV (or press Enter to stop): "
  [ -n "$REPLY" ] || exit 1
  PAIR="$REPLY"
  ask "Pairing code: "
  "$ADB" pair "$PAIR" "$REPLY"
  ask "Now the address and port under 'IP address & Port' on that screen: "
  SERIAL="$REPLY"
  "$ADB" connect "$SERIAL" | grep -q "connected to" || { say "Couldn't connect to the TV at $SERIAL."; exit 1; }
fi

say "Connected. If the TV asks 'Allow debugging?', tick Always allow and press OK."
tries=0
until [ "$("$ADB" -s "$SERIAL" get-state 2>/dev/null || true)" = device ]; do
  tries=$((tries + 1))
  [ "$tries" -lt 90 ] || { say "The TV didn't allow it. Run this again and press OK on the TV."; exit 1; }
  sleep 1
done

APK="$HOME_DIR/sparrow-tv.apk"
say "Downloading Sparrow's TV app from your Sparrow..."
curl -fsSL -o "$APK" "$SERVER/api/v1/tv/sparrow-tv.apk"
say "Installing it on the TV..."
if ! out="$("$ADB" -s "$SERIAL" install -r "$APK" 2>&1)"; then
  case "$out" in
    *UPDATE_INCOMPATIBLE*|*signatures*|*VERSION_DOWNGRADE*)
      say "Replacing the Sparrow TV app already on this TV."
      "$ADB" -s "$SERIAL" uninstall "$PACKAGE" >/dev/null 2>&1 || true
      "$ADB" -s "$SERIAL" install "$APK" ;;
    *) say "$out"; exit 1 ;;
  esac
fi
# Open by itself when a phone sends something, update itself, and keep listening.
"$ADB" -s "$SERIAL" shell appops set "$PACKAGE" SYSTEM_ALERT_WINDOW allow >/dev/null 2>&1 || true
"$ADB" -s "$SERIAL" shell appops set "$PACKAGE" REQUEST_INSTALL_PACKAGES allow >/dev/null 2>&1 || true
"$ADB" -s "$SERIAL" shell dumpsys deviceidle whitelist "+$PACKAGE" >/dev/null 2>&1 || true
"$ADB" -s "$SERIAL" shell am start -n "$PACKAGE/.MainActivity" --es server "$SERVER" >/dev/null
"$ADB" disconnect "$SERIAL" >/dev/null 2>&1 || true
say ""
say "Done. Sparrow is open on the TV and shows a code."
say "Scan it with your phone, or enter it in Sparrow: Play on TV > Connect a TV."
say "You can turn the TV's Developer options off again."
"""


def install_tv_app(app, storage):
    tv_app = TvApp(storage.data_dir)
    router = APIRouter(prefix="/api/v1/tv")

    def server(request: Request) -> str:
        """The address this was fetched from: the one the TV will use."""
        base = f"{request.url.scheme}://{request.url.netloc}"
        if not re.fullmatch(r"https?://[A-Za-z0-9.\-]+(:\d+)?|https?://\[[0-9a-fA-F:]+\](:\d+)?", base):
            raise HTTPException(400, "Open this from Sparrow's own address.")
        return base

    @router.get("/app")
    def version():
        apk = unsigned_app()
        return {"version": app_version(apk) if apk else None, "url": "/api/v1/tv/sparrow-tv.apk"}

    @router.get("/sparrow-tv.apk")
    def download():
        return FileResponse(
            tv_app.signed(),
            media_type="application/vnd.android.package-archive",
            filename="sparrow-tv.apk",
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/install.sh")
    def script(request: Request):
        return PlainTextResponse(
            install_script(server(request)),
            media_type="text/x-shellscript",
            headers={"Cache-Control": "no-store"},
        )

    app.include_router(router)
    app.state.tv_app = tv_app
    return tv_app

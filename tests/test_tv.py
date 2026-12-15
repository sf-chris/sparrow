"""Playing on a TV with Sparrow's TV app: connected by code, sent from the phone.

No TV is involved: the app's side is driven through its API, as the app
(android-tv/) calls it. The APK signing is checked against Android's own
verifier when the build tools are on this machine.
"""

import asyncio
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
from fastapi import FastAPI

from backend.agents import apk_sign
from backend.agents import screens as screens_module
from backend.agents import tv_app as tv_app_module
from backend.agents.account_api import COOKIE, install_accounts
from backend.agents.catalogue import Catalogue
from backend.agents.node_executor import executable, probe_file
from backend.agents.nodes import Nodes
from backend.agents.playback import install_playback
from backend.agents.screens import install_screens
from backend.agents.tv_app import install_tv_app
from backend.models import LibraryItem, MediaType, SparrowConfig
from backend.storage import Storage
from tests.test_playback import make_video


class ScreenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if not executable("ffmpeg") or not executable("ffprobe"):
            self.skipTest("Packaged media tools required")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.library = self.root / "library"
        self.library.mkdir()
        self.storage = Storage(str(self.root / "server"))
        await self.storage.load_all()
        await self.storage.save_config(
            SparrowConfig(library_dir=str(self.library), staging_dir=str(self.root / "incoming"))
        )
        self.app = FastAPI()
        waits = patch.object(screens_module, "WAIT_SECONDS", 1)
        waits.start()
        self.addCleanup(waits.stop)
        self.accounts = install_accounts(self.app, self.storage, lambda: None)
        self.owner = self.accounts.create_user("owner", "fixture-password-123", "Owner", bootstrap=True)
        self.nodes = Nodes(self.storage, lambda: None)
        self.catalogue = Catalogue(self.storage, self.nodes)
        playback = install_playback(self.app, self.storage, self.accounts, self.nodes, self.catalogue)
        self.screens = install_screens(self.app, self.accounts, self.catalogue, playback)
        self.source = await make_video(self.library, seconds=12)
        await self.storage.add_library_item(
            LibraryItem(id="movie", title="Fixture", media_type=MediaType.MOVIE, path=str(self.source))
        )
        self.asset = self.catalogue.save_asset("movie", "local", "library", "fixture.mp4", await probe_file(self.source))
        self.phone = self.browser(self.owner)
        # The TV app sends this header too; the TV routes don't need it.
        self.tv = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")

    def browser(self, user):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
            headers={"X-Sparrow-Request": "1"},
            cookies={COOKIE: self.accounts.new_session(user["id"])},
        )

    async def asyncTearDown(self):
        await self.phone.aclose()
        await self.tv.aclose()
        self.temp.cleanup()

    async def open_tv(self):
        response = await self.tv.post(
            "/api/v1/screen/start",
            json={"abilities": {"video": ["h264", "hevc", "mpeg2"], "model": "4KTV-JUP", "app": 1}},
        )
        self.assertEqual(response.status_code, 200, response.text)
        opened = response.json()
        self.tv.headers["Authorization"] = "Screen " + opened["token"]
        return opened

    async def pair(self, code, name="Mum's TV"):
        response = await self.phone.post("/api/v1/screens/pair", json={"code": code, "name": name})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    async def test_connect_by_code_play_from_the_resume_point_and_save_the_place(self):
        opened = await self.open_tv()
        self.assertEqual(len(opened["code"]), 6)
        self.assertEqual(opened["people"], [])
        # The code reads loosely: lower case, spaces and a dash are fine.
        loose = opened["code"][:3].lower() + " - " + opened["code"][3:]
        screen_id = await self.pair(loose)
        welcome = (await self.tv.get("/api/v1/screen/wait", params={"after": 0})).json()
        self.assertEqual(welcome["people"], ["Owner"])
        self.assertNotEqual(welcome["code"], opened["code"])  # A code works once.
        listed = (await self.phone.get("/api/v1/screens")).json()["screens"]
        self.assertEqual([(s["name"], s["online"]) for s in listed], [("Mum's TV", True)])
        # What the TV said it decodes, kept to the codecs Sparrow knows.
        self.assertEqual((listed[0]["video"], listed[0]["model"]), (["h264", "hevc"], "4KTV-JUP"))
        # The phone starts a session for the TV from the saved place, then sends it.
        with self.accounts.connect() as db:
            db.execute(
                "INSERT INTO watch_state VALUES (?, ?, 4, 12, 0, ?, 'earlier', 0)",
                (self.owner["id"], self.asset, time.time()),
            )
        session = (
            await self.phone.post("/api/v1/playback", json={"asset_id": self.asset, "supported_video": listed[0]["video"]})
        ).json()
        self.assertEqual(session["position"], 4)
        waiting = asyncio.create_task(self.tv.get("/api/v1/screen/wait", params={"after": welcome["seq"]}))
        await asyncio.sleep(0.05)
        played = await self.phone.post(
            f"/api/v1/screens/{screen_id}/play",
            json={"session_id": session["id"], "subtitle": session["subtitles"][0]["index"]},
        )
        self.assertEqual(played.status_code, 200, played.text)
        self.assertEqual(played.json()["current"]["title"], "Fixture")
        self.assertEqual(played.json()["state"]["state"], "loading")
        command = (await waiting).json()["commands"][-1]
        self.assertEqual(command["type"], "play")
        self.assertEqual((command["position"], command["autoplay"]), (4, True))
        self.assertTrue(command["url"].startswith("/api/v1/cast/") and command["url"].endswith("/media"))
        self.assertEqual(command["content_type"], "video/mp4")
        # The TV fetches the video and subtitles with no sign-in.
        media = await self.tv.get(command["url"], headers={"Range": "bytes=0-99"})
        self.assertEqual(media.status_code, 206)
        self.assertIn("WEBVTT", (await self.tv.get(command["subtitles"][0]["url"])).text)
        # A page opened on the phone meanwhile takes progress over...
        here = (await self.phone.post("/api/v1/playback", json={"asset_id": self.asset})).json()
        self.assertNotEqual(here["id"], session["id"])
        # ...but the TV's reports still save the place, and the remote shows them.
        report = await self.tv.post("/api/v1/screen/state", json={
            "state": "playing", "position": 9, "duration": 12, "session_id": session["id"], "subtitle": 0})
        self.assertTrue(report.json()["saved"])
        self.assertEqual(self.catalogue.asset(self.owner, self.asset)["watch"]["position"], 9)
        remote = (await self.phone.get(f"/api/v1/screens/{screen_id}")).json()
        self.assertEqual(remote["state"]["state"], "playing")
        self.assertGreaterEqual(remote["state"]["position"], 9)  # Moved on since the report.
        self.assertEqual(remote["current"]["asset_id"], self.asset)
        self.assertEqual(remote["playing"]["title"], "Fixture")
        # A report for another session saves nothing.
        stray = await self.tv.post("/api/v1/screen/state", json={"state": "playing", "position": 2, "session_id": "x"})
        self.assertFalse(stray.json()["saved"])
        self.assertEqual(self.catalogue.asset(self.owner, self.asset)["watch"]["position"], 9)
        # Controls reach the TV in order.
        for action in (
            {"action": "pause"},
            {"action": "seek", "position": 7},
            {"action": "subtitle", "index": -1},
            {"action": "mute", "muted": True},
        ):
            reply = await self.phone.post(f"/api/v1/screens/{screen_id}/control", json=action)
            self.assertEqual(reply.status_code, 200, reply.text)
        self.assertEqual(reply.json()["state"]["muted"], True)
        queued = (await self.tv.get("/api/v1/screen/wait", params={"after": command["seq"]})).json()["commands"]
        self.assertEqual([c["type"] for c in queued], ["pause", "seek", "subtitle", "mute"])
        self.assertEqual((queued[1]["position"], queued[2]["index"], queued[3]["muted"]), (7, -1, True))
        self.assertEqual(
            (await self.phone.post(f"/api/v1/screens/{screen_id}/control", json={"action": "volume"})).status_code,
            422,
        )
        # Finishing marks it watched.
        await self.tv.post("/api/v1/screen/state", json={"state": "ended", "position": 12, "session_id": session["id"]})
        self.assertTrue(self.catalogue.asset(self.owner, self.asset)["watch"]["watched"])

    async def test_a_play_waits_while_the_tv_is_away(self):
        opened = await self.open_tv()
        screen_id = await self.pair(opened["code"])
        self.screens.state_of(screen_id)["seen"] = 0
        with self.accounts.connect() as db:
            db.execute("UPDATE screens SET last_seen=0")
        session = (await self.phone.post("/api/v1/playback", json={"asset_id": self.asset})).json()
        played = (await self.phone.post(f"/api/v1/screens/{screen_id}/play", json={"session_id": session["id"]})).json()
        self.assertEqual(played["state"]["state"], "waiting")
        self.assertFalse(played["online"])
        # The app comes back later (same key, remembered) and picks the play up.
        again = await self.tv.post("/api/v1/screen/start", json={"token": self.tv.headers["Authorization"][7:]})
        self.assertNotIn("token", again.json())
        commands = (await self.tv.get("/api/v1/screen/wait", params={"after": 0})).json()["commands"]
        self.assertEqual(commands[-1]["type"], "play")

    async def test_guardrails(self):
        opened = await self.open_tv()
        # No key, no TV API; and a phone can't use another person's TV.
        self.assertEqual((await self.tv.get("/api/v1/screen/wait", headers={"Authorization": "Screen nope"})).status_code, 401)
        screen_id = await self.pair(opened["code"])
        invitation = self.accounts.invite("viewer", [])
        viewer = self.accounts.create_user("viewer", "fixture-password-456", "Viewer", invitation=invitation)
        async with self.browser(viewer) as other:
            self.assertEqual((await other.get(f"/api/v1/screens/{screen_id}")).status_code, 404)
            self.assertEqual((await other.get("/api/v1/screens")).json()["screens"], [])
            session = (await self.phone.post("/api/v1/playback", json={"asset_id": self.asset})).json()
            self.assertEqual(
                (await other.post(f"/api/v1/screens/{screen_id}/play", json={"session_id": session["id"]})).status_code,
                404,
            )
            # Wrong codes are limited.
            for _ in range(10):
                self.assertEqual((await other.post("/api/v1/screens/pair", json={"code": "ZZZZZZ"})).status_code, 404)
            welcome = (await self.tv.get("/api/v1/screen/wait", params={"after": 99})).json()
            self.assertEqual((await other.post("/api/v1/screens/pair", json={"code": welcome["code"]})).status_code, 429)
        # Connecting needs a signed-in phone.
        self.assertEqual((await self.tv.post("/api/v1/screens/pair", json={"code": welcome["code"]},
                                             headers={"X-Sparrow-Request": "1"})).status_code, 401)
        self.assertEqual((await self.tv.get("/api/v1/screens")).status_code, 401)
        # A forgotten TV stops saving for that person and drops from their list.
        session = (await self.phone.post("/api/v1/playback", json={"asset_id": self.asset})).json()
        await self.phone.post(f"/api/v1/screens/{screen_id}/play", json={"session_id": session["id"]})
        self.assertEqual((await self.phone.delete(f"/api/v1/screens/{screen_id}")).status_code, 200)
        report = await self.tv.post("/api/v1/screen/state", json={"state": "playing", "position": 5, "session_id": session["id"]})
        self.assertFalse(report.json()["saved"])
        self.assertEqual((await self.phone.get("/api/v1/screens")).json()["screens"], [])
        # New TVs from one address are limited.
        self.screens.made.clear()
        for _ in range(30):
            self.assertEqual((await self.tv.post("/api/v1/screen/start", json={})).status_code, 200)
        self.assertEqual((await self.tv.post("/api/v1/screen/start", json={})).status_code, 429)


def build_tools():
    home = Path(os.environ.get("ANDROID_HOME", Path.home() / "opt/android-sdk")) / "build-tools"
    found = sorted(home.glob("*/apksigner")) if home.is_dir() else []
    return found[-1].parent if found else None


def java_home():
    configured = os.environ.get("JAVA_HOME")
    for path in (configured, str(Path.home() / "opt/jdk-17")):
        if path and (Path(path) / "bin/java").exists():
            return path
    return None


class TvAppTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.storage = Storage(str(self.root / "server"))
        await self.storage.load_all()
        self.app = FastAPI()
        self.accounts = install_accounts(self.app, self.storage, lambda: None)
        self.tv_app = install_tv_app(self.app, self.storage)
        # A stand-in APK: any aligned ZIP signs the same way.
        self.unsigned = self.root / "tv" / "sparrow-tv.apk"
        self.unsigned.parent.mkdir()
        with zipfile.ZipFile(self.unsigned, "w") as apk:
            apk.writestr("AndroidManifest.xml", b"\0" * 64)
            apk.writestr("classes.dex", os.urandom(3 * 1024 * 1024), zipfile.ZIP_STORED)
        (self.unsigned.parent / "VERSION").write_text("7\n")
        env = patch.dict(os.environ, {"SPARROW_TV_APP": str(self.unsigned)})
        env.start()
        self.addCleanup(env.stop)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://192.168.1.103:8081")

    async def asyncTearDown(self):
        await self.client.aclose()
        self.temp.cleanup()

    async def test_the_app_and_its_install_script_need_no_sign_in(self):
        self.assertEqual((await self.client.get("/api/v1/tv/app")).json(), {"version": 7, "url": "/api/v1/tv/sparrow-tv.apk"})
        script = await self.client.get("/api/v1/tv/install.sh")
        self.assertEqual(script.status_code, 200)
        self.assertIn("SERVER='http://192.168.1.103:8081'", script.text)
        self.assertIn("--es server \"$SERVER\"", script.text)
        self.assertIn("appops set \"$PACKAGE\" SYSTEM_ALERT_WINDOW allow", script.text)
        sh = shutil.which("sh")
        if sh:
            checked = subprocess.run([sh, "-n"], input=script.text, text=True, capture_output=True)
            self.assertEqual(checked.returncode, 0, checked.stderr)
        # The signed app is made once, with a key made once, and kept.
        first = await self.client.get("/api/v1/tv/sparrow-tv.apk")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["content-type"], "application/vnd.android.package-archive")
        signed = first.content
        self.assertIn(apk_sign.MAGIC, signed)
        self.assertEqual((await self.client.get("/api/v1/tv/sparrow-tv.apk")).content, signed)
        key = self.root / "server" / "tv-app" / "signing-key.pem"
        self.assertEqual(key.stat().st_mode & 0o777, 0o600)
        # A new app from the image is signed with the same key, and the old copy goes.
        with zipfile.ZipFile(self.unsigned, "a") as apk:
            apk.writestr("assets/new.txt", "new")
        again = (await self.client.get("/api/v1/tv/sparrow-tv.apk")).content
        self.assertNotEqual(again, signed)
        self.assertEqual(len(list((self.root / "server" / "tv-app").glob("*.apk"))), 1)
        # Still a readable ZIP with the same entries.
        with zipfile.ZipFile(__import__("io").BytesIO(again)) as apk:
            self.assertIn("assets/new.txt", apk.namelist())

    async def test_no_app_reads_plainly(self):
        with patch.dict(os.environ, {"SPARROW_TV_APP": str(self.root / "missing.apk")}):
            missing = await self.client.get("/api/v1/tv/sparrow-tv.apk")
        self.assertEqual(missing.status_code, 404)
        self.assertIn("no TV app", missing.json()["detail"])

    def test_android_accepts_the_signature(self):
        tools, java = build_tools(), java_home()
        if not tools or not java:
            self.skipTest("Android build tools and a JDK are needed to verify")
        work = self.root / "verify"
        work.mkdir()
        (work / "AndroidManifest.xml").write_text(
            '<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="com.example.check" '
            'android:versionCode="1"><uses-sdk android:minSdkVersion="24" android:targetSdkVersion="33"/>'
            "<application/></manifest>"
        )
        platform = sorted((tools.parents[1] / "platforms").glob("android-*/android.jar"))[-1]
        env = {**os.environ, "JAVA_HOME": java, "PATH": f"{java}/bin:{os.environ['PATH']}"}
        subprocess.run([tools / "aapt2", "link", "-o", work / "raw.apk", "--manifest", work / "AndroidManifest.xml",
                        "-I", platform], check=True, env=env)
        subprocess.run([tools / "zipalign", "-f", "-p", "4", work / "raw.apk", work / "unsigned.apk"], check=True)
        pem, der = apk_sign.new_key()
        (work / "signed.apk").write_bytes(apk_sign.sign((work / "unsigned.apk").read_bytes(), pem, der))
        checked = subprocess.run([tools / "apksigner", "verify", "-v", "--min-sdk-version", "24", work / "signed.apk"],
                                 capture_output=True, text=True, env=env)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        self.assertIn("Verified using v2 scheme (APK Signature Scheme v2): true", checked.stdout)
        with self.assertRaises(ValueError):
            apk_sign.sign((work / "signed.apk").read_bytes(), pem, der)


if __name__ == "__main__":
    unittest.main()

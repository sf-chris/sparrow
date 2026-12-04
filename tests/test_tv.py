"""Playing on TVs: the TV page paired by code, and TVs a Sparrow computer sees.

No real TV is involved: the TV page is driven through its API, and Google Cast,
DLNA and the multicast replies are protocol-level fakes on this machine.
"""

import asyncio
import json
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from backend.agents import tv_devices as tvd
from backend.agents.account_api import COOKIE, install_accounts
from backend.agents.catalogue import Catalogue
from backend.agents.node_executor import Executor, NodeError, executable, probe_file
from backend.agents.nodes import Nodes
from backend.agents.playback import install_playback
from backend.agents import screens as screens_module
from backend.agents.screens import install_screens
from backend.agents.tvs import install_nearby, tv_id
from backend.models import LibraryItem, MediaType, SparrowConfig
from backend.storage import Storage
from tests.test_playback import make_video


# ─── Protocol fakes ───────────────────────────────────────────────────────────


def dns_answer(instance, name, address, port=8009, txt=None):
    """An mDNS reply with PTR, SRV, TXT and A records, using name compression."""

    def labels(value):
        return b"".join(bytes([len(p)]) + p.encode() for p in value.split(".")) + b"\0"

    def record(owner, rtype, data):
        return owner + struct.pack("!HHIH", rtype, 1, 120, len(data)) + data

    service = labels(tvd.CAST_SERVICE)
    full = labels(f"{instance}.{tvd.CAST_SERVICE}")
    host = labels(name)
    entries = b"".join(
        bytes([len(e)]) + e.encode() for e in [f"{k}={v}" for k, v in (txt or {}).items()]
    )
    body = (
        record(service, 12, full)
        + record(full, 33, struct.pack("!HHH", 0, 0, port) + host)
        + record(full, 16, entries)
        + record(host, 1, socket.inet_aton(address))
    )
    return struct.pack("!HHHHHH", 0, 0x8400, 0, 4, 0, 0) + body


class Responder:
    """Answers UDP packets on localhost, as multicast neighbours would."""

    def __init__(self, replies):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.2)
        self.address = self.sock.getsockname()
        self.replies = replies
        self.asked = []
        self.running = True
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while self.running:
            try:
                data, sender = self.sock.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                return
            self.asked.append(data)
            for reply in self.replies(data):
                self.sock.sendto(reply, sender)

    def close(self):
        self.running = False
        self.thread.join(1)
        self.sock.close()


DESCRIPTION = """<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0">
  <device>
    <deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>
    <friendlyName>[TV] Lounge</friendlyName>
    <manufacturer>Samsung Electronics</manufacturer>
    <modelName>UE55</modelName>
    <UDN>uuid:lounge-tv</UDN>
    <serviceList>
      <service><serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>
        <controlURL>/upnp/control/AVTransport1</controlURL></service>
      <service><serviceType>urn:schemas-upnp-org:service:RenderingControl:1</serviceType>
        <controlURL>/upnp/control/RenderingControl1</controlURL></service>
      <service><serviceType>urn:schemas-upnp-org:service:ConnectionManager:1</serviceType>
        <controlURL>/upnp/control/ConnectionManager1</controlURL></service>
    </serviceList>
  </device>
</root>"""


class FakeRenderer:
    """A DLNA TV's UPnP control points, over httpx's MockTransport."""

    def __init__(self, sink="http-get:*:video/mp4:*,http-get:*:audio/mpeg:*"):
        self.calls = []
        self.state = "NO_MEDIA_PRESENT"
        self.uri = ""
        self.metadata = ""
        self.position = 0
        self.volume = 20
        self.sink = sink

    def handler(self, request: httpx.Request):
        if request.method == "GET" and request.url.path == "/description.xml":
            return httpx.Response(200, text=DESCRIPTION)
        action = request.headers["soapaction"].strip('"').split("#")[1]
        body = request.content.decode()
        self.calls.append(action)

        def arg(name):
            start = body.index(f"<{name}>") + len(name) + 2
            return body[start : body.index(f"</{name}>")]

        out = ""
        if action == "SetAVTransportURI":
            self.uri, self.metadata, self.state = arg("CurrentURI"), arg("CurrentURIMetaData"), "STOPPED"
        elif action == "Play":
            self.state = "PLAYING"
        elif action == "Pause":
            self.state = "PAUSED_PLAYBACK"
        elif action == "Stop":
            if self.state == "NO_MEDIA_PRESENT":
                return httpx.Response(500, text="<s:Envelope><errorCode>701</errorCode></s:Envelope>")
            self.state = "STOPPED"
        elif action == "Seek":
            self.position = tvd.seconds_of(arg("Target"))
        elif action == "SetVolume":
            self.volume = int(arg("DesiredVolume"))
        elif action == "GetTransportInfo":
            out = f"<CurrentTransportState>{self.state}</CurrentTransportState>"
        elif action == "GetPositionInfo":
            out = (
                f"<RelTime>{tvd.clock(self.position)}</RelTime><TrackDuration>0:20:00</TrackDuration>"
                f"<TrackURI>{self.uri}</TrackURI>"
            )
        elif action == "GetVolume":
            out = f"<CurrentVolume>{self.volume}</CurrentVolume>"
        elif action == "GetProtocolInfo":
            out = f"<Source></Source><Sink>{self.sink}</Sink>"
        return httpx.Response(
            200,
            text=(
                '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
                f'<u:{action}Response xmlns:u="x">{out}</u:{action}Response></s:Body></s:Envelope>'
            ),
        )

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


class FakeCast:
    """A Chromecast's receiver and Default Media Receiver, over a socket pair."""

    def __init__(self):
        self.app = None
        self.media = None
        self.player = "IDLE"
        self.position = 0.0
        self.volume = 0.5
        self.received = []

    def client(self):
        ours, theirs = socket.socketpair()
        threading.Thread(target=self.serve, args=(theirs,), daemon=True).start()
        return tvd.CastClient("unused", sock=ours, timeout=3)

    def send(self, sock, namespace, payload, source="receiver-0"):
        sock.sendall(tvd.encode_cast(namespace, payload, source=source, destination=tvd.SENDER))

    def receiver_status(self, request_id):
        apps = [self.app] if self.app else [{"appId": "E8C28D3C", "displayName": "Backdrop", "isIdleScreen": True}]
        return {"type": "RECEIVER_STATUS", "requestId": request_id,
                "status": {"applications": apps, "volume": {"level": self.volume}}}

    def media_status(self, request_id):
        status = []
        if self.media:
            status = [{"mediaSessionId": 7, "playerState": self.player, "currentTime": self.position,
                       "media": self.media}]
        return {"type": "MEDIA_STATUS", "requestId": request_id, "status": status}

    def serve(self, sock):
        buffer = b""
        sock.settimeout(5)
        pinged = False
        try:
            while True:
                while len(buffer) < 4 or len(buffer) < 4 + struct.unpack(">I", buffer[:4])[0]:
                    chunk = sock.recv(65536)
                    if not chunk:
                        return
                    buffer += chunk
                size = struct.unpack(">I", buffer[:4])[0]
                message = tvd.decode_cast(buffer[4 : 4 + size])
                buffer = buffer[4 + size :]
                data, namespace = message["data"], message["namespace"]
                self.received.append((namespace, data.get("type"), message["destination"]))
                if not pinged:  # A heartbeat arrives mid-conversation; it must be answered.
                    pinged = True
                    self.send(sock, tvd.NS_HEARTBEAT, {"type": "PING"})
                request = data.get("requestId")
                kind = data.get("type")
                if namespace == tvd.NS_RECEIVER and kind == "GET_STATUS":
                    self.send(sock, namespace, self.receiver_status(request))
                elif namespace == tvd.NS_RECEIVER and kind == "LAUNCH":
                    self.app = {"appId": tvd.DEFAULT_MEDIA_RECEIVER, "transportId": "web-5",
                                "sessionId": "s-1", "displayName": "Default Media Receiver"}
                    self.send(sock, namespace, self.receiver_status(0))  # Launch answers unprompted.
                elif namespace == tvd.NS_RECEIVER and kind == "SET_VOLUME":
                    self.volume = data["volume"]["level"]
                    self.send(sock, namespace, self.receiver_status(request))
                elif namespace == tvd.NS_RECEIVER and kind == "STOP":
                    self.app = None
                    self.send(sock, namespace, self.receiver_status(request))
                elif namespace == tvd.NS_MEDIA:
                    if kind == "LOAD":
                        if data["media"]["contentId"].startswith("http://"):
                            self.send(sock, namespace, {"type": "LOAD_FAILED", "requestId": request}, "web-5")
                            continue
                        self.media, self.player = data["media"], "PLAYING"
                        self.position = data["currentTime"]
                        self.load = data
                    elif kind == "PAUSE":
                        self.player = "PAUSED"
                    elif kind == "PLAY":
                        self.player = "PLAYING"
                    elif kind == "SEEK":
                        self.position = data["currentTime"]
                    elif kind == "STOP":
                        self.player, self.media = "IDLE", None
                    self.send(sock, namespace, self.media_status(request), "web-5")
        except (OSError, socket.timeout):
            return
        finally:
            sock.close()


# ─── The node side: finding and driving TVs ──────────────────────────────────


class DiscoveryTests(unittest.TestCase):
    def test_cast_devices_are_found_with_names_and_speakers_are_left_out(self):
        tv = dns_answer("Chromecast-abc", "abc.local", "192.168.1.50",
                        txt={"id": "abc", "fn": "Living room TV", "md": "Chromecast", "ca": "4101"})
        speaker = dns_answer("Nest-Mini-1", "nest.local", "192.168.1.51",
                             txt={"id": "nest", "fn": "Kitchen speaker", "md": "Google Nest Mini", "ca": "2052"})
        outside = dns_answer("Odd-1", "odd.local", "8.8.8.8", txt={"id": "odd", "fn": "Not ours", "ca": "5"})
        responder = Responder(lambda data: [tv, speaker, outside])
        try:
            found = tvd.find_cast(seconds=0.6, target=responder.address)
        finally:
            responder.close()
        self.assertEqual(
            found,
            [{"kind": "cast", "id": "abc", "name": "Living room TV", "model": "Chromecast",
              "address": "192.168.1.50", "port": 8009}],
        )
        self.assertIn(b"_googlecast", responder.asked[0])

    def test_dlna_renderers_are_described_and_speakers_left_out(self):
        tv = FakeRenderer()
        reply = (
            "HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=1800\r\n"
            "LOCATION: http://192.168.1.60:9197/description.xml\r\n"
            f"ST: {tvd.RENDERER}\r\nUSN: uuid:lounge-tv::{tvd.RENDERER}\r\n\r\n"
        ).encode()
        responder = Responder(lambda data: [reply, reply] if b"M-SEARCH" in data else [])
        known = {}
        try:
            with tv.client() as client:
                found = tvd.find_dlna(seconds=0.6, target=responder.address, client=client, known=known)
                self.assertEqual(len(found), 1)
                device = found[0]
                self.assertEqual((device["name"], device["model"]), ("[TV] Lounge", "Samsung Electronics UE55"))
                self.assertEqual(
                    device["services"][tvd.AV_TRANSPORT][1], "http://192.168.1.60:9197/upnp/control/AVTransport1"
                )
                # A second look reuses what the TV described, without asking it again.
                calls = len(tv.calls)
                self.assertEqual(tvd.find_dlna(seconds=0.4, target=responder.address, client=client, known=known), found)
                self.assertEqual(len(tv.calls), calls)
            speaker = FakeRenderer(sink="http-get:*:audio/mpeg:*")
            with speaker.client() as client:
                self.assertEqual(tvd.find_dlna(seconds=0.4, target=responder.address, client=client), [])
        finally:
            responder.close()

    def test_a_description_pointing_outside_the_house_is_refused(self):
        with FakeRenderer().client() as client:
            self.assertIsNone(tvd.describe("http://93.184.216.34/description.xml", client))

    def test_only_this_servers_cast_links_reach_a_tv(self):
        self.assertEqual(
            tvd.absolute("http://192.168.1.103:8081", "/api/v1/cast/abc/media"),
            "http://192.168.1.103:8081/api/v1/cast/abc/media",
        )
        for bad in ("https://evil.example/x.mp4", "/api/v1/playback/abc/media", "/api/v1/cast/../admin"):
            with self.assertRaises(tvd.TvError):
                tvd.absolute("http://192.168.1.103:8081", bad)
        with self.assertRaises(tvd.TvError):
            tvd.absolute("", "/api/v1/cast/abc/media")


class DlnaTests(unittest.TestCase):
    def device(self):
        return {
            "kind": "dlna", "id": "uuid:lounge-tv", "name": "Lounge", "address": "192.168.1.60",
            "services": {
                tvd.AV_TRANSPORT: [tvd.AV_TRANSPORT, "http://192.168.1.60/av"],
                tvd.RENDERING: [tvd.RENDERING, "http://192.168.1.60/rc"],
            },
        }

    def test_play_from_the_resume_point_then_control(self):
        tv = FakeRenderer()
        dlna = tvd.Dlna(self.device(), tv.client())
        url = "http://192.168.1.103:8081/api/v1/cast/tok/media?x=1&y=2"
        status = dlna.play({"url": url, "mime": "video/mp4", "title": "Moneyball & more",
                            "duration": 1200, "position": 300})
        self.assertEqual(tv.uri, url.replace("&", "&amp;"))  # Escaped once inside the SOAP body.
        self.assertIn("Moneyball &amp;amp; more", tv.metadata)  # DIDL inside SOAP: escaped twice.
        self.assertIn("video/mp4", tv.metadata)
        self.assertEqual(status["state"], "playing")
        self.assertEqual(status["position"], 300)
        self.assertEqual(dlna.control("pause", {})["state"], "paused")
        self.assertEqual(dlna.control("resume", {})["state"], "playing")
        self.assertEqual(dlna.control("seek", {"position": 600})["position"], 600)
        self.assertEqual(dlna.control("volume", {"level": 0.35})["volume"], 0.35)
        self.assertEqual(dlna.control("stop", {})["state"], "stopped")
        self.assertEqual(tv.calls[:3], ["Stop", "SetAVTransportURI", "Play"])

    def test_a_refusal_reads_plainly(self):
        dlna = tvd.Dlna(self.device(), httpx.Client(transport=httpx.MockTransport(
            lambda r: httpx.Response(500, text="<x><errorDescription>Transition not available</errorDescription></x>")
        )))
        with self.assertRaisesRegex(tvd.TvError, "Transition not available"):
            dlna.control("pause", {})


class CastTests(unittest.TestCase):
    def cast(self, fake):
        cast = tvd.Cast({"kind": "cast", "id": "abc", "address": "192.168.1.50"})
        cast.client = fake.client  # A fresh conversation each time, as with a real TV.
        return cast

    def test_play_with_subtitles_from_the_resume_point_then_control(self):
        fake = FakeCast()
        cast = self.cast(fake)
        status = cast.play({
            "url": "https://home.example/api/v1/cast/tok/hls/index.m3u8", "mime": "application/vnd.apple.mpegurl",
            "title": "Severance", "episode": "S1 E2", "duration": 3000, "position": 125.5,
            "subtitle_vtt": "https://home.example/api/v1/cast/tok/subtitles/3.vtt", "subtitle_name": "English",
            "subtitle_language": "en",
        })
        self.assertEqual(status["state"], "playing")
        self.assertEqual(status["position"], 125.5)
        self.assertEqual(fake.load["media"]["hlsVideoSegmentFormat"], "mpeg2_ts")
        self.assertEqual(fake.load["media"]["metadata"]["subtitle"], "S1 E2")
        self.assertEqual(fake.load["media"]["tracks"][0]["trackContentType"], "text/vtt")
        self.assertEqual(fake.load["activeTrackIds"], [1])
        self.assertIn((tvd.NS_HEARTBEAT, "PONG", "receiver-0"), fake.received)
        self.assertIn((tvd.NS_CONNECTION, "CONNECT", "web-5"), fake.received)
        self.assertEqual(cast.control("pause", {})["state"], "paused")
        self.assertEqual(cast.control("seek", {"position": 900})["position"], 900)
        self.assertEqual(cast.control("volume", {"level": 0.2})["volume"], 0.2)
        self.assertEqual(cast.control("stop", {})["state"], "stopped")
        with self.assertRaisesRegex(tvd.TvError, "Nothing from Sparrow"):
            cast.control("pause", {})

    def test_a_refused_load_says_so(self):
        fake = FakeCast()
        with self.assertRaisesRegex(tvd.TvError, "couldn't play it"):
            self.cast(fake).play({"url": "http://192.168.1.103:8081/api/v1/cast/tok/media", "mime": "video/mp4"})

    def test_another_app_on_the_tv_is_reported(self):
        fake = FakeCast()
        fake.app = {"appId": "233637DE", "displayName": "YouTube", "transportId": "web-9"}
        status = self.cast(fake).status()
        self.assertEqual((status["state"], status["elsewhere"]), ("stopped", "YouTube"))


class OperateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.executor = Executor(Path(self.temp.name), {})
        self.device = {"kind": "cast", "id": "abc", "name": "Living room TV", "model": "Chromecast",
                       "address": "192.168.1.50", "port": 8009}

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def run_command(self, kind, args):
        return await self.executor.execute(
            {"id": f"op-{time.monotonic_ns()}", "kind": kind, "args": args, "expires": time.time() + 60}
        )

    async def test_off_unless_this_computer_looks_for_tvs(self):
        self.assertNotIn("tvs", self.executor.capabilities())
        result = await self.run_command("tv_status", {"kind": "cast", "device": "abc"})
        self.assertEqual(result, {"ok": False, "error": "This computer doesn't look for TVs."})

    async def test_reported_on_check_in_and_played_with_this_computers_server_address(self):
        self.executor.look_for_tvs = True
        self.executor.server_url = "http://192.168.1.103:8081"
        finder = self.executor.tv_finder()
        finder._look = lambda: [self.device]
        finder.refresh_soon(force=True)
        finder.wait(2)
        self.assertEqual(self.executor.capabilities()["tvs"]["tvs"], [self.device])
        fake = FakeCast()
        with patch.object(tvd.Cast, "client", lambda _self: fake.client()):
            first = await self.run_command("tv_play", {
                "kind": "cast", "device": "abc",
                "media": {"url": "/api/v1/cast/tok/media", "mime": "video/mp4", "position": 30},
                "secure_base": "https://abc.h.streamsparrow.com",
            })
            # The fake refuses http:// like a receiver that won't mix content;
            # the secure Sparrow Connect address is used instead.
            self.assertTrue(first["ok"], first)
            self.assertEqual(fake.media["contentId"], "https://abc.h.streamsparrow.com/api/v1/cast/tok/media")
            refused = await self.run_command("tv_play", {
                "kind": "cast", "device": "abc", "media": {"url": "https://elsewhere.example/a.mp4"},
            })
            self.assertFalse(refused["ok"])
            self.assertIn("Sparrow video link", refused["error"])
        unknown = await self.run_command("tv_status", {"kind": "cast", "device": "gone"})
        self.assertIn("isn't answering here", unknown["error"])

    async def test_a_tv_that_has_gone_reads_plainly(self):
        self.executor.look_for_tvs = True
        finder = self.executor.tv_finder()
        finder._look = lambda: [{**self.device, "address": "192.168.1.250", "port": 1}]
        finder.refresh_soon(force=True)
        finder.wait(2)
        with patch.object(tvd.socket, "create_connection", side_effect=ConnectionRefusedError()):
            result = await self.run_command("tv_status", {"kind": "cast", "device": "abc"})
        self.assertEqual(result["error"], "The TV isn't answering. Is it switched on?")


# ─── The server side: the TV page, pairing, and the remote ────────────────────


class ServerTests(unittest.IsolatedAsyncioTestCase):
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
        self.nearby = install_nearby(self.app, self.nodes, self.accounts, self.catalogue, playback)
        self.screens = install_screens(self.app, self.accounts, self.catalogue, playback, self.nearby)
        self.source = await make_video(self.library, seconds=12)
        await self.storage.add_library_item(
            LibraryItem(id="movie", title="Fixture", media_type=MediaType.MOVIE, path=str(self.source))
        )
        self.asset = self.catalogue.save_asset("movie", "local", "library", "fixture.mp4", await probe_file(self.source))
        self.phone = self.browser(self.owner)
        self.tv = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://testserver")

    def browser(self, user):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
            headers={"X-Sparrow-Request": "1"},
            cookies={COOKIE: self.accounts.new_session(user["id"])},
        )

    async def asyncTearDown(self):
        for task in self.nearby.watchers.values():
            task.cancel()
        await self.phone.aclose()
        await self.tv.aclose()
        self.temp.cleanup()

    async def open_tv(self):
        response = await self.tv.post("/api/v1/screen/start", json={"abilities": {"video": ["h264", "hevc"]}})
        self.assertEqual(response.status_code, 200, response.text)
        opened = response.json()
        self.tv.headers["Authorization"] = "Screen " + opened["token"]
        return opened

    async def pair(self, code, name="Mum's TV"):
        response = await self.phone.post("/api/v1/screens/pair", json={"code": code, "name": name})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    async def test_pair_by_code_play_from_the_resume_point_and_save_the_place(self):
        opened = await self.open_tv()
        self.assertEqual(len(opened["code"]), 6)
        self.assertEqual(opened["people"], [])
        # The code reads loosely: lower case, spaces and a dash are fine.
        loose = opened["code"][:3].lower() + " - " + opened["code"][3:]
        screen_id = await self.pair(loose)
        welcome = (await self.tv.get("/api/v1/screen/wait", params={"after": 0})).json()
        self.assertEqual(welcome["people"], ["Owner"])
        self.assertNotEqual(welcome["code"], opened["code"])  # A code works once.
        listed = (await self.phone.get("/api/v1/tvs")).json()
        self.assertEqual([(s["name"], s["online"]) for s in listed["paired"]], [("Mum's TV", True)])
        self.assertEqual(listed["paired"][0]["video"], ["h264", "hevc"])
        self.assertEqual(listed["addresses"]["local"], "testserver/tv")
        # The phone starts a session for the TV from the saved place, then sends it.
        with self.accounts.connect() as db:
            db.execute(
                "INSERT INTO watch_state VALUES (?, ?, 4, 12, 0, ?, 'earlier', 0)",
                (self.owner["id"], self.asset, time.time()),
            )
        session = (await self.phone.post("/api/v1/playback", json={"asset_id": self.asset})).json()
        self.assertEqual(session["position"], 4)
        waiting = asyncio.create_task(self.tv.get("/api/v1/screen/wait", params={"after": welcome["seq"]}))
        await asyncio.sleep(0.05)
        played = await self.phone.post(f"/api/v1/screens/{screen_id}/play",
                                       json={"session_id": session["id"], "subtitle": session["subtitles"][0]["index"]})
        self.assertEqual(played.status_code, 200, played.text)
        self.assertEqual(played.json()["current"]["title"], "Fixture")
        command = (await waiting).json()["commands"][-1]
        self.assertEqual(command["type"], "play")
        self.assertEqual(command["position"], 4)
        self.assertTrue(command["url"].startswith("/api/v1/cast/") and command["url"].endswith("/media"))
        # The TV fetches the video and subtitles with no sign-in.
        media = await self.tv.get(command["url"], headers={"Range": "bytes=0-99"})
        self.assertEqual(media.status_code, 206)
        self.assertIn("WEBVTT", (await self.tv.get(command["subtitles"][0]["url"])).text)
        # Its reports save the place, and the phone's remote shows them.
        report = await self.tv.post("/api/v1/screen/state", json={
            "state": "playing", "position": 9, "duration": 12, "session_id": session["id"], "subtitle": 0})
        self.assertTrue(report.json()["saved"])
        self.assertEqual(self.catalogue.asset(self.owner, self.asset)["watch"]["position"], 9)
        remote = (await self.phone.get(f"/api/v1/screens/{screen_id}")).json()
        self.assertEqual((remote["state"]["state"], remote["state"]["position"]), ("playing", 9))
        self.assertEqual(remote["current"]["asset_id"], self.asset)
        # A report for another session saves nothing.
        stray = await self.tv.post("/api/v1/screen/state", json={"state": "playing", "position": 2, "session_id": "x"})
        self.assertFalse(stray.json()["saved"])
        self.assertEqual(self.catalogue.asset(self.owner, self.asset)["watch"]["position"], 9)
        # Controls reach the TV in order.
        for action in ({"action": "pause"}, {"action": "seek", "position": 7}, {"action": "subtitle", "index": -1}):
            self.assertEqual((await self.phone.post(f"/api/v1/screens/{screen_id}/control", json=action)).status_code, 200)
        queued = (await self.tv.get("/api/v1/screen/wait", params={"after": command["seq"]})).json()["commands"]
        self.assertEqual([c["type"] for c in queued], ["pause", "seek", "subtitle"])
        self.assertEqual((queued[1]["position"], queued[2]["index"]), (7, -1))
        # Finishing marks it watched.
        await self.tv.post("/api/v1/screen/state", json={"state": "ended", "position": 12, "session_id": session["id"]})
        self.assertTrue(self.catalogue.asset(self.owner, self.asset)["watch"]["watched"])

    async def test_a_play_waits_for_the_tv_page_to_open(self):
        opened = await self.open_tv()
        screen_id = await self.pair(opened["code"])
        self.screens.state_of(screen_id)["seen"] = 0
        with self.accounts.connect() as db:
            db.execute("UPDATE screens SET last_seen=0")
        session = (await self.phone.post("/api/v1/playback", json={"asset_id": self.asset})).json()
        played = (await self.phone.post(f"/api/v1/screens/{screen_id}/play", json={"session_id": session["id"]})).json()
        self.assertEqual(played["state"]["state"], "waiting")
        self.assertFalse(played["online"])
        # The TV page opens later (same key, remembered) and picks the play up.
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
        # Pairing needs a signed-in phone.
        self.assertEqual((await self.tv.post("/api/v1/screens/pair", json={"code": welcome["code"]},
                                             headers={"X-Sparrow-Request": "1"})).status_code, 401)
        # A forgotten TV stops saving for that person and drops from their list.
        session = (await self.phone.post("/api/v1/playback", json={"asset_id": self.asset})).json()
        await self.phone.post(f"/api/v1/screens/{screen_id}/play", json={"session_id": session["id"]})
        self.assertEqual((await self.phone.delete(f"/api/v1/screens/{screen_id}")).status_code, 200)
        report = await self.tv.post("/api/v1/screen/state", json={"state": "playing", "position": 5, "session_id": session["id"]})
        self.assertFalse(report.json()["saved"])
        self.assertEqual((await self.phone.get("/api/v1/tvs")).json()["paired"], [])
        # New TVs from one address are limited.
        self.screens.made.clear()
        for _ in range(30):
            self.assertEqual((await self.tv.post("/api/v1/screen/start", json={})).status_code, 200)
        self.assertEqual((await self.tv.post("/api/v1/screen/start", json={})).status_code, 429)

    async def test_tvs_a_computer_sees_are_listed_played_and_followed(self):
        device = {"kind": "dlna", "id": "uuid:lounge-tv", "name": "Lounge TV", "model": "Samsung"}
        computer = {"id": "node-1", "name": "antivac", "online": True, "disabled": False,
                    "capabilities": {"tvs": {"tvs": [device], "looked": time.time(), "problem": ""}}}
        calls = []
        position = {"value": 4.0}

        original = self.nodes.execute

        async def execute(node_id, kind, args=None, **options):
            if not kind.startswith("tv_"):
                return await original(node_id, kind, args, **options)
            calls.append((node_id, kind, args))
            token = "/api/v1/cast/" + self.screens.cast_token(session["id"])
            return {"state": "playing", "position": position["value"], "duration": 12, "volume": 0.2,
                    "uri": "http://192.168.1.103:8081" + token + "/media"}

        with patch.object(self.nodes, "list", lambda: [computer]), patch.object(self.nodes, "execute", execute):
            listed = (await self.phone.get("/api/v1/tvs")).json()["nearby"]
            key = tv_id("node-1", "dlna", "uuid:lounge-tv")
            self.assertEqual(listed, [{"id": key, "name": "Lounge TV", "kind": "Smart TV (DLNA)",
                                       "computer": "antivac", "playing": None}])
            session = (await self.phone.post("/api/v1/playback", json={"asset_id": self.asset})).json()
            played = await self.phone.post(f"/api/v1/tvs/nearby/{key}/play", json={"session_id": session["id"]})
            self.assertEqual(played.status_code, 200, played.text)
            node_id, kind, args = calls[-1]
            self.assertEqual((node_id, kind, args["kind"], args["device"]), ("node-1", "tv_play", "dlna", "uuid:lounge-tv"))
            self.assertTrue(args["media"]["url"].startswith("/api/v1/cast/"))
            self.assertEqual(args["media"]["mime"], "video/mp4")
            self.assertNotIn("subtitle_vtt", args["media"])  # DLNA TVs take no separate subtitles.
            # Following the TV saves the place even with the phone asleep.
            position["value"] = 8.0
            self.nearby.playing[key]["status"]["updated"] = 0
            status = (await self.phone.get(f"/api/v1/tvs/nearby/{key}")).json()
            self.assertEqual(status["state"]["position"], 8.0)
            self.assertEqual(self.catalogue.asset(self.owner, self.asset)["watch"]["position"], 8.0)
            stopped = (await self.phone.post(f"/api/v1/tvs/nearby/{key}/control", json={"action": "stop"})).json()
            self.assertIsNone(stopped["current"])
            self.assertEqual(calls[-1][2]["action"], "stop")
        # Someone without access to that computer doesn't see its TVs.
        invitation = self.accounts.invite("viewer", ["elsewhere"])
        viewer = self.accounts.create_user("viewer", "fixture-password-456", "Viewer", invitation=invitation)
        with patch.object(self.nodes, "list", lambda: [computer]):
            async with self.browser(viewer) as other:
                self.assertEqual((await other.get("/api/v1/tvs")).json()["nearby"], [])


if __name__ == "__main__":
    unittest.main()

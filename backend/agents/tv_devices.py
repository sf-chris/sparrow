"""TVs on this computer's network, and playing Sparrow's video on them.

Sparrow finds TVs itself and tells them what to play, so the phone is only a
remote. That works from any browser, including Chrome on an iPhone, which can't
cast a web page (every iPhone browser can only AirPlay).

Found and driven with the standard library and httpx, nothing installed:

- Google Cast (Chromecast, Google TV, Android TV, TVs with Cast built in):
  found by multicast DNS (``_googlecast._tcp``), driven over Cast's own protocol
  (TLS to port 8009, length-prefixed protobuf frames that carry JSON) with
  Google's Default Media Receiver.
- DLNA renderers (most Samsung, LG, Sony, Panasonic, Philips, Hisense and TCL
  smart TVs): found by SSDP, driven with UPnP AVTransport and RenderingControl.

AirPlay is left to the phone: Safari and Chrome on an iPhone AirPlay already,
and AirPlay 2 receivers need a pairing a server can't do quietly.

Guardrail: a computer only drives a TV it found itself, on its own network, and
only hands it this Sparrow server's cast links.
"""

from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import os
import re
import socket
import ssl
import struct
import threading
import time
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlsplit

import httpx

MDNS = ("224.0.0.251", 5353)
SSDP = ("239.255.255.250", 1900)
CAST_SERVICE = "_googlecast._tcp.local"
RENDERER = "urn:schemas-upnp-org:device:MediaRenderer:1"
LOOK_EVERY = 60.0  # Seconds between looks while someone is about.
FORGET_AFTER = 15 * 60.0  # A TV that stops answering (asleep, unplugged) drops off.
DESCRIPTION_LIMIT = 256 * 1024

# Google Cast
DEFAULT_MEDIA_RECEIVER = "CC1AD845"
NS_CONNECTION = "urn:x-cast:com.google.cast.tp.connection"
NS_HEARTBEAT = "urn:x-cast:com.google.cast.tp.heartbeat"
NS_RECEIVER = "urn:x-cast:com.google.cast.receiver"
NS_MEDIA = "urn:x-cast:com.google.cast.media"
SENDER = "sender-sparrow"
CAST_VIDEO_OUT = 1  # Bit in the "ca" capabilities of a Cast device with a screen.
CAST_ERRORS = ("LOAD_FAILED", "LOAD_CANCELLED", "INVALID_REQUEST", "LAUNCH_ERROR", "INVALID_PLAYER_STATE")

# UPnP
AV_TRANSPORT = "urn:schemas-upnp-org:service:AVTransport:1"
RENDERING = "urn:schemas-upnp-org:service:RenderingControl:1"
CONNECTIONS = "urn:schemas-upnp-org:service:ConnectionManager:1"
DLNA_FLAGS = "DLNA.ORG_OP=01;DLNA.ORG_CI=0;DLNA.ORG_FLAGS=01700000000000000000000000000000"


class TvError(Exception):
    """Something a person can read: the TV didn't answer, said no, or moved."""


def private_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.version == 4 and (ip.is_private or ip.is_link_local) and not ip.is_loopback


# ─── Multicast DNS (Google Cast) ─────────────────────────────────────────────


def _labels(name: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in name.strip(".").split(".")) + b"\0"


def dns_query(name: str, rtype: int = 12) -> bytes:
    """One question, asked from an ordinary port, so the answer comes back to us
    alone (a "legacy unicast" query; RFC 6762 §6.7)."""
    return struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0) + _labels(name) + struct.pack("!HH", rtype, 1)


def _read_name(data: bytes, offset: int) -> tuple[str, int]:
    labels, end, hops = [], None, 0
    while True:
        if offset >= len(data):
            raise ValueError("Truncated name")
        length = data[offset]
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(data) or hops > 32:
                raise ValueError("Bad pointer")
            if end is None:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | data[offset + 1]
            hops += 1
            continue
        offset += 1
        if length == 0:
            break
        labels.append(data[offset : offset + length].decode("utf-8", "replace"))
        offset += length
    return ".".join(labels), end if end is not None else offset


def parse_dns(data: bytes) -> list[tuple[str, int, object]]:
    """(name, type, value) for the PTR, SRV, TXT and A records in a reply."""
    if len(data) < 12:
        return []
    _, _, questions, answers, authority, additional = struct.unpack("!HHHHHH", data[:12])
    offset, out = 12, []
    try:
        for _ in range(questions):
            _, offset = _read_name(data, offset)
            offset += 4
        for _ in range(answers + authority + additional):
            name, offset = _read_name(data, offset)
            rtype, _, _, length = struct.unpack("!HHIH", data[offset : offset + 10])
            offset += 10
            start, offset = offset, offset + length
            if offset > len(data):
                break
            if rtype == 12:
                value = _read_name(data, start)[0]
            elif rtype == 33 and length >= 7:
                port = struct.unpack("!H", data[start + 4 : start + 6])[0]
                value = (port, _read_name(data, start + 6)[0])
            elif rtype == 16:
                value, i = {}, start
                while i < offset:
                    size = data[i]
                    entry = data[i + 1 : i + 1 + size].decode("utf-8", "replace")
                    i += 1 + size
                    key, _, val = entry.partition("=")
                    if key:
                        value[key.lower()] = val
            elif rtype == 1 and length == 4:
                value = socket.inet_ntoa(data[start:offset])
            else:
                continue
            out.append((name, rtype, value))
    except (ValueError, struct.error, IndexError):
        pass  # Keep what parsed: one odd record shouldn't hide a TV.
    return out


def _udp(timeout: float) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
    sock.bind(("", 0))
    sock.settimeout(timeout)
    return sock


def _gather(sock: socket.socket, packets: list[bytes], target, seconds: float):
    """Send the packets (twice: UDP drops), then collect replies until time's up."""
    replies = []
    for attempt in range(2):
        for packet in packets:
            try:
                sock.sendto(packet, target)
            except OSError:
                pass
        end = time.monotonic() + seconds / 2
        while time.monotonic() < end:
            try:
                data, sender = sock.recvfrom(9000)
            except socket.timeout:
                continue
            except OSError:
                break
            replies.append((data, sender[0]))
    return replies


def find_cast(seconds: float = 2.0, target=MDNS) -> list[dict]:
    """Cast devices with a screen that answer on this network."""
    records, senders = [], {}
    with _udp(0.25) as sock:
        for data, sender in _gather(sock, [dns_query(CAST_SERVICE)], target, seconds):
            for record in parse_dns(data):
                records.append(record)
                senders.setdefault(record[0].lower(), sender)
        instances = [v for n, t, v in records if t == 12 and n.lower() == CAST_SERVICE]
        known = {(n.lower(), t) for n, t, _ in records}
        missing = [i for i in instances if (i.lower(), 33) not in known or (i.lower(), 16) not in known]
        if missing:  # Some answer the question alone; ask for the rest.
            asks = [dns_query(i, 33) for i in missing] + [dns_query(i, 16) for i in missing]
            for data, sender in _gather(sock, asks, target, 1.0):
                for record in parse_dns(data):
                    records.append(record)
                    senders.setdefault(record[0].lower(), sender)
    srv = {n.lower(): v for n, t, v in records if t == 33}
    txt = {n.lower(): v for n, t, v in records if t == 16}
    hosts = {n.lower(): v for n, t, v in records if t == 1}
    devices = []
    for instance in dict.fromkeys(instances):
        key = instance.lower()
        info = txt.get(key) or {}
        port, host = srv.get(key, (8009, ""))
        address = hosts.get(host.lower()) or senders.get(key) or ""
        if not info.get("id") or not private_address(address):
            continue
        try:
            screen = int(info.get("ca", "1")) & CAST_VIDEO_OUT
        except ValueError:
            screen = 1
        if not screen or info.get("md", "").lower() == "google cast group":
            continue  # Speakers and speaker groups have nothing to show on.
        devices.append({
            "kind": "cast",
            "id": info["id"],
            "name": (info.get("fn") or instance.split(".")[0])[:80],
            "model": info.get("md", "")[:80],
            "address": address,
            "port": int(port),
        })
    return devices


# ─── SSDP and UPnP descriptions (DLNA) ───────────────────────────────────────


def msearch(st: str = RENDERER, seconds: float = 2.5, target=SSDP) -> list[dict]:
    """The SSDP replies to one search, as header dicts (lower-case names)."""
    packet = (
        "M-SEARCH * HTTP/1.1\r\n"
        f"HOST: {SSDP[0]}:{SSDP[1]}\r\n"
        'MAN: "ssdp:discover"\r\n'
        "MX: 2\r\n"
        f"ST: {st}\r\n\r\n"
    ).encode()
    out = []
    with _udp(0.25) as sock:
        for data, sender in _gather(sock, [packet], target, seconds):
            lines = data.decode("utf-8", "replace").split("\r\n")
            if not lines or " 200 " not in lines[0] + " ":
                continue
            headers = {"sender": sender}
            for line in lines[1:]:
                name, sep, value = line.partition(":")
                if sep:
                    headers[name.strip().lower()] = value.strip()
            if headers.get("location"):
                out.append(headers)
    return out


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def describe(location: str, client: httpx.Client) -> dict | None:
    """A renderer's name and control addresses, from its UPnP description."""
    host = urlsplit(location).hostname or ""
    if not private_address(host):
        return None
    response = client.get(location, timeout=4)
    if response.status_code != 200 or len(response.content) > DESCRIPTION_LIMIT:
        return None
    root = ET.fromstring(response.content)
    base = next((e.text for e in root.iter() if _local(e.tag) == "URLBase" and e.text), None) or location
    device = next((e for e in root.iter() if _local(e.tag) == "device"), None)
    if device is None:
        return None

    def text(element, name):
        found = next((c for c in element if _local(c.tag) == name), None)
        return (found.text or "").strip() if found is not None else ""

    services = {}
    for service in (e for e in root.iter() if _local(e.tag) == "service"):
        kind = text(service, "serviceType")
        for wanted in (AV_TRANSPORT, RENDERING, CONNECTIONS):
            family = wanted.rsplit(":", 1)[0]
            if kind.startswith(family + ":") and wanted not in services:
                url = urljoin(base, text(service, "controlURL"))
                if private_address(urlsplit(url).hostname or ""):
                    services[wanted] = (kind, url)
    if AV_TRANSPORT not in services or not text(device, "UDN"):
        return None
    maker, model = text(device, "manufacturer"), text(device, "modelName")
    return {
        "kind": "dlna",
        "id": text(device, "UDN")[:120],
        "name": (text(device, "friendlyName") or model or "TV")[:80],
        "model": " ".join(p for p in (maker, model) if p)[:80],
        "address": host,
        "services": {k: list(v) for k, v in services.items()},
    }


def find_dlna(
    seconds: float = 2.5, target=SSDP, client: httpx.Client | None = None, known: dict | None = None
) -> list[dict]:
    """DLNA renderers that play video and answer on this network. ``known`` keeps
    what each address described before, so a TV isn't asked again every look."""
    devices, seen = [], set()
    known = {} if known is None else known
    own = client is None
    client = client or httpx.Client(follow_redirects=False)
    try:
        for reply in msearch(RENDERER, seconds, target):
            location = reply["location"]
            if location in seen:
                continue
            seen.add(location)
            cached = known.get(location)
            if cached and time.time() - cached[1] < FORGET_AFTER * 2:
                device = cached[0]
            else:
                try:
                    device = describe(location, client)
                    if device and not _shows_video(device, client):
                        device = None  # A speaker: nothing to watch on it.
                except (httpx.HTTPError, ET.ParseError, ValueError):
                    continue
                known[location] = (device, time.time())
            if device and not any(d["id"] == device["id"] for d in devices):
                devices.append(device)
    finally:
        if own:
            client.close()
    return devices


def _shows_video(device: dict, client: httpx.Client) -> bool:
    service = device["services"].get(CONNECTIONS)
    if not service:
        return True
    try:
        sink = soap(client, service, "GetProtocolInfo", {}).get("Sink", "")
    except (TvError, httpx.HTTPError, ET.ParseError):
        return True  # Can't tell: show it rather than hide a TV.
    return not sink or "video/" in sink or "application/vnd.apple.mpegurl" in sink


# ─── UPnP control ────────────────────────────────────────────────────────────


def soap(client: httpx.Client, service: list | tuple, action: str, args: dict) -> dict:
    kind, url = service
    body = "".join(f"<{k}>{html.escape(str(v), quote=False)}</{k}>" for k, v in args.items())
    envelope = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action} xmlns:u="{kind}">{body}</u:{action}>'
        "</s:Body></s:Envelope>"
    )
    response = client.post(
        url,
        content=envelope.encode(),
        headers={"Content-Type": 'text/xml; charset="utf-8"', "SOAPACTION": f'"{kind}#{action}"'},
        timeout=8,
    )
    if response.status_code != 200:
        detail = ""
        try:
            root = ET.fromstring(response.content)
            detail = next((e.text for e in root.iter() if _local(e.tag) == "errorDescription" and e.text), "")
            detail = detail or next((e.text for e in root.iter() if _local(e.tag) == "errorCode" and e.text), "")
        except ET.ParseError:
            pass
        raise TvError(f"The TV said no to {action}" + (f" ({detail[:80]})." if detail else "."))
    root = ET.fromstring(response.content)
    reply = next((e for e in root.iter() if _local(e.tag) == action + "Response"), None)
    return {_local(c.tag): (c.text or "") for c in reply} if reply is not None else {}


def clock(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 3600}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}"


def seconds_of(value: str) -> float:
    match = re.fullmatch(r"(\d+):(\d{1,2}):(\d{1,2})(?:\.(\d+))?", (value or "").strip())
    if not match:
        return 0.0
    h, m, s, fraction = match.groups()
    return int(h) * 3600 + int(m) * 60 + int(s) + (float("0." + fraction) if fraction else 0.0)


def didl(media: dict) -> str:
    """What the TV shows about the video, and its address. DLNA subtitles
    (Samsung's CaptionInfoEx, SRT resources) aren't offered: Sparrow's
    subtitles are WebVTT, which DLNA TVs don't read."""
    title = html.escape(media.get("title") or "Sparrow", quote=False)
    mime = media.get("mime") or "video/mp4"
    duration = f' duration="{clock(media["duration"])}.000"' if media.get("duration") else ""
    url = html.escape(media["url"])
    parts = [
        '<DIDL-Lite xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
        'xmlns:dlna="urn:schemas-dlna-org:metadata-1-0/">',
        '<item id="sparrow" parentID="0" restricted="1">',
        f"<dc:title>{title}</dc:title>",
        "<upnp:class>object.item.videoItem</upnp:class>",
        f'<res protocolInfo="http-get:*:{mime}:{DLNA_FLAGS}"{duration}>{url}</res>',
    ]
    parts.append("</item></DIDL-Lite>")
    return "".join(parts)


DLNA_STATES = {
    "PLAYING": "playing",
    "PAUSED_PLAYBACK": "paused",
    "PAUSED_RECORDING": "paused",
    "TRANSITIONING": "loading",
    "STOPPED": "stopped",
    "NO_MEDIA_PRESENT": "stopped",
}


class Dlna:
    def __init__(self, device: dict, client: httpx.Client | None = None):
        self.device = device
        self.client = client or httpx.Client(follow_redirects=False)

    def call(self, service: str, action: str, args: dict | None = None) -> dict:
        found = self.device["services"].get(service)
        if not found:
            raise TvError("This TV doesn't offer that control.")
        return soap(self.client, found, action, {"InstanceID": 0, **(args or {})})

    def play(self, media: dict) -> dict:
        try:
            self.call(AV_TRANSPORT, "Stop")
        except TvError:
            pass  # Nothing playing yet.
        self.call(AV_TRANSPORT, "SetAVTransportURI", {"CurrentURI": media["url"], "CurrentURIMetaData": didl(media)})
        self.call(AV_TRANSPORT, "Play", {"Speed": "1"})
        position = float(media.get("position") or 0)
        if position > 5:
            # A TV seeks only once it's playing; it takes a few seconds to start.
            end = time.monotonic() + 20
            while time.monotonic() < end:
                if self.status()["state"] == "playing":
                    break
                time.sleep(0.5)
            self.seek(position)
        return self.status()

    def seek(self, position: float):
        try:
            self.call(AV_TRANSPORT, "Seek", {"Unit": "REL_TIME", "Target": clock(position)})
        except TvError:
            self.call(AV_TRANSPORT, "Seek", {"Unit": "ABS_TIME", "Target": clock(position)})

    def control(self, action: str, args: dict) -> dict:
        if action == "pause":
            self.call(AV_TRANSPORT, "Pause")
        elif action == "resume":
            self.call(AV_TRANSPORT, "Play", {"Speed": "1"})
        elif action == "seek":
            self.seek(float(args.get("position") or 0))
        elif action == "stop":
            self.call(AV_TRANSPORT, "Stop")
        elif action == "volume":
            level = round(max(0.0, min(1.0, float(args.get("level") or 0))) * 100)
            self.call(RENDERING, "SetVolume", {"Channel": "Master", "DesiredVolume": level})
        return self.status()

    def status(self) -> dict:
        state = self.call(AV_TRANSPORT, "GetTransportInfo").get("CurrentTransportState", "")
        info = self.call(AV_TRANSPORT, "GetPositionInfo")
        uri = info.get("TrackURI", "")
        if not uri:
            try:
                uri = self.call(AV_TRANSPORT, "GetMediaInfo").get("CurrentURI", "")
            except TvError:
                pass
        volume = None
        try:
            volume = int(self.call(RENDERING, "GetVolume", {"Channel": "Master"}).get("CurrentVolume", "")) / 100
        except (TvError, ValueError):
            pass
        return {
            "state": DLNA_STATES.get(state, "stopped"),
            "position": seconds_of(info.get("RelTime", "")),
            "duration": seconds_of(info.get("TrackDuration", "")),
            "volume": volume,
            "uri": uri[:500],
        }


# ─── Google Cast protocol ────────────────────────────────────────────────────


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _field(number: int, value) -> bytes:
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    data = value.encode() if isinstance(value, str) else value
    return _varint((number << 3) | 2) + _varint(len(data)) + data


def encode_cast(namespace: str, payload: dict, source: str = SENDER, destination: str = "receiver-0") -> bytes:
    """One CastMessage (protocol 0, a UTF-8 JSON payload), length-prefixed."""
    message = (
        _field(1, 0) + _field(2, source) + _field(3, destination) + _field(4, namespace)
        + _field(5, 0) + _field(6, json.dumps(payload, separators=(",", ":")))
    )
    return struct.pack(">I", len(message)) + message


def decode_cast(message: bytes) -> dict:
    out, i = {}, 0
    names = {2: "source", 3: "destination", 4: "namespace", 6: "payload"}
    while i < len(message):
        key, shift = 0, 0
        while True:
            byte = message[i]
            i += 1
            key |= (byte & 0x7F) << shift
            shift += 7
            if not byte & 0x80:
                break
        number, wire = key >> 3, key & 7
        if wire == 0:
            while message[i] & 0x80:
                i += 1
            i += 1
        elif wire == 2:
            length, shift = 0, 0
            while True:
                byte = message[i]
                i += 1
                length |= (byte & 0x7F) << shift
                shift += 7
                if not byte & 0x80:
                    break
            if number in names:
                out[names[number]] = message[i : i + length].decode("utf-8", "replace")
            i += length
        else:
            raise ValueError("Unexpected Cast field")
    try:
        out["data"] = json.loads(out.get("payload") or "{}")
    except ValueError:
        out["data"] = {}
    return out


class CastClient:
    """One short conversation with a Cast device. The video keeps playing after
    we hang up: the Default Media Receiver doesn't need its sender."""

    def __init__(self, address: str, port: int = 8009, timeout: float = 10.0, sock=None):
        self.timeout = timeout
        if sock is None:
            raw = socket.create_connection((address, port), timeout=timeout)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE  # Cast devices present their own certificate.
            sock = context.wrap_socket(raw)
        sock.settimeout(timeout)
        self.sock = sock
        self.request = 0
        self.connected = set()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def send(self, namespace: str, payload: dict, destination: str = "receiver-0"):
        self.sock.sendall(encode_cast(namespace, payload, destination=destination))

    def _exactly(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise TvError("The TV hung up.")
            data += chunk
        return data

    def receive(self) -> dict:
        while True:
            (length,) = struct.unpack(">I", self._exactly(4))
            if length > 1 << 20:
                raise TvError("The TV sent something unexpected.")
            message = decode_cast(self._exactly(length))
            if message.get("namespace") == NS_HEARTBEAT and message["data"].get("type") == "PING":
                self.send(NS_HEARTBEAT, {"type": "PONG"}, message.get("source", "receiver-0"))
                continue
            return message

    def connect(self, destination: str = "receiver-0"):
        if destination not in self.connected:
            self.send(NS_CONNECTION, {"type": "CONNECT", "origin": {}, "userAgent": "Sparrow"}, destination)
            self.connected.add(destination)

    def ask(self, namespace: str, payload: dict, destination: str = "receiver-0", until=None) -> dict:
        """Send a request and wait for its answer (or a message ``until`` accepts)."""
        self.connect(destination)
        self.request += 1
        payload = {**payload, "requestId": self.request}
        self.send(namespace, payload, destination)
        end = time.monotonic() + self.timeout
        while time.monotonic() < end:
            try:
                message = self.receive()
            except socket.timeout:
                break
            data = message["data"]
            if data.get("requestId") == self.request or (until and until(data)):
                if data.get("type") in CAST_ERRORS:
                    reason = data.get("reason") or data.get("detailedErrorCode") or data["type"]
                    raise TvError(f"The TV couldn't play it ({str(reason).replace('_', ' ').lower()}).")
                return data
        raise TvError("The TV didn't answer in time.")

    def receiver(self) -> dict:
        return self.ask(NS_RECEIVER, {"type": "GET_STATUS"}).get("status", {})

    def media_app(self, launch: bool = False) -> dict | None:
        status = self.receiver()
        app = next((a for a in status.get("applications", []) if a.get("appId") == DEFAULT_MEDIA_RECEIVER), None)
        if app or not launch:
            return app
        def launched(data):
            apps = (data.get("status") or {}).get("applications", [])
            return any(a.get("appId") == DEFAULT_MEDIA_RECEIVER and a.get("transportId") for a in apps)
        end = time.monotonic() + 25
        data = self.ask(NS_RECEIVER, {"type": "LAUNCH", "appId": DEFAULT_MEDIA_RECEIVER}, until=launched)
        while not launched(data) and time.monotonic() < end:
            data = self.receive()["data"]
            if data.get("type") == "LAUNCH_ERROR":
                raise TvError("The TV wouldn't open its video player.")
        return next(a for a in data["status"]["applications"] if a.get("appId") == DEFAULT_MEDIA_RECEIVER)

    def media_status(self, transport: str) -> dict:
        found = self.ask(NS_MEDIA, {"type": "GET_STATUS"}, transport).get("status") or []
        return found[0] if found else {}


CAST_STATES = {"PLAYING": "playing", "PAUSED": "paused", "BUFFERING": "loading", "LOADING": "loading"}


class Cast:
    def __init__(self, device: dict, client: CastClient | None = None):
        self.device = device
        self._client = client

    def client(self) -> CastClient:
        if self._client:
            return self._client
        try:
            return CastClient(self.device["address"], int(self.device.get("port") or 8009))
        except OSError as exc:
            raise TvError("The TV isn't answering. Is it switched on?") from exc

    def play(self, media: dict) -> dict:
        info = {
            "contentId": media["url"],
            "contentUrl": media["url"],
            "contentType": media.get("mime") or "video/mp4",
            "streamType": "BUFFERED",
            "metadata": {
                "metadataType": 2 if media.get("episode") else 1,
                "title": media.get("title") or "Sparrow",
                **({"subtitle": media["episode"]} if media.get("episode") else {}),
                **({"images": [{"url": media["poster"]}]} if media.get("poster") else {}),
            },
        }
        if media.get("duration"):
            info["duration"] = float(media["duration"])
        if media.get("mime") == "application/vnd.apple.mpegurl":
            info["hlsVideoSegmentFormat"] = "mpeg2_ts"
        load = {"type": "LOAD", "media": info, "autoplay": True, "currentTime": float(media.get("position") or 0)}
        if media.get("subtitle_vtt"):
            info["tracks"] = [{
                "trackId": 1, "type": "TEXT", "subtype": "SUBTITLES",
                "trackContentId": media["subtitle_vtt"], "trackContentType": "text/vtt",
                "name": media.get("subtitle_name") or "Subtitles",
                **({"language": media["subtitle_language"]} if media.get("subtitle_language") else {}),
            }]
            load["activeTrackIds"] = [1]
        with self.client() as client:
            app = client.media_app(launch=True)
            transport = app["transportId"]
            client.ask(NS_MEDIA, load, transport, until=lambda d: d.get("type") in CAST_ERRORS)
            return self._status(client)

    def control(self, action: str, args: dict) -> dict:
        with self.client() as client:
            if action == "volume":
                level = max(0.0, min(1.0, float(args.get("level") or 0)))
                client.ask(NS_RECEIVER, {"type": "SET_VOLUME", "volume": {"level": level}})
                return self._status(client)
            app = client.media_app()
            if not app:
                raise TvError("Nothing from Sparrow is playing on this TV.")
            transport = app["transportId"]
            media = client.media_status(transport)
            if not media.get("mediaSessionId"):
                raise TvError("Nothing from Sparrow is playing on this TV.")
            command = {"type": {"pause": "PAUSE", "resume": "PLAY", "seek": "SEEK", "stop": "STOP"}[action],
                       "mediaSessionId": media["mediaSessionId"]}
            if action == "seek":
                command["currentTime"] = max(0.0, float(args.get("position") or 0))
            client.ask(NS_MEDIA, command, transport)
            if action == "stop":
                try:  # Close the player too, so the TV goes back to what it shows when idle.
                    client.ask(NS_RECEIVER, {"type": "STOP", "sessionId": app.get("sessionId")})
                except TvError:
                    pass
            return self._status(client)

    def status(self) -> dict:
        with self.client() as client:
            return self._status(client)

    def _status(self, client: CastClient) -> dict:
        receiver = client.receiver()
        level = (receiver.get("volume") or {}).get("level")
        apps = receiver.get("applications") or []
        app = next((a for a in apps if a.get("appId") == DEFAULT_MEDIA_RECEIVER), None)
        out = {"state": "stopped", "position": 0.0, "duration": 0.0, "volume": level, "uri": ""}
        if not app:
            other = next((a.get("displayName") for a in apps if not a.get("isIdleScreen")), None)
            if other:
                out["elsewhere"] = str(other)[:60]
            return out
        media = client.media_status(app["transportId"])
        player = media.get("playerState", "IDLE")
        out["state"] = CAST_STATES.get(player) or ("finished" if media.get("idleReason") == "FINISHED" else "stopped")
        out["position"] = float(media.get("currentTime") or 0)
        out["duration"] = float((media.get("media") or {}).get("duration") or 0)
        out["uri"] = str((media.get("media") or {}).get("contentId") or "")[:500]
        return out


# ─── Looking for TVs, and the node's operations ──────────────────────────────


def enabled() -> bool:
    return os.getenv("SPARROW_TVS", "on").lower() not in ("0", "off", "false", "no")


class Finder:
    """The TVs this computer can see, refreshed in the background while asked."""

    def __init__(self, look=None):
        self.devices: dict[str, dict] = {}
        self.looked = 0.0
        self.problem = ""
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._described: dict = {}
        self._look = look or (lambda: find_cast() + find_dlna(known=self._described))

    def snapshot(self) -> dict:
        """For capabilities: the TVs, when we last looked, and why not, if not."""
        self.refresh_soon()
        now = time.time()
        with self._lock:
            tvs = [
                {k: v for k, v in d.items() if k not in ("seen",)}
                for d in self.devices.values()
                if now - d["seen"] < FORGET_AFTER
            ]
        return {"tvs": sorted(tvs, key=lambda d: d["name"].lower()), "looked": self.looked, "problem": self.problem}

    def refresh_soon(self, force: bool = False):
        if not enabled():
            return
        if self._thread and self._thread.is_alive():
            return
        if not force and time.time() - self.looked < LOOK_EVERY:
            return
        self._thread = threading.Thread(target=self.look, name="sparrow-tvs", daemon=True)
        self._thread.start()

    def look(self):
        try:
            found = self._look()
            self.problem = ""
        except Exception as exc:  # A look that fails waits for the next one, never loops.
            found = []
            self.problem = f"Couldn't look for TVs here ({type(exc).__name__})."
        now = time.time()
        with self._lock:
            for device in found:
                self.devices[device["kind"] + ":" + device["id"]] = {**device, "seen": now}
        self.looked = now

    def wait(self, seconds: float = 8.0):
        thread = self._thread
        if thread:
            thread.join(seconds)

    def device(self, kind: str, device_id: str) -> dict | None:
        with self._lock:
            found = self.devices.get(f"{kind}:{device_id}")
        return dict(found) if found else None


CAST_PATH = "/api/v1/cast/"


def absolute(server: str, path: str) -> str:
    """A cast link on this Sparrow server, as this computer (and so the TV beside
    it) reaches it. Anything else is refused: we only hand TVs our own links."""
    if not isinstance(path, str) or not path.startswith(CAST_PATH) or ".." in path or "\n" in path:
        raise TvError("That isn't a Sparrow video link.")
    parts = urlsplit(server or "")
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise TvError("This computer doesn't know Sparrow's address.")
    return f"{parts.scheme}://{parts.netloc}{path}"


def controller(device: dict):
    return Cast(device) if device["kind"] == "cast" else Dlna(device)


async def operate(executor, kind: str, args: dict):
    """tv_discover, tv_play, tv_control and tv_status, on the computer that sees
    the TV. Whatever goes wrong comes back as a TvError a person can read."""
    try:
        return await _operate(executor, kind, args)
    except TvError:
        raise
    except (OSError, httpx.HTTPError, ET.ParseError, ssl.SSLError) as exc:
        raise TvError("The TV isn't answering. Is it switched on?") from exc
    except (KeyError, ValueError, TypeError, struct.error, StopIteration) as exc:
        raise TvError("The TV answered in a way Sparrow doesn't understand.") from exc


async def _operate(executor, kind: str, args: dict):
    finder = executor.tv_finder()
    if kind == "tv_discover":
        finder.refresh_soon(force=True)
        await asyncio.to_thread(finder.wait, 8.0)
        return finder.snapshot()
    device = finder.device(str(args.get("kind") or ""), str(args.get("device") or ""))
    if device is None:
        # It may have changed address or only just woken: look once more.
        finder.refresh_soon(force=True)
        await asyncio.to_thread(finder.wait, 8.0)
        device = finder.device(str(args.get("kind") or ""), str(args.get("device") or ""))
    if device is None:
        raise TvError("This TV isn't answering here any more. Is it switched on?")
    tv = controller(device)
    if kind == "tv_status":
        return await asyncio.to_thread(tv.status)
    if kind == "tv_control":
        action = str(args.get("action") or "")
        if action not in ("pause", "resume", "seek", "stop", "volume"):
            raise TvError("Unknown TV control.")
        return await asyncio.to_thread(tv.control, action, args)
    if kind == "tv_play":
        media = dict(args.get("media") or {})
        server = getattr(executor, "server_url", None) or args.get("base") or ""
        secure = args.get("secure_base") or ""
        links = {k: media.get(k) for k in ("url", "subtitle_vtt") if media.get(k)}

        def build(base):
            return {**media, **{k: absolute(base, v) for k, v in links.items()}}

        try:
            return await asyncio.to_thread(tv.play, build(server))
        except TvError:
            # A Cast TV may refuse an http:// video; try the secure address.
            if device["kind"] == "cast" and secure.startswith("https://") and not server.startswith("https://"):
                return await asyncio.to_thread(tv.play, build(secure))
            raise
    raise TvError("Unknown TV operation.")

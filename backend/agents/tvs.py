"""TVs a Sparrow computer can see on its own network, played from the phone.

The at-home way to reach a TV: a computer running Sparrow Node finds Google
Cast and DLNA TVs beside it (see tv_devices.py) and reports them when it checks
in. The phone picks one; this server sends that computer the session's signed
cast links and the computer tells the TV to play them. The TV fetches the video
from the address that computer uses for this server, so it works on the TV's
network. While it plays, this server asks the TV where it is and saves the
place, so the phone can sleep and Resume still works.

The server's own built-in computer looks for TVs only when told to
(SPARROW_TVS=on, with host networking: a container's bridge network can't see
the house).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time

from fastapi import APIRouter, HTTPException, Request

from .node_executor import NodeError, canonical
from .screens import Control, Play, episode_label

WATCH_EVERY = 10.0  # Seconds between position checks while a TV plays.
WATCH_HOURS = 6
KINDS = {"cast": "Google Cast", "dlna": "Smart TV (DLNA)"}


def tv_id(node_id: str, kind: str, device: str) -> str:
    return hashlib.sha256(f"{node_id}\0{kind}\0{device}".encode()).hexdigest()[:20]


class Nearby:
    def __init__(self, nodes, accounts, catalogue, cast_token, connect=None):
        self.nodes = nodes
        self.accounts = accounts
        self.catalogue = catalogue
        self.cast_token = cast_token
        self.connect = connect
        self.playing: dict[str, dict] = {}  # tv id -> what it plays, for whom
        self.watchers: dict[str, asyncio.Task] = {}

    def found(self, user) -> list[dict]:
        out = []
        for node in self.nodes.list():
            if not node["online"] or not self.accounts.can_access(user, node["id"]):
                continue
            seen = (node.get("capabilities") or {}).get("tvs") or {}
            for device in seen.get("tvs") or []:
                if device.get("kind") not in KINDS or not device.get("id"):
                    continue
                out.append({
                    "id": tv_id(node["id"], device["kind"], device["id"]),
                    "name": str(device.get("name") or "TV")[:80],
                    "kind": KINDS[device["kind"]],
                    "computer": node.get("name") or "A Sparrow computer",
                    "node_id": node["id"],
                    "device": device,
                })
        return out

    async def mine(self, user) -> list[dict]:
        return [
            {k: v for k, v in tv.items() if k not in ("node_id", "device")}
            | {"playing": self._playing(tv["id"])}
            for tv in self.found(user)
        ]

    def _playing(self, key):
        current = self.playing.get(key)
        return {k: current.get(k) for k in ("title", "episode", "asset_id", "item_id")} if current else None

    def lookup(self, user, key):
        tv = next((t for t in self.found(user) if t["id"] == key), None)
        if not tv:
            raise HTTPException(404, "This TV isn't showing up any more. Is it switched on, and is its Sparrow computer on?")
        return tv

    async def ask(self, tv, kind, args=None, timeout=20):
        try:
            return await self.nodes.execute(
                tv["node_id"], kind,
                {"kind": tv["device"]["kind"], "device": tv["device"]["id"], **(args or {})},
                timeout=timeout,
            )
        except NodeError as exc:
            raise HTTPException(409, str(exc)) from exc

    def secure_base(self):
        status = self.connect.status() if self.connect else {}
        return status.get("address") if status.get("reachable") else ""

    async def play(self, user, key, session_id, subtitle, request: Request):
        tv = self.lookup(user, key)
        now = time.time()
        with self.accounts.connect() as db:
            session = db.execute(
                "SELECT * FROM playback_sessions WHERE id=? AND user_id=? AND closed=0 AND expires>?",
                (session_id, user["id"], now),
            ).fetchone()
        if not session:
            raise HTTPException(404, "This playback has ended. Choose Play on TV again.")
        asset = self.catalogue.asset(user, session["asset_id"])
        if not asset:
            raise HTTPException(404, "This media is no longer available to your account.")
        data = json.loads(session["data"])
        item = self.catalogue.item(user, asset["item_id"])
        token = self.cast_token(session_id)
        cast = f"/api/v1/cast/{token}"
        captions = data.get("captions") or []
        chosen = next((t for t in captions if t["index"] == subtitle), None)
        direct = data["mode"] == "direct"
        media = {
            "url": f"{cast}/media" if direct else f"{cast}/hls/index.m3u8?start={data['position']:.1f}",
            "mime": "video/mp4" if direct else "application/vnd.apple.mpegurl",
            "title": item.title if item else "Your media",
            "episode": episode_label(asset),
            "duration": data["duration"],
            "position": data["position"],
        }
        if chosen and tv["device"]["kind"] == "cast":
            media["subtitle_vtt"] = f"{cast}/subtitles/{chosen['index']}.vtt"
            media["subtitle_name"] = chosen.get("title") or "Subtitles"
            media["subtitle_language"] = chosen.get("language") or ""
        status = await self.ask(
            tv, "tv_play",
            {"media": media, "base": str(request.base_url), "secure_base": self.secure_base()},
            timeout=60,
        )
        self.playing[key] = {
            "session_id": session_id,
            "user_id": user["id"],
            "asset_id": asset["id"],
            "item_id": asset["item_id"],
            "title": media["title"],
            "episode": media["episode"],
            "token": token,
            "subtitle": chosen["index"] if chosen else -1,
            "subtitles": [
                {"index": t["index"], "label": t.get("title") or "Subtitles", "language": t.get("language") or "und"}
                for t in captions
            ] if tv["device"]["kind"] == "cast" else [],
            "sequence": 0,
            "status": {**status, "updated": time.time()},
        }
        self.watch(user, key)
        return self.describe(tv, self.playing[key])

    def describe(self, tv, current):
        status = dict((current or {}).get("status") or {"state": "stopped"})
        if current and status.get("uri") and current["token"] not in status["uri"]:
            status["state"] = "elsewhere"  # The TV moved on to something else.
        status.pop("uri", None)
        if current:
            status["subtitle"] = current["subtitle"]
            status["session_id"] = current["session_id"]
        return {
            "id": tv["id"],
            "name": tv["name"],
            "kind": tv["kind"],
            "computer": tv["computer"],
            "online": True,
            "state": status,
            "current": {k: v for k, v in current.items() if k not in ("user_id", "sequence", "token", "status")}
            if current else None,
        }

    async def refresh(self, user, key, tv=None):
        tv = tv or self.lookup(user, key)
        status = await self.ask(tv, "tv_status")
        current = self.playing.get(key)
        if current:
            current["status"] = {**status, "updated": time.time()}
            self.save(current, status)
        return tv, current

    async def status(self, user, key):
        tv = self.lookup(user, key)
        current = self.playing.get(key)
        if not current or time.time() - current["status"].get("updated", 0) > 2.5:
            tv, current = await self.refresh(user, key, tv)
        return self.describe(tv, current)

    async def control(self, user, key, body: Control, request: Request):
        tv = self.lookup(user, key)
        current = self.playing.get(key)
        if body.action == "subtitle":
            # A TV takes subtitles with the video: start again from here with the new choice.
            if not current or current["user_id"] != user["id"]:
                raise HTTPException(409, "Start playing on this TV again to change subtitles.")
            position = float(current["status"].get("position") or 0)
            await self.reposition(current, position)
            return await self.play(user, key, current["session_id"], -1 if body.index is None else body.index, request)
        args = {"action": body.action}
        if body.position is not None:
            args["position"] = body.position
        if body.level is not None:
            args["level"] = body.level
        status = await self.ask(tv, "tv_control", args)
        if current:
            current["status"] = {**status, "updated": time.time()}
            if body.action == "stop":
                self.save(current, status, final=True)
                self.playing.pop(key, None)
                current = None
        return self.describe(tv, current)

    async def reposition(self, current, position):
        """A replay starts where the TV had got to."""
        with self.accounts.connect() as db:
            row = db.execute("SELECT data FROM playback_sessions WHERE id=?", (current["session_id"],)).fetchone()
            if row:
                data = json.loads(row["data"])
                data["position"] = position
                db.execute(
                    "UPDATE playback_sessions SET data=? WHERE id=?", (canonical(data), current["session_id"])
                )

    def save(self, current, status, final=False):
        """Save the TV's place in the session that started it, as the phone would."""
        if status.get("uri") and current["token"] not in status["uri"]:
            return False
        state = status.get("state")
        if state not in ("playing", "paused", "finished") and not (final and status.get("position")):
            return False
        now = time.time()
        with self.accounts.connect() as db:
            row = db.execute(
                "SELECT asset_id, data FROM playback_sessions WHERE id=? AND user_id=? AND closed=0 AND expires>?",
                (current["session_id"], current["user_id"], now),
            ).fetchone()
            if not row:
                return False
            duration = json.loads(row["data"])["duration"]
            position = duration if state == "finished" else min(float(status.get("position") or 0), duration)
            watched = bool(state == "finished" or (duration > 0 and position / duration >= 0.95))
            current["sequence"] += 1
            cursor = db.execute(
                "UPDATE watch_state SET position=?,duration=?,watched=?,updated=?,sequence=? "
                "WHERE user_id=? AND asset_id=? AND session_id=? AND sequence<?",
                (position, duration, int(watched), now, current["sequence"], current["user_id"],
                 row["asset_id"], current["session_id"], current["sequence"]),
            )
        return cursor.rowcount == 1

    def watch(self, user, key):
        old = self.watchers.pop(key, None)
        if old:
            old.cancel()

        async def follow():
            end = time.monotonic() + WATCH_HOURS * 3600
            quiet = 0
            while time.monotonic() < end and key in self.playing:
                await asyncio.sleep(WATCH_EVERY)
                current = self.playing.get(key)
                if not current:
                    return
                try:
                    _, current = await self.refresh(user, key)
                except HTTPException:
                    quiet += 1
                    if quiet >= 6:  # A minute without an answer: the TV is off.
                        return
                    continue
                state = (current or {}).get("status", {}).get("state")
                quiet = quiet + 1 if state in ("stopped", "finished", "elsewhere") else 0
                if quiet >= 3:
                    return

        self.watchers[key] = asyncio.create_task(follow())


def install_nearby(app, nodes, accounts, catalogue, playback):
    nearby = Nearby(nodes, accounts, catalogue, playback["cast_token"], getattr(app.state, "connect", None))
    router = APIRouter(prefix="/api/v1")

    @router.post("/tvs/look")
    async def look(request: Request):
        """Look for TVs again now, on every computer this person can use."""
        user = request.state.user
        computers = [
            n for n in nodes.list()
            if n["online"] and "tvs" in (n.get("capabilities") or {}) and accounts.can_access(user, n["id"])
        ]

        async def one(node):
            try:
                found = await nodes.execute(node["id"], "tv_discover", {}, timeout=20)
            except NodeError:
                return
            if node["id"] != "local" and isinstance(found, dict):
                with accounts.connect() as db:
                    db.execute(
                        "UPDATE nodes SET capabilities=json_set(capabilities, '$.tvs', json(?)) WHERE id=?",
                        (canonical(found), node["id"]),
                    )

        await asyncio.gather(*(one(n) for n in computers))
        return {"nearby": await nearby.mine(user), "computers": len(computers)}

    @router.get("/tvs/nearby/{key}")
    async def status(key: str, request: Request):
        return await nearby.status(request.state.user, key)

    @router.post("/tvs/nearby/{key}/play")
    async def play(key: str, body: Play, request: Request):
        return await nearby.play(request.state.user, key, body.session_id, body.subtitle, request)

    @router.post("/tvs/nearby/{key}/control")
    async def control(key: str, body: Control, request: Request):
        return await nearby.control(request.state.user, key, body, request)

    app.include_router(router)
    app.state.nearby = nearby
    return nearby

"""TVs with Sparrow's TV app, connected to a person by a short code, that play
what their phone chooses.

This is how Sparrow reaches a TV anywhere (a parent's house, a holiday
place), from any phone browser and with no Sparrow computer on that network:
the TV app (android-tv/) connects out to this server, shows a code, and the
phone enters it once. From then on the phone is the remote: it asks the
server to play something on the TV, the TV hears it on its waiting request,
fetches the session's signed cast links itself and reports where it is, so
the place is saved as if the phone were playing.

Guardrails, here rather than in the app or the pages:
- A TV can only be connected from a signed-in phone, with a code that is
  shown on the TV, lasts 15 minutes and works once. Wrong codes are limited.
- A TV holds a long random key (stored only as a digest). It receives only
  the commands meant for it and can save progress only for the session it was
  told to play, and only while the person who started it is still connected.
- New TVs from one address are limited, and unconnected TVs are forgotten
  after a day; a person's TV is forgotten after 90 days unused.
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import re
import secrets
import sqlite3
import time
from collections import defaultdict, deque

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # No I, O, 0 or 1.
CODE_LENGTH = 6
CODE_SECONDS = 15 * 60
ONLINE_SECONDS = 45
WAIT_SECONDS = 25
COMMAND_SECONDS = 15 * 60  # A play sent while the TV is away waits this long.
UNUSED_DAYS = 90
UNPAIRED_SECONDS = 24 * 3600
NEW_SCREENS_PER_HOUR = 30  # From one address.
PAIR_TRIES = 10  # Wrong codes per person per 15 minutes.
PAIR_WINDOW = 15 * 60
STATES = ("idle", "loading", "playing", "paused", "stopped", "ended", "failed")
CONTROLS = ("pause", "resume", "seek", "stop", "subtitle", "mute")
VIDEO = ("h264", "hevc", "vp9", "av1")


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def clean_code(value: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (value or "").upper())


def public_address(request: Request) -> str:
    """The address a request came from, when it says where someone is (a home's
    internet address), so a TV and a phone in the same house can be matched."""
    host = request.client.host if request.client else ""
    try:
        return host if ipaddress.ip_address(host).is_global else ""
    except ValueError:
        return ""


def episode_label(asset: dict) -> str:
    if not asset.get("episode"):
        return ""
    season = asset.get("season")
    return (f"S{season} " if season is not None else "") + f"E{asset['episode']}"


class Screens:
    def __init__(self, accounts, catalogue, cast_token, poster_file):
        self.accounts = accounts
        self.catalogue = catalogue
        self.cast_token = cast_token
        self.poster_file = poster_file
        with accounts.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS screens(id TEXT PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE,
                    code TEXT UNIQUE, code_expires REAL NOT NULL DEFAULT 0, created REAL NOT NULL,
                    last_seen REAL NOT NULL, address TEXT NOT NULL DEFAULT '',
                    abilities TEXT NOT NULL DEFAULT '{}');
                CREATE TABLE IF NOT EXISTS screen_people(screen_id TEXT NOT NULL REFERENCES screens(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL, name TEXT NOT NULL, paired REAL NOT NULL, used REAL NOT NULL,
                    PRIMARY KEY(screen_id, user_id));
            """)
        self.live: dict[str, dict] = {}
        self.tries: dict[str, deque] = defaultdict(deque)
        self.made: dict[str, deque] = defaultdict(deque)
        self.pruned = 0.0

    # ── Records ───────────────────────────────────────────────────────────
    def prune(self):
        now = time.time()
        if now - self.pruned < 3600:
            return
        self.pruned = now
        with self.accounts.connect() as db:
            db.execute("DELETE FROM screen_people WHERE used<?", (now - UNUSED_DAYS * 86400,))
            db.execute(
                "DELETE FROM screens WHERE last_seen<? AND id NOT IN (SELECT screen_id FROM screen_people)",
                (now - UNPAIRED_SECONDS,),
            )

    def screen(self, token: str):
        if not token:
            return None
        with self.accounts.connect() as db:
            return db.execute("SELECT * FROM screens WHERE token_hash=?", (digest(token),)).fetchone()

    def people(self, screen_id: str) -> list[dict]:
        with self.accounts.connect() as db:
            rows = db.execute(
                "SELECT p.user_id, u.name FROM screen_people p JOIN users u ON u.id=p.user_id "
                "WHERE p.screen_id=? AND u.disabled=0 ORDER BY p.paired",
                (screen_id,),
            ).fetchall()
        return [{"id": r["user_id"], "name": r["name"]} for r in rows]

    def link(self, screen_id: str, user_id: str):
        with self.accounts.connect() as db:
            return db.execute(
                "SELECT * FROM screen_people WHERE screen_id=? AND user_id=?", (screen_id, user_id)
            ).fetchone()

    def fresh_code(self, db, screen_id: str) -> tuple[str, float]:
        expires = time.time() + CODE_SECONDS
        for _ in range(20):
            code = new_code()
            try:
                db.execute("UPDATE screens SET code=?, code_expires=? WHERE id=?", (code, expires, screen_id))
                return code, expires
            except sqlite3.IntegrityError:  # The rare clash with another TV's code: draw again.
                continue
        raise HTTPException(503, "Couldn't make a code. Try again.")

    def code_for(self, screen_id: str) -> tuple[str, float]:
        with self.accounts.connect() as db:
            row = db.execute("SELECT code, code_expires FROM screens WHERE id=?", (screen_id,)).fetchone()
            if row and row["code"] and row["code_expires"] > time.time() + 30:
                return row["code"], row["code_expires"]
            return self.fresh_code(db, screen_id)

    # ── Live state (this process only; the TV app reconnects after a restart) ─
    def state_of(self, screen_id: str) -> dict:
        live = self.live.get(screen_id)
        if live is None:
            live = self.live[screen_id] = {
                "seen": 0.0, "event": asyncio.Event(), "commands": [], "seq": 0,
                "state": {"state": "idle"}, "current": None,
            }
        return live

    def online(self, screen_id: str, last_seen: float = 0) -> bool:
        return time.time() - max(self.state_of(screen_id)["seen"], last_seen) < ONLINE_SECONDS

    def push(self, screen_id: str, command: dict):
        live = self.state_of(screen_id)
        live["seq"] += 1
        now = time.time()
        live["commands"] = [c for c in live["commands"] if now - c["at"] < COMMAND_SECONDS][-19:]
        live["commands"].append({**command, "seq": live["seq"], "at": now})
        live["event"].set()
        live["event"] = asyncio.Event()

    def seen(self, row, request: Request):
        live = self.state_of(row["id"])
        now = time.time()
        address = public_address(request)
        if now - live.get("written", 0) > 60 or address != row["address"]:
            live["written"] = now
            with self.accounts.connect() as db:
                db.execute("UPDATE screens SET last_seen=?, address=? WHERE id=?", (now, address, row["id"]))
        live["seen"] = now

    # ── What the TV sees ──────────────────────────────────────────────────
    def welcome(self, row) -> dict:
        code, expires = self.code_for(row["id"])
        return {
            "id": row["id"],
            "code": code,
            "code_expires": expires,
            "people": [p["name"] for p in self.people(row["id"])],
        }

    def start(self, token: str, abilities: dict, request: Request) -> dict:
        self.prune()
        row = self.screen(token)
        out = {}
        if row is None:
            address = request.client.host if request.client else ""
            made = self.made[address]
            now = time.time()
            while made and now - made[0] > 3600:
                made.popleft()
            if len(made) >= NEW_SCREENS_PER_HOUR:
                raise HTTPException(429, "Too many new TVs from here. Try again in an hour.")
            made.append(now)
            token = "scr_" + secrets.token_urlsafe(32)
            screen_id = secrets.token_hex(12)
            with self.accounts.connect() as db:
                db.execute(
                    "INSERT INTO screens(id, token_hash, created, last_seen) VALUES (?, ?, ?, ?)",
                    (screen_id, digest(token), now, now),
                )
            row = self.screen(token)
            out["token"] = token
        kept = {
            "video": [v for v in abilities.get("video", []) if v in VIDEO][:4],
            "model": str(abilities.get("model") or "")[:60],
            "app": abilities.get("app") if isinstance(abilities.get("app"), int) else None,
        }
        with self.accounts.connect() as db:
            db.execute("UPDATE screens SET abilities=? WHERE id=?", (json.dumps(kept), row["id"]))
        self.seen(row, request)
        return {**out, **self.welcome(row)}

    async def wait(self, row, after: int, request: Request) -> dict:
        self.seen(row, request)
        live = self.state_of(row["id"])
        end = time.monotonic() + WAIT_SECONDS
        while True:
            now = time.time()
            commands = [
                {k: v for k, v in c.items() if k != "at"}
                for c in live["commands"]
                if c["seq"] > after and now - c["at"] < COMMAND_SECONDS
            ]
            left = end - time.monotonic()
            if commands or left <= 0:
                break
            try:
                await asyncio.wait_for(live["event"].wait(), left)
            except asyncio.TimeoutError:
                pass
            if await request.is_disconnected():
                break
        self.seen(row, request)
        return {"commands": commands, "seq": live["seq"], **self.welcome(row)}

    def report(self, row, body: dict):
        live = self.state_of(row["id"])
        current = live["current"]
        state = {
            k: body[k]
            for k in ("state", "position", "duration", "subtitle", "muted", "error", "session_id")
            if k in body
        }
        state["updated"] = time.time()
        live["state"] = state
        if not current or body.get("session_id") != current["session_id"]:
            return {"saved": False}
        if not self.link(row["id"], current["user_id"]):
            return {"saved": False}  # Forgotten since: this TV no longer saves for them.
        if body.get("state") not in ("playing", "paused", "stopped", "ended"):
            return {"saved": False}
        return {"saved": self.save(current, float(body.get("position") or 0), body.get("state") == "ended")}

    def save(self, current: dict, position: float, ended: bool) -> bool:
        """The TV's place, saved as the place to resume, as the phone's own
        progress is: the TV's session claims it (a page opened on the phone
        meanwhile doesn't take it away), and the clock orders the reports."""
        now = time.time()
        with self.accounts.connect() as db:
            row = db.execute(
                "SELECT asset_id, data FROM playback_sessions WHERE id=? AND user_id=? AND closed=0 AND expires>?",
                (current["session_id"], current["user_id"], now),
            ).fetchone()
            if not row:
                return False
            duration = json.loads(row["data"])["duration"]
            position = min(max(0.0, position), duration)
            watched = bool(ended or (duration > 0 and position / duration >= 0.95))
            if ended:
                position = duration
            sequence = max(int(now * 1000), current["sequence"] + 1)
            current["sequence"] = sequence
            db.execute(
                "UPDATE watch_state SET session_id=?,sequence=-1 WHERE user_id=? AND asset_id=? AND session_id<>?",
                (current["session_id"], current["user_id"], row["asset_id"], current["session_id"]),
            )
            cursor = db.execute(
                "UPDATE watch_state SET position=?,duration=?,watched=?,updated=?,sequence=? "
                "WHERE user_id=? AND asset_id=? AND session_id=? AND sequence<?",
                (position, duration, int(watched), now, sequence, current["user_id"],
                 row["asset_id"], current["session_id"], sequence),
            )
        return cursor.rowcount == 1

    # ── What the phone sees and does ──────────────────────────────────────
    def owned(self, user, screen_id: str):
        with self.accounts.connect() as db:
            row = db.execute(
                "SELECT s.*, p.name AS name, p.used AS used FROM screens s JOIN screen_people p ON p.screen_id=s.id "
                "WHERE s.id=? AND p.user_id=?",
                (screen_id, user["id"]),
            ).fetchone()
        if not row:
            raise HTTPException(404, "This TV isn't connected to your account. Connect it again with its code.")
        return row

    def describe(self, row, request: Request | None = None) -> dict:
        live = self.state_of(row["id"])
        current = live["current"] or {}
        address = public_address(request) if request else ""
        try:
            abilities = json.loads(row["abilities"] or "{}")
        except ValueError:
            abilities = {}
        online = self.online(row["id"], row["last_seen"])
        return {
            "id": row["id"],
            "name": row["name"],
            "online": online,
            "here": bool(address and address == row["address"]),
            "used": row["used"],
            "seen": max(live["seen"], row["last_seen"]),
            "video": [v for v in abilities.get("video", []) if v in VIDEO] or ["h264"],
            "model": abilities.get("model") or "",
            "playing": (
                {k: current.get(k) for k in ("title", "episode", "asset_id", "item_id")}
                if online and current and live["state"].get("state") in ("loading", "playing", "paused")
                else None
            ),
        }

    def mine(self, user, request: Request) -> list[dict]:
        self.prune()
        with self.accounts.connect() as db:
            rows = db.execute(
                "SELECT s.*, p.name AS name, p.used AS used FROM screens s JOIN screen_people p ON p.screen_id=s.id "
                "WHERE p.user_id=? ORDER BY p.used DESC",
                (user["id"],),
            ).fetchall()
        found = [self.describe(r, request) for r in rows]
        # Ready first, then the TV in this house, then the one used last.
        return sorted(found, key=lambda s: (not s["online"], not s["here"], -s["used"]))

    def pair(self, user, code: str, name: str) -> dict:
        now = time.time()
        tries = self.tries[user["id"]]
        while tries and now - tries[0] > PAIR_WINDOW:
            tries.popleft()
        if len(tries) >= PAIR_TRIES:
            raise HTTPException(429, "Too many codes tried. Wait a few minutes, then try again.")
        code = clean_code(code)
        with self.accounts.connect() as db:
            row = db.execute(
                "SELECT * FROM screens WHERE code=? AND code_expires>?", (code, now)
            ).fetchone() if len(code) == CODE_LENGTH else None
            if not row:
                tries.append(now)
                raise HTTPException(
                    404, "That code didn't match a TV. Check the code on the TV; it changes every 15 minutes."
                )
            db.execute(
                "INSERT INTO screen_people VALUES (?, ?, ?, ?, ?) ON CONFLICT(screen_id, user_id) "
                "DO UPDATE SET name=excluded.name, used=excluded.used",
                (row["id"], user["id"], name, now, now),
            )
            self.fresh_code(db, row["id"])  # A code works once.
        self.push(row["id"], {"type": "people"})
        return {"id": row["id"], "name": name}

    def rename(self, user, screen_id: str, name: str):
        self.owned(user, screen_id)
        with self.accounts.connect() as db:
            db.execute(
                "UPDATE screen_people SET name=? WHERE screen_id=? AND user_id=?", (name, screen_id, user["id"])
            )

    def forget(self, user, screen_id: str):
        self.owned(user, screen_id)
        live = self.state_of(screen_id)
        if live["current"] and live["current"]["user_id"] == user["id"]:
            self.push(screen_id, {"type": "stop"})
            live["current"] = None
        with self.accounts.connect() as db:
            db.execute("DELETE FROM screen_people WHERE screen_id=? AND user_id=?", (screen_id, user["id"]))
        self.push(screen_id, {"type": "people"})

    def play(self, user, screen_id: str, session_id: str, subtitle: int, autoplay: bool = True) -> dict:
        self.owned(user, screen_id)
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
        cast = "/api/v1/cast/" + self.cast_token(session_id)
        direct = data["mode"] == "direct"
        played = ((data.get("source") or {}).get("path") or asset["path"]).lower()
        captions = data.get("captions") or []
        if subtitle != -1 and not any(t["index"] == subtitle for t in captions):
            subtitle = -1
        command = {
            "type": "play",
            "session_id": session_id,
            "mode": data["mode"],
            # The file as it is, or the stream as this session plays it.
            "url": f"{cast}/media" if direct else f"{cast}/hls/video.m3u8",
            "content_type": (
                ("video/webm" if played.endswith(".webm") else "video/mp4")
                if direct
                else "application/vnd.apple.mpegurl"
            ),
            "subtitles": [
                {
                    "index": t["index"],
                    "label": t.get("title") or t.get("language") or "Subtitles",
                    "language": t.get("language") or "und",
                    "url": f"{cast}/subtitles/{t['index']}.vtt",
                }
                for t in captions
            ],
            "subtitle": subtitle,
            "position": data["position"],
            "duration": data["duration"],
            "autoplay": autoplay,
            "title": item.title if item else "Your media",
            "episode": episode_label(asset),
            "poster": f"{cast}/poster.jpg" if self.poster_file(user, asset) else None,
        }
        live = self.state_of(screen_id)
        live["current"] = {
            "session_id": session_id,
            "user_id": user["id"],
            "asset_id": asset["id"],
            "item_id": asset["item_id"],
            "title": command["title"],
            "episode": command["episode"],
            "subtitles": [{k: t[k] for k in ("index", "label", "language")} for t in command["subtitles"]],
            "sequence": 0,
        }
        live["state"] = {
            "state": "loading",
            "position": data["position"],
            "duration": data["duration"],
            "subtitle": subtitle,
            "session_id": session_id,
            "updated": now,
        }
        with self.accounts.connect() as db:
            db.execute("UPDATE screen_people SET used=? WHERE screen_id=? AND user_id=?", (now, screen_id, user["id"]))
        self.push(screen_id, command)
        return self.status(user, screen_id)

    def control(self, user, screen_id: str, action: str, position: float | None, index: int | None,
                muted: bool | None = None) -> dict:
        self.owned(user, screen_id)
        command = {"type": action}
        if action == "seek":
            command["position"] = max(0.0, float(position or 0))
        if action == "subtitle":
            command["index"] = -1 if index is None else int(index)
        if action == "mute":
            command["muted"] = bool(muted)
        self.push(screen_id, command)
        live = self.state_of(screen_id)
        # Show the change at once; the TV's own report follows.
        state = dict(live["state"])
        if action == "pause":
            state["state"] = "paused"
        elif action == "resume":
            state["state"] = "playing"
        elif action == "seek":
            state["position"] = command["position"]
        elif action == "subtitle":
            state["subtitle"] = command["index"]
        elif action == "mute":
            state["muted"] = command["muted"]
        elif action == "stop":
            state["state"] = "stopped"
            # Stopped from the phone, which carries on from here: the TV's
            # last reports no longer save (the phone's own session does).
            live["current"] = None
        state["updated"] = time.time()
        live["state"] = state
        return self.status(user, screen_id)

    def status(self, user, screen_id: str, request: Request | None = None) -> dict:
        row = self.owned(user, screen_id)
        live = self.state_of(screen_id)
        current = live["current"] or {}
        state = dict(live["state"])
        now = time.time()
        if state.get("state") == "playing" and state.get("updated"):
            # Where it has got to since its last report (every few seconds).
            moved = state.get("position", 0) + max(0.0, now - state["updated"])
            state["position"] = min(moved, state.get("duration") or moved)
        if not self.online(screen_id, row["last_seen"]):
            state["state"] = "waiting" if current and state.get("state") == "loading" else "offline"
        return {
            **self.describe(row, request),
            "state": state,
            "current": {k: v for k, v in current.items() if k not in ("user_id", "sequence")} or None,
        }


class ScreenStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(default="", max_length=100)
    abilities: dict = Field(default_factory=dict)


class ScreenReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state: str = Field(pattern="^(" + "|".join(STATES) + ")$")
    position: float = Field(default=0, ge=0, allow_inf_nan=False)
    duration: float = Field(default=0, ge=0, allow_inf_nan=False)
    subtitle: int = -1
    muted: bool = False
    session_id: str = Field(default="", max_length=64)
    error: str = Field(default="", max_length=200)


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=1, max_length=20)
    name: str = Field(default="TV", min_length=1, max_length=40)


class Rename(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=40)


class Play(BaseModel):
    model_config = ConfigDict(extra="forbid")
    session_id: str = Field(min_length=1, max_length=64)
    subtitle: int = -1
    autoplay: bool = True


class Control(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: str = Field(pattern="^(" + "|".join(CONTROLS) + ")$")
    position: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    index: int | None = None
    muted: bool | None = None


def install_screens(app, accounts, catalogue, playback):
    screens = Screens(accounts, catalogue, playback["cast_token"], playback["poster_file"])
    router = APIRouter(prefix="/api/v1")

    def tv(request: Request):
        authorization = request.headers.get("authorization", "")
        row = screens.screen(authorization.removeprefix("Screen ")) if authorization.startswith("Screen ") else None
        if not row:
            raise HTTPException(401, "This TV needs a new code.")
        return row

    def name(value: str) -> str:
        value = re.sub(r"\s+", " ", value).strip()
        if not value:
            raise HTTPException(422, "Give the TV a name, like Living room.")
        return value

    # The TV app. No sign-in: the TV's key is its authority.
    @router.post("/screen/start")
    def screen_start(body: ScreenStart, request: Request):
        return screens.start(body.token, body.abilities, request)

    @router.get("/screen/wait")
    async def screen_wait(request: Request, after: int = 0):
        return await screens.wait(tv(request), after, request)

    @router.post("/screen/state")
    def screen_state(body: ScreenReport, request: Request):
        row = tv(request)
        screens.seen(row, request)
        return screens.report(row, body.model_dump())

    # The phone, signed in. Routes that wake a waiting TV run on the event
    # loop: an asyncio.Event can't be set from the thread pool.
    @router.get("/screens")
    def mine(request: Request):
        return {"screens": screens.mine(request.state.user, request)}

    @router.post("/screens/pair")
    async def pair(body: Pair, request: Request):
        return screens.pair(request.state.user, body.code, name(body.name))

    @router.get("/screens/{screen_id}")
    def status(screen_id: str, request: Request):
        return screens.status(request.state.user, screen_id, request)

    @router.patch("/screens/{screen_id}")
    def rename(screen_id: str, body: Rename, request: Request):
        screens.rename(request.state.user, screen_id, name(body.name))
        return {"ok": True}

    @router.delete("/screens/{screen_id}")
    async def forget(screen_id: str, request: Request):
        screens.forget(request.state.user, screen_id)
        return {"ok": True}

    @router.post("/screens/{screen_id}/play")
    async def play(screen_id: str, body: Play, request: Request):
        return screens.play(request.state.user, screen_id, body.session_id, body.subtitle, body.autoplay)

    @router.post("/screens/{screen_id}/control")
    async def control(screen_id: str, body: Control, request: Request):
        return screens.control(
            request.state.user, screen_id, body.action, body.position, body.index, body.muted
        )

    app.include_router(router)
    app.state.screens = screens
    return screens

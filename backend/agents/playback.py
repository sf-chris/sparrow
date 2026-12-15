"""Authenticated, version-bound playback and per-user resume ordering.

A playback session also has a cast link: an unguessable address for that one
session, so a TV (AirPlay, Chromecast) that fetches the video itself, without
the viewer's sign-in, can play it. The link ends with the session, and is
refused as soon as the viewer loses access.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import math
import mimetypes
import os
import re
import secrets
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .embedded_subtitles import TEXT_SUBTITLES, EmbeddedSubtitles, Pending, wanted_tracks
from .hls_cache import COPY_CODECS, COPY_GROUP, bit_depth, convert_plan, copy_plan
from .media_state import language_code
from .node_executor import NodeError, READ_CHUNK, canonical

log = logging.getLogger("sparrow.playback")
# A stream's read that fails or times out is asked again this many times, after
# these pauses (seconds), before the response is cut: a storage computer busy
# for a moment must not end the film.
READ_RETRIES = (0.5, 1.5)
# Converted segments start 1.4 s into the MPEG-TS clock (ffmpeg's default mux
# delay), so subtitles carried in the stream map cue time 0 to that point.
STREAM_START_PTS = 126000
CAST_PREFIX = "/api/v1/cast/"
# A TV's player fetches from its own origin; the link itself is the authority.
CAST_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Expose-Headers": "Accept-Ranges, Content-Length, Content-Range",
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}


# What a TV's player (Chromecast) is told the copied video is, before it
# fetches any of it: the codecs a browser or TV can take as they are.
CODEC_TAGS = {"h264": "avc1.640028", "hevc": "hvc1.1.6.L120.90", "av1": "av01.0.08M.08"}
ART = re.compile(r"/art/([A-Za-z0-9_.-]+\.(?:jpg|jpeg|png|webp))")


def link_key(data_dir):
    """The server's secret for signing cast links, created once."""
    path = Path(data_dir) / "playback-link-key"
    if not path.exists():
        spare = path.with_name(f".{path.name}.{secrets.token_hex(4)}")
        fd = os.open(spare, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_bytes(32))
        try:
            os.link(spare, path)  # Atomic: a concurrent start keeps one key.
        except FileExistsError:
            pass
        finally:
            spare.unlink()
    key = path.read_bytes()
    if len(key) < 32:
        raise RuntimeError(f"{path} is damaged. Delete it to issue new cast links.")
    return key


def with_stream_clock(vtt):
    """WebVTT for an HLS subtitle rendition, aligned to the converted video."""
    head, _, rest = vtt.lstrip("﻿").partition("\n")
    return (
        f"{head}\nX-TIMESTAMP-MAP=MPEGTS:{STREAM_START_PTS},LOCAL:00:00:00.000\n{rest}"
    )


def byte_range(header, size):
    if not header:
        return 0, max(0, size - 1), False
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header.strip())
    if not match or (not match[1] and not match[2]) or size == 0:
        raise ValueError("Invalid byte range.")
    if not match[1]:
        suffix = int(match[2])
        if suffix <= 0:
            raise ValueError("Invalid suffix range.")
        return max(0, size - suffix), size - 1, True
    start, end = int(match[1]), min(int(match[2]) if match[2] else size - 1, size - 1)
    if start >= size or end < start:
        raise ValueError("Range is outside the media file.")
    return start, end, True


def install_playback(app, storage, accounts, nodes, catalogue):
    with accounts.connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS playback_sessions(id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
                asset_id TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
                closed INTEGER NOT NULL DEFAULT 0);
        """)
    router = APIRouter(prefix="/api/v1")
    key = link_key(storage.data_dir)
    # Subtitles inside library files, read once per file version and kept.
    embedded = EmbeddedSubtitles(
        nodes, Path(storage.data_dir) / "subtitle-cache", accounts=accounts
    )
    app.state.embedded_subtitles = embedded
    # What each session's browser has been given and the last preparation
    # error, so a stalled player can ask why (and say so) instead of spinning.
    traces = {}

    def trace(session_id, *, served=0, error=None):
        entry = traces.setdefault(session_id, {"served": 0, "error": None, "at": 0.0})
        entry["served"] += served
        entry["at"] = time.time()
        if served:
            entry["error"] = None
        if error is not None:
            entry["error"] = error
        if len(traces) > 500:
            for old in sorted(traces, key=lambda k: traces[k]["at"])[:100]:
                traces.pop(old, None)

    def cast_token(session_id):
        mac = hmac.new(key, b"cast:" + session_id.encode(), hashlib.sha256)
        return session_id + mac.hexdigest()[:32]

    @app.middleware("http")
    async def cast_links(request: Request, call_next):
        # Cast links carry their own authority (see cast_session), so the
        # sign-in boundary passes them through; this adds what TVs need.
        if not request.url.path.startswith(CAST_PREFIX):
            return await call_next(request)
        if request.method == "OPTIONS":
            return Response(
                status_code=204,
                headers={
                    **CAST_HEADERS,
                    "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
                    "Access-Control-Allow-Headers": "Range",
                    "Access-Control-Max-Age": "600",
                },
            )
        response = await call_next(request)
        response.headers.update(CAST_HEADERS)
        return response

    def report(request, asset, phase, failed):
        captions = phase == "captions"
        code = ("captions" if captions else "playback") + (
            "_failed" if failed else "_recovered"
        )
        storage.operations.media(
            code,
            request.state.user,
            asset,
            storage,
            observed=(phase, "failed" if failed else "ready"),
        )

    def open_row(session_id, user_id):
        with accounts.connect() as db:
            return db.execute(
                "SELECT * FROM playback_sessions WHERE id=? AND user_id=? AND closed=0 AND expires>?",
                (session_id, user_id, time.time()),
            ).fetchone()

    def session(request, session_id):
        user = request.state.user
        row = open_row(session_id, user["id"])
        if not row:
            raise HTTPException(
                404, "This playback session has ended. Start playback again."
            )
        asset = catalogue.asset(user, row["asset_id"])
        if not asset:
            raise HTTPException(
                404, "This media is no longer available to your account."
            )
        data = json.loads(row["data"])
        if data["version"] != asset["facts"]["version"]:
            report(request, asset, "start", True)
            raise HTTPException(
                409,
                "This media copy changed. Start playback again to use the new copy.",
            )
        return dict(row), data, asset

    def cast_session(request, token):
        """Resolve a cast link to its session, as the viewer who started it."""
        ended = HTTPException(404, "This link has ended. Start playback again.")
        if not re.fullmatch(r"[a-f0-9]{64}", token) or not hmac.compare_digest(
            token, cast_token(token[:32])
        ):
            raise ended
        with accounts.connect() as db:
            row = db.execute(
                "SELECT user_id FROM playback_sessions WHERE id=?", (token[:32],)
            ).fetchone()
        user = accounts.user(row["user_id"]) if row else None
        if not user or user["disabled"]:
            raise ended
        request.state.user = user
        try:
            row, data, asset = session(request, token[:32])
        except HTTPException as exc:
            raise ended if exc.status_code == 404 else exc

        def signed_in():
            # The link lives no longer than the sign-in that started playback:
            # signing that device out (or everywhere) ends the TV's link too.
            with accounts.connect() as db:
                return db.execute(
                    "SELECT 1 FROM login_sessions WHERE token_hash=? AND expires>?",
                    (data.get("login", ""), time.time()),
                ).fetchone()

        def allowed():
            # Checked between chunks: ending the session or the viewer's
            # access stops a TV mid-stream, as signing out does in a browser.
            viewer = accounts.user(user["id"])
            return bool(
                open_row(row["id"], user["id"])
                and signed_in()
                and catalogue.can_watch(viewer, asset)
            )

        if not signed_in():
            raise ended
        return row, data, asset, allowed

    async def read_response(
        request,
        asset,
        *,
        root_id=None,
        path=None,
        version=None,
        content_type=None,
        allowed=None,
    ):
        root_id, path = root_id or asset["root_id"], path or asset["path"]
        version = version or asset["facts"]["version"]
        try:
            await nodes.execute(
                asset["node_id"],
                "stat",
                {"root_id": root_id, "path": path, "version": version},
                timeout=20,
            )
        except NodeError as exc:
            report(request, asset, "delivery", True)
            raise HTTPException(409, str(exc)) from exc
        size = version["size_bytes"]
        try:
            start, end, partial = byte_range(request.headers.get("range"), size)
        except ValueError:
            return Response(
                status_code=416,
                headers={"Content-Range": f"bytes */{size}", "Accept-Ranges": "bytes"},
            )
        media_type = (
            content_type or mimetypes.guess_type(path)[0] or "application/octet-stream"
        )
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Length": str(end - start + 1 if size else 0),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        }
        if partial:
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        if request.method == "HEAD":
            return Response(
                status_code=206 if partial else 200,
                headers=headers,
                media_type=media_type,
            )

        def signed_in():
            from .account_api import COOKIE

            user = accounts.from_session(request.cookies.get(COOKIE))
            return bool(user and catalogue.can_watch(user, asset))

        async def read(offset):
            result = await nodes.execute(
                asset["node_id"],
                "read",
                {
                    "root_id": root_id,
                    "path": path,
                    "version": version,
                    "offset": offset,
                    "length": min(READ_CHUNK, end - offset + 1),
                },
                timeout=30,
            )
            block = base64.b64decode(result["bytes"], validate=True)
            if not block or len(block) > end - offset + 1:
                raise NodeError("Storage returned an incomplete media range.")
            return block

        async def chunks():
            offset = start
            while offset <= end and size:
                # Revocation applies during long streams as well as new requests.
                if not (allowed or signed_in)():
                    return
                for pause in (*READ_RETRIES, None):
                    try:
                        block = await read(offset)
                        break
                    except (NodeError, ValueError, OSError) as exc:
                        if pause is None:
                            report(request, asset, "delivery", True)
                            raise
                        log.info("Read at %s of %s failed, asking again: %s",
                                 offset, asset["id"][:8], str(exc)[:200])
                        await asyncio.sleep(pause)
                        # Ending access stops a retry as it stops the stream.
                        if not (allowed or signed_in)():
                            return
                if offset == start:
                    report(request, asset, "delivery", False)
                offset += len(block)
                yield block

        return StreamingResponse(
            chunks(),
            status_code=206 if partial else 200,
            headers=headers,
            media_type=media_type,
        )

    def signed_in_as(request):
        from .account_api import COOKIE
        from .accounts import digest

        return digest(request.cookies.get(COOKIE) or "")

    def converts(node_id):
        return bool(
            (nodes.info(node_id) or {}).get("capabilities", {}).get("transcode")
        )

    def streams(node_id):
        """Which streams a node prepares: 2 copies video and opens short."""
        return int((nodes.info(node_id) or {}).get("capabilities", {}).get("hls") or 1)

    def browser_ready(codec, pix_fmt):
        """Video a browser that decodes this codec can take: 4:2:0, and 8-bit
        for H.264 (10-bit H.264 plays almost nowhere)."""
        if codec not in COPY_CODECS:
            return False
        if not pix_fmt:
            return True
        return "420" in pix_fmt and not (codec == "h264" and bit_depth(pix_fmt) > 8)

    async def copy_pieces(asset, source=None):
        """Where a copied stream's pieces start (µs), from the file's keyframes
        (the library file's, or ``source``'s: a stored copy's); None if they
        aren't known within a few seconds (it then converts)."""
        source = source or {
            "root_id": asset["root_id"],
            "path": asset["path"],
            "version": asset["facts"]["version"],
        }
        try:
            index = await nodes.execute(
                asset["node_id"],
                "hls_keyframes",
                # A file never read before is read in the background.
                {**source, "wait": 6},
                timeout=10,
            )
        except NodeError:
            return None
        if not browser_ready(index.get("codec"), index.get("pix_fmt")):
            return None
        keyframes = index["keyframes_us"]
        return [keyframes[i] for i in copy_plan(keyframes, COPY_GROUP)]

    class Input(BaseModel):
        model_config = ConfigDict(extra="forbid")

    class Start(Input):
        asset_id: str
        audio_index: int | None = Field(default=None, ge=0)
        position: float | None = Field(default=None, ge=0, allow_inf_nan=False)
        force_transcode: bool = False
        # Forms this browser has failed to play, most efficient first: the
        # player skips them after a stall (see Watch) and the next form is used.
        # direct: the file (or its browser-ready copy); copy: its video copied
        # into a stream; h264: the stored H.264 copy every browser plays.
        avoid: list[Literal["direct", "copy", "h264"]] = Field(default_factory=list, max_length=3)
        supported_video: list[Literal["h264", "hevc", "vp9", "av1"]] = Field(
            default_factory=lambda: ["h264"]
        )

    class Progress(Input):
        position: float = Field(ge=0, allow_inf_nan=False)
        sequence: int = Field(ge=0)
        ended: bool = False
        # Where it's being watched now takes the place over: a TV this
        # person's browser drives keeps it, even after a page that opened its
        # own session (to show the controls) came back to it.
        claim: bool = False

    class Watched(Input):
        watched: bool

    @router.get("/assets/{asset_id}")
    def asset_detail(asset_id: str, request: Request):
        asset = catalogue.asset(request.state.user, asset_id)
        if not asset:
            raise HTTPException(404, "This media is not available to your account.")
        item = catalogue.item(request.state.user, asset["item_id"])
        return {
            "asset": asset,
            "title": item.title if item else "Your media",
            "preferences": accounts.resolve(request.state.user["id"]),
        }

    class Warm(Input):
        supported_video: list[Literal["h264", "hevc", "vp9", "av1"]] = Field(
            default_factory=lambda: ["h264"]
        )

    warmed = {}  # asset id -> when it was last warmed (monotonic seconds)
    warming = set()  # Running warm-ups, kept so they aren't collected.

    async def warm_files(asset, supported, values=None):
        """Wake the disk holding what will play and read its opening, so
        pressing Play doesn't wait on a sleeping drive; have the keyframe
        index of the file a copied stream would come from; then read out the
        subtitle tracks the viewer's player will want (embedded_subtitles),
        one whole-file read at a time on that computer."""
        facts = asset["facts"]
        original = {
            "root_id": asset["root_id"],
            "path": asset["path"],
            "version": facts["version"],
        }

        def current(record):
            if (record.get("source") or {}).get("version") != facts["version"]:
                return None
            return {k: record[k] for k in ("root_id", "path", "version")}

        if facts["video_codec"] in supported:
            plays = current(asset.get("playable") or {}) or original
            streams_from = original
        else:
            plays = streams_from = current(asset.get("universal") or {}) or original
        try:
            await nodes.execute(
                asset["node_id"], "read",
                {**plays, "offset": 0, "length": READ_CHUNK}, timeout=30,
            )
            await nodes.execute(
                asset["node_id"], "hls_keyframes", {**streams_from, "wait": 1}, timeout=10,
            )
        except Exception as exc:  # A warm-up is a courtesy: Play still works.
            log.debug("Warm-up of %s stopped: %s", asset["id"][:8], exc)
        indexes = wanted_tracks(facts.get("subtitle_tracks") or [], values or {})
        if indexes:
            await embedded.warm(
                asset["node_id"], asset["root_id"], asset["path"], facts["version"], indexes,
                stored=embedded.stored(asset),
            )

    @router.post("/assets/{asset_id}/warm", status_code=202)
    async def warm(asset_id: str, body: Warm, request: Request):
        """Opening a title gets its video ready to start (see warm_files)."""
        asset = catalogue.asset(request.state.user, asset_id)
        if not asset:
            raise HTTPException(404, "This media is not available to your account.")
        now = time.monotonic()
        if asset["state"] != "ready" or now - warmed.get(asset_id, -1e9) < 300:
            return {"warming": False}
        warmed[asset_id] = now
        while len(warmed) > 500:
            warmed.pop(next(iter(warmed)))
        values = accounts.resolve(request.state.user["id"])["values"]
        task = asyncio.create_task(warm_files(asset, body.supported_video, values))
        warming.add(task)
        task.add_done_callback(warming.discard)
        return {"warming": True}

    @router.post("/playback")
    async def start(body: Start, request: Request):
        user = request.state.user
        asset = catalogue.asset(user, body.asset_id)
        if not asset:
            raise HTTPException(404, "This media is not available to your account.")
        if asset["state"] != "ready":
            report(request, asset, "start", True)
            raise HTTPException(
                409,
                "This copy is not available. Reconnect its storage or verify the changed file.",
            )
        try:
            await nodes.execute(
                asset["node_id"],
                "stat",
                {
                    "root_id": asset["root_id"],
                    "path": asset["path"],
                    "version": asset["facts"]["version"],
                },
                timeout=20,
            )
        except NodeError as exc:
            report(request, asset, "start", True)
            raise HTTPException(409, str(exc)) from exc
        facts = asset["facts"]
        audio = facts["audio_tracks"]
        prefs = accounts.resolve(user["id"])
        if body.audio_index is not None and not any(
            t["index"] == body.audio_index for t in audio
        ):
            raise HTTPException(422, "Choose an audio track from this media copy.")
        wanted = prefs["values"]["audio_pref"]
        if wanted == "original":
            item = catalogue.item(user, asset["item_id"])
            details = (
                catalogue.cached_title(item.media_type.value, item.tmdb_id)
                if item and item.tmdb_id
                else {}
            )
            wanted = (details or {}).get("original_language", "")
        chosen = (
            body.audio_index
            if body.audio_index is not None
            else next(
                (
                    t["index"]
                    for t in audio
                    if language_code(t["language"]) == language_code(wanted)
                ),
                next(
                    (t["index"] for t in audio if t.get("default")),
                    audio[0]["index"] if audio else None,
                ),
            )
        )
        chosen_track = next((t for t in audio if t["index"] == chosen), None)
        suffix = Path(asset["path"]).suffix.lower()
        compatible_container = suffix in (".mp4", ".m4v") or (
            suffix == ".webm" and facts["video_codec"] in ("vp9", "av1")
        )
        avoid = set(body.avoid) | (
            {"direct", "copy", "h264"} if body.force_transcode else set()
        )
        native = facts["video_codec"] in body.supported_video
        direct = bool(
            "direct" not in avoid
            and compatible_container
            and native
            and (
                not audio
                or (
                    chosen == audio[0]["index"]
                    and chosen_track["codec"] in ("aac", "mp3", "opus", "vorbis")
                )
            )
        )
        mode = "direct" if direct else "hls"
        form = mode
        source = pieces = copy_source = None
        if not direct and native and not {"direct", "copy"} <= avoid:
            # A browser-ready copy made beside the library plays directly.
            ready = asset.get("playable") or {}
            if (
                "direct" not in avoid
                and (ready.get("source") or {}).get("version") == facts["version"]
                and chosen == ready.get("audio_source")
                and browser_ready(ready.get("video_codec"), ready.get("pix_fmt"))
            ):
                source = {k: ready[k] for k in ("root_id", "path", "version")}
                try:
                    await nodes.execute(asset["node_id"], "stat", source, timeout=20)
                    mode = "direct"
                except NodeError:
                    source = None
            # Otherwise the video is copied as it is, only the sound converted.
            if (
                mode != "direct"
                and "copy" not in avoid
                and facts["video_codec"] in COPY_CODECS
                and converts(asset["node_id"])
                and streams(asset["node_id"]) >= 2
            ):
                pieces = await copy_pieces(asset)
                if pieces:
                    mode = "copy"
            form = mode
        stored = asset.get("universal") or {}
        if (
            mode == "hls"
            and "h264" not in avoid
            and (stored.get("source") or {}).get("version") == facts["version"]
            and stored.get("video_codec") == "h264"
        ):
            # The stored H.264 copy: played as it is with its first soundtrack,
            # any other one copied into a stream from it. Never a live encode.
            kept = {k: stored[k] for k in ("root_id", "path", "version")}
            order = stored.get("audio_order") or []
            try:
                await nodes.execute(asset["node_id"], "stat", kept, timeout=20)
                if not audio or chosen == stored.get("audio_source"):
                    source, mode = kept, "direct"
                elif (
                    chosen in order
                    and converts(asset["node_id"])
                    and streams(asset["node_id"]) >= 2
                ):
                    pieces = await copy_pieces(asset, kept)
                    if pieces:
                        # Video first, then the soundtracks in the copy's order.
                        copy_source = {**kept, "audio_index": 1 + order.index(chosen)}
                        mode = "copy"
            except NodeError:
                source = pieces = copy_source = None
            if mode != "hls":
                form = "h264"
        if mode == "hls":
            form = "hls"
        if mode == "hls" and not converts(asset["node_id"]):
            report(request, asset, "start", True)
            raise HTTPException(
                422,
                "This browser needs a compatible playback copy. Enable the packaged media tools on this storage node.",
            )
        identity = secrets.token_hex(16)
        previous = asset.get("watch") or {}
        requested_position = (
            body.position
            if body.position is not None
            else (0 if previous.get("watched") else previous.get("position", 0))
        )
        position = min(requested_position, max(0, facts["duration"] - 0.1))
        prepared = getattr(app.state, "subtitles", None)
        prepared_tracks = (
            [
                t
                for t in prepared.tracks(user, asset["id"])
                if t["state"] == "ready" and t["audio_index"] == chosen
            ]
            if prepared
            else []
        )
        embedded_tracks = [
            t
            for t in facts["subtitle_tracks"]
            if t["codec"] in TEXT_SUBTITLES
            # A prepared copy of this embedded track replaces it in the list.
            and "embedded:" + str(t["index"])
            not in {p.get("source_id") for p in prepared_tracks}
        ]
        offered = [
            {
                "index": 10000 + i,
                "track": t["id"],
                "language": t["language"],
                "title": t["language"]
                + " · "
                + t["kind"]
                + (" · written by Sparrow" if t["source"] == "written" else "")
                + (" · checked" if t["sync_checked"] else ""),
            }
            for i, t in enumerate(prepared_tracks)
        ] + [
            {
                "index": t["index"],
                "language": language_code(t["language"]),
                "title": t["title"],
            }
            for t in embedded_tracks
        ]
        data = {
            "mode": mode,
            "audio_index": chosen,
            "version": facts["version"],
            "duration": facts["duration"],
            # Converted pieces open 2 s long where the node can (see hls_cache).
            **({"plan": 2} if streams(asset["node_id"]) >= 2 else {}),
            **({"pieces": pieces} if pieces else {}),
            **({"source": source} if source else {}),
            # A copied stream made from the stored H.264 copy, not the file.
            **({"copy_source": copy_source} if copy_source else {}),
            "form": form,
            "preferences": prefs,
            "position": position,
            # What this session offered, so a cast link resolves the same
            # tracks the viewer chose from.
            "captions": offered,
            "login": signed_in_as(request),
        }
        now = time.time()
        with accounts.connect() as db:
            db.execute(
                "INSERT INTO playback_sessions VALUES (?, ?, ?, ?, ?, ?, 0)",
                (
                    identity,
                    user["id"],
                    asset["id"],
                    canonical(data),
                    now,
                    now + 24 * 3600,
                ),
            )
            # The newest session owns progress. A late update from a previous
            # device cannot overwrite an intentional rewind or a newer session.
            db.execute(
                "INSERT INTO watch_state VALUES (?, ?, ?, ?, 0, ?, ?, -1) ON CONFLICT(user_id,asset_id) "
                "DO UPDATE SET session_id=excluded.session_id,sequence=-1",
                (user["id"], asset["id"], position, facts["duration"], now, identity),
            )
        report(request, asset, "start", False)
        log.info(
            "Playback started",
            extra={
                "session": identity[:8],
                "asset": asset["id"][:8],
                "file": Path(asset["path"]).name,
                "node": asset["node_id"],
                "mode": mode,
                "form": form,
                "audio": chosen,
                "video": facts["video_codec"],
                "browser": ",".join(body.supported_video),
                "avoid": ",".join(sorted(avoid)),
                "position": round(position, 1),
            },
        )
        cast = f"{CAST_PREFIX}{cast_token(identity)}"
        by_id = {t["id"]: t for t in prepared_tracks}
        played = Path((source or {}).get("path") or asset["path"]).suffix.lower()
        return {
            "id": identity,
            "mode": mode,
            # Which form plays (see Start.avoid), so a player that can't play
            # it asks for the next one; "hls" is a live conversion.
            "form": form,
            "position": position,
            "duration": facts["duration"],
            "audio_index": chosen,
            "url": (
                f"/api/v1/playback/{identity}/media"
                if mode == "direct"
                else f"/api/v1/playback/{identity}/hls/index.m3u8"
            ),
            "subtitles": [
                (
                    {
                        **{k: v for k, v in t.items() if k != "track"},
                        "id": t["track"],
                        "sync_checked": by_id[t["track"]]["sync_checked"],
                        "url": by_id[t["track"]]["url"],
                        "offset": by_id[t["track"]]["offset"],
                    }
                    if "track" in t
                    else {
                        **t,
                        "url": f'/api/v1/playback/{identity}/subtitles/{t["index"]}.vtt',
                    }
                )
                for t in offered
            ],
            # For a TV, which fetches without the viewer's sign-in. "url" plays
            # as this session does; "stream" is the converted stream that can
            # also carry a chosen subtitle (?subtitle=index) to the TV.
            "cast": {
                "url": f"{cast}/media" if mode == "direct" else f"{cast}/hls/video.m3u8",
                "stream": (
                    f"{cast}/hls/index.m3u8" if converts(asset["node_id"]) else None
                ),
                "subtitles": [
                    {"index": t["index"], "url": f'{cast}/subtitles/{t["index"]}.vtt'}
                    for t in offered
                ],
                # For Google Cast, which is told what it plays before it
                # fetches: the file, or a stream named with its codecs.
                "tv": {
                    "url": f"{cast}/media" if mode == "direct" else f"{cast}/hls/tv.m3u8",
                    "content_type": (
                        ("video/webm" if played == ".webm" else "video/mp4")
                        if mode == "direct"
                        else "application/vnd.apple.mpegurl"
                    ),
                    "segments": None if mode == "direct" else "fmp4" if mode == "copy" else "ts",
                },
                "poster": f"{cast}/poster.jpg" if poster_file(user, asset) else None,
            },
        }

    def poster_file(user, asset):
        """The title's poster, kept on this server, for a TV to show."""
        item = catalogue.item(user, asset["item_id"])
        for art in (item.poster_path, item.backdrop_path) if item else ():
            match = ART.fullmatch(art or "")
            path = Path(storage.data_dir) / "art" / match.group(1) if match else None
            if path and path.is_file():
                return path
        return None

    def plan(data):
        """Where the converted pieces start (seconds)."""
        return convert_plan(data["duration"], data.get("plan", 1))

    def piece_starts(data):
        """Where the copied pieces start (seconds); the first at 0."""
        return [0.0] + [us / 1_000_000 for us in data["pieces"][1:]]

    def listing(starts, duration, name, header):
        lengths = [
            max(0.001, (starts[i + 1] if i + 1 < len(starts) else duration) - starts[i])
            for i in range(len(starts))
        ]
        lines = [
            "#EXTM3U",
            *header,
            "#EXT-X-PLAYLIST-TYPE:VOD",
            f"#EXT-X-TARGETDURATION:{max(1, math.ceil(max(lengths, default=1)))}",
            "#EXT-X-MEDIA-SEQUENCE:0",
        ]
        for index, length in enumerate(lengths):
            lines.extend([f"#EXTINF:{length:.6f},", name(index)])
        lines.append("#EXT-X-ENDLIST")
        return playlist_response(lines)

    def media_playlist(data):
        """The converted stream: H.264 in MPEG-TS, any browser or TV."""
        return listing(plan(data), data["duration"], lambda i: f"{i}.ts", ["#EXT-X-VERSION:3"])

    def copy_playlist(data):
        """The copied stream: the video as it is, in fragmented MP4."""
        return listing(
            piece_starts(data),
            data["duration"],
            lambda i: f"{i}.m4s",
            ["#EXT-X-VERSION:7", "#EXT-X-INDEPENDENT-SEGMENTS", '#EXT-X-MAP:URI="init.mp4"'],
        )

    def session_playlist(data):
        return copy_playlist(data) if data["mode"] == "copy" else media_playlist(data)

    def playlist_response(lines):
        return Response(
            "\n".join(lines) + "\n",
            media_type="application/vnd.apple.mpegurl",
            headers={"Cache-Control": "no-store"},
        )

    async def serve_segment(request, session_id, data, asset, index, allowed=None):
        """A converted piece."""
        if not 0 <= index < len(plan(data)):
            raise HTTPException(404, "Playback segment not found.")
        return await prepared_piece(
            request, asset, allowed, "video/mp2t",
            {
                "session_id": session_id,
                "index": index,
                **({"plan": data["plan"]} if "plan" in data else {}),
            },
            data,
        )

    async def serve_copy(request, session_id, data, asset, index, allowed=None):
        """A copied piece, or (index -1) the copied stream's init segment."""
        if data["mode"] != "copy" or not -1 <= index < len(data["pieces"]):
            raise HTTPException(404, "Playback segment not found.")
        at = data.get("position", 0) * 1_000_000
        start = max(0, sum(1 for us in data["pieces"] if us <= at) - 1)
        return await prepared_piece(
            request, asset, allowed, "video/mp4",
            {
                "session_id": session_id,
                "index": index,
                "kind": "copy",
                "group": COPY_GROUP,
                "start": start,
            },
            data,
        )

    def piece_source(asset, data, kind):
        """Which file a piece is made from: a copied stream may come from the
        stored H.264 copy; converted pieces always come from the library file."""
        if kind == "copy" and data.get("copy_source"):
            return dict(data["copy_source"])
        return {
            "root_id": asset["root_id"],
            "path": asset["path"],
            "version": data["version"],
            "audio_index": data["audio_index"],
        }

    async def prepared_piece(request, asset, allowed, content_type, args, data):
        session_id = args["session_id"]
        try:
            prepared = await nodes.execute(
                asset["node_id"],
                "hls_segment",
                {**piece_source(asset, data, args.get("kind")), **args},
                timeout=90,
            )
            report(request, asset, "preparation", False)
            trace(session_id, served=1)
            return await read_response(
                request,
                asset,
                root_id="cache",
                path=prepared["path"],
                version=prepared["version"],
                content_type=content_type,
                allowed=allowed,
            )
        except NodeError as exc:
            report(request, asset, "preparation", True)
            trace(session_id, error=str(exc))
            log.warning(
                "Playback piece failed",
                extra={
                    "session": session_id[:8],
                    "index": args.get("index"),
                    "kind": args.get("kind", "convert"),
                    "error": str(exc)[:300],
                },
            )
            raise HTTPException(503, str(exc)) from exc

    async def prepare(session_id, data, asset):
        """Make the piece where the session starts (and a copied stream's init
        segment) before the browser is switched to it: a soundtrack or format
        switch only happens once the new stream can actually play."""
        position = data.get("position", 0)
        common = {
            **piece_source(asset, data, "copy" if data["mode"] == "copy" else None),
            "session_id": session_id,
        }
        if data["mode"] == "copy":
            at = position * 1_000_000
            start = max(0, sum(1 for us in data["pieces"] if us <= at) - 1)
            wanted = [
                {"index": -1, "kind": "copy", "group": COPY_GROUP, "start": start},
                {"index": start, "kind": "copy", "group": COPY_GROUP, "start": start},
            ]
        else:
            starts = plan(data)
            index = max(0, sum(1 for at in starts if at <= position) - 1)
            wanted = [
                {"index": index, **({"plan": data["plan"]} if "plan" in data else {})}
            ]
        for args in wanted:
            try:
                await nodes.execute(
                    asset["node_id"], "hls_segment", {**common, **args}, timeout=90
                )
            except NodeError as exc:
                trace(session_id, error=str(exc))
                log.warning(
                    "Playback preparation failed",
                    extra={"session": session_id[:8], "mode": data["mode"], "error": str(exc)[:300]},
                )
                raise HTTPException(503, str(exc)) from exc

    async def embedded_vtt(request, data, asset, index):
        """A subtitle track inside the file, as WebVTT (see embedded_subtitles):
        kept from when the file landed; read now only as the fallback, once
        however many ask while it runs."""
        if not any(t["index"] == index for t in asset["facts"]["subtitle_tracks"]):
            raise HTTPException(404, "Subtitle track not found.")
        try:
            vtt = await embedded.vtt(
                asset["node_id"], asset["root_id"], asset["path"], data["version"], index,
                stored=embedded.stored(asset),
            )
        except Pending as exc:
            # The read goes on and is kept: the player asks again (Watch).
            raise HTTPException(
                503,
                "These subtitles are still being read from the file. They appear shortly.",
                headers={"Retry-After": "5"},
            ) from exc
        except NodeError as exc:
            report(request, asset, "captions", True)
            raise HTTPException(422, str(exc)) from exc
        report(request, asset, "captions", False)
        return vtt

    @router.api_route("/playback/{session_id}/media", methods=["GET", "HEAD"])
    async def media(session_id: str, request: Request):
        row, data, asset = session(request, session_id)
        if data["mode"] != "direct":
            raise HTTPException(409, "Use the prepared playback stream.")
        trace(session_id, served=1)
        return await read_response(request, asset, **data.get("source", {}))

    @router.get("/playback/{session_id}/hls/index.m3u8")
    def playlist(session_id: str, request: Request):
        _, data, asset = session(request, session_id)
        if data["mode"] not in ("hls", "copy"):
            raise HTTPException(409, "This session uses direct playback.")
        return session_playlist(data)

    @router.get("/playback/{session_id}/hls/{index}.ts")
    async def segment(session_id: str, index: int, request: Request):
        _, data, asset = session(request, session_id)
        if data["mode"] != "hls":
            raise HTTPException(404, "Playback segment not found.")
        return await serve_segment(request, session_id, data, asset, index)

    @router.get("/playback/{session_id}/hls/init.mp4")
    async def copy_init(session_id: str, request: Request):
        _, data, asset = session(request, session_id)
        return await serve_copy(request, session_id, data, asset, -1)

    @router.get("/playback/{session_id}/hls/{index}.m4s")
    async def copy_segment(session_id: str, index: int, request: Request):
        _, data, asset = session(request, session_id)
        return await serve_copy(request, session_id, data, asset, index)

    @router.get("/playback/{session_id}/subtitles/{index}.vtt")
    async def subtitles(session_id: str, index: int, request: Request):
        _, data, asset = session(request, session_id)
        vtt = await embedded_vtt(request, data, asset, index)
        return Response(vtt, media_type="text/vtt")

    # ── Cast links: what a TV fetches. Each route resolves the link itself. ──

    def offered(data, index):
        caption = next((t for t in data.get("captions", []) if t["index"] == index), None)
        if not caption:
            raise HTTPException(404, "Subtitle track not found.")
        return caption

    async def caption_vtt(request, data, asset, index):
        caption = offered(data, index)
        if "track" not in caption:
            return await embedded_vtt(request, data, asset, index)
        prepared = getattr(app.state, "subtitles", None)
        if not prepared:
            raise HTTPException(404, "Subtitle track not found.")
        return await prepared.caption(request.state.user, caption["track"])

    def converted_stream(asset, data):
        if data["mode"] != "hls" and not converts(asset["node_id"]):
            raise HTTPException(
                409, "This storage can't convert video, so it can only play as it is."
            )

    @router.api_route("/cast/{token}/media", methods=["GET", "HEAD"])
    async def cast_media(token: str, request: Request):
        _, data, asset, allowed = cast_session(request, token)
        if data["mode"] != "direct":
            raise HTTPException(409, "Use the cast stream for this video.")
        trace(token[:32], served=1)
        return await read_response(request, asset, allowed=allowed, **data.get("source", {}))

    @router.api_route("/cast/{token}/hls/index.m3u8", methods=["GET", "HEAD"])
    def cast_stream(
        token: str,
        request: Request,
        subtitle: int | None = None,
        start: float | None = None,
    ):
        """The converted video, with the chosen subtitle as a rendition: a TV
        shows only what the stream itself carries."""
        _, data, asset, _ = cast_session(request, token)
        converted_stream(asset, data)
        lines = ["#EXTM3U", "#EXT-X-VERSION:3", "#EXT-X-INDEPENDENT-SEGMENTS"]
        if start is not None and 0 < start < data["duration"]:
            lines.append(f"#EXT-X-START:TIME-OFFSET={start:.3f},PRECISE=YES")
        info = "BANDWIDTH=6000000,CODECS=\"avc1.640028" + (
            ",mp4a.40.2\"" if data["audio_index"] is not None else "\""
        )
        if subtitle is not None:
            caption = offered(data, subtitle)
            name = re.sub(r'["\r\n]', "", caption.get("title") or "Subtitles")
            language = language_code(caption.get("language") or "")
            lines.append(
                f'#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="{name}",'
                + (f'LANGUAGE="{language}",' if language and language != "und" else "")
                + f'DEFAULT=YES,AUTOSELECT=YES,FORCED=NO,URI="subs/{subtitle}.m3u8"'
            )
            info += ',SUBTITLES="subs"'
        lines.extend([f"#EXT-X-STREAM-INF:{info}", "converted.m3u8"])
        return playlist_response(lines)

    @router.api_route("/cast/{token}/hls/tv.m3u8", methods=["GET", "HEAD"])
    def cast_tv(token: str, request: Request):
        """The stream as this session plays it, for Google Cast: its player
        needs the codecs named before it fetches a piece."""
        _, data, asset, _ = cast_session(request, token)
        if data["mode"] == "copy":
            copied = "h264" if data.get("copy_source") else asset["facts"]["video_codec"]
            video, listing_name, version = CODEC_TAGS.get(copied, CODEC_TAGS["h264"]), "video.m3u8", 7
        elif data["mode"] == "hls":
            video, listing_name, version = CODEC_TAGS["h264"], "converted.m3u8", 3
        else:
            raise HTTPException(409, "Use the cast link for this video.")
        codecs = video + (",mp4a.40.2" if data["audio_index"] is not None else "")
        return playlist_response(
            [
                "#EXTM3U",
                f"#EXT-X-VERSION:{version}",
                "#EXT-X-INDEPENDENT-SEGMENTS",
                f'#EXT-X-STREAM-INF:BANDWIDTH=8000000,CODECS="{codecs}"',
                listing_name,
            ]
        )

    @router.api_route("/cast/{token}/poster.jpg", methods=["GET", "HEAD"])
    def cast_poster(token: str, request: Request):
        _, _, asset, _ = cast_session(request, token)
        path = poster_file(request.state.user, asset)
        if not path:
            raise HTTPException(404, "This title has no poster.")
        kind = mimetypes.guess_type(path.name)[0] or "image/jpeg"
        return FileResponse(path, media_type=kind)

    @router.api_route("/cast/{token}/hls/video.m3u8", methods=["GET", "HEAD"])
    def cast_video(token: str, request: Request):
        """The stream as this session plays it (what Safari and AirPlay fetch)."""
        _, data, asset, _ = cast_session(request, token)
        converted_stream(asset, data)
        return session_playlist(data)

    @router.api_route("/cast/{token}/hls/converted.m3u8", methods=["GET", "HEAD"])
    def cast_converted(token: str, request: Request):
        """Always the converted stream: the one subtitles are timed against."""
        _, data, asset, _ = cast_session(request, token)
        converted_stream(asset, data)
        return media_playlist(data)

    @router.api_route("/cast/{token}/hls/init.mp4", methods=["GET", "HEAD"])
    async def cast_copy_init(token: str, request: Request):
        row, data, asset, allowed = cast_session(request, token)
        return await serve_copy(request, row["id"], data, asset, -1, allowed)

    @router.api_route("/cast/{token}/hls/{index}.m4s", methods=["GET", "HEAD"])
    async def cast_copy_segment(token: str, index: int, request: Request):
        row, data, asset, allowed = cast_session(request, token)
        return await serve_copy(request, row["id"], data, asset, index, allowed)

    @router.api_route("/cast/{token}/hls/{index}.ts", methods=["GET", "HEAD"])
    async def cast_segment(token: str, index: int, request: Request):
        row, data, asset, allowed = cast_session(request, token)
        converted_stream(asset, data)
        return await serve_segment(request, row["id"], data, asset, index, allowed)

    @router.api_route("/cast/{token}/hls/subs/{index}.m3u8", methods=["GET", "HEAD"])
    def cast_subtitle_playlist(token: str, index: int, request: Request):
        _, data, _, _ = cast_session(request, token)
        offered(data, index)
        duration = data["duration"]
        return playlist_response(
            [
                "#EXTM3U",
                "#EXT-X-VERSION:3",
                "#EXT-X-PLAYLIST-TYPE:VOD",
                f"#EXT-X-TARGETDURATION:{max(1, math.ceil(duration))}",
                "#EXT-X-MEDIA-SEQUENCE:0",
                f"#EXTINF:{duration:.6f},",
                f"{index}.vtt",
                "#EXT-X-ENDLIST",
            ]
        )

    @router.api_route("/cast/{token}/hls/subs/{index}.vtt", methods=["GET", "HEAD"])
    async def cast_stream_subtitle(token: str, index: int, request: Request):
        _, data, asset, _ = cast_session(request, token)
        vtt = await caption_vtt(request, data, asset, index)
        return Response(with_stream_clock(vtt), media_type="text/vtt")

    @router.api_route("/cast/{token}/subtitles/{index}.vtt", methods=["GET", "HEAD"])
    async def cast_subtitle(token: str, index: int, request: Request):
        _, data, asset, _ = cast_session(request, token)
        vtt = await caption_vtt(request, data, asset, index)
        return Response(vtt, media_type="text/vtt")

    @router.put("/playback/{session_id}/progress")
    def progress(session_id: str, body: Progress, request: Request):
        _, data, asset = session(request, session_id)
        position = min(body.position, data["duration"])
        watched = bool(
            (body.ended and position >= data["duration"] - 0.5)
            or (data["duration"] > 0 and position / data["duration"] >= 0.95)
        )
        with accounts.connect() as db:
            if body.claim:
                db.execute(
                    "UPDATE watch_state SET session_id=?,sequence=-1 "
                    "WHERE user_id=? AND asset_id=? AND session_id<>?",
                    (session_id, request.state.user["id"], asset["id"], session_id),
                )
            cursor = db.execute(
                "UPDATE watch_state SET position=?,duration=?,watched=?,updated=?,sequence=? "
                "WHERE user_id=? AND asset_id=? AND session_id=? AND sequence<?",
                (
                    position,
                    data["duration"],
                    int(watched),
                    time.time(),
                    body.sequence,
                    request.state.user["id"],
                    asset["id"],
                    session_id,
                    body.sequence,
                ),
            )
        return {"saved": cursor.rowcount == 1}

    @router.post("/assets/{asset_id}/watched")
    def watched(asset_id: str, body: Watched, request: Request):
        asset = catalogue.asset(request.state.user, asset_id)
        if not asset:
            raise HTTPException(404, "Media not found.")
        duration = asset["facts"]["duration"]
        with accounts.connect() as db:
            db.execute(
                "INSERT INTO watch_state VALUES (?, ?, ?, ?, ?, ?, ?, 0) ON CONFLICT(user_id,asset_id) DO UPDATE SET "
                "position=excluded.position,watched=excluded.watched,updated=excluded.updated,session_id=excluded.session_id,sequence=0",
                (
                    request.state.user["id"],
                    asset_id,
                    duration if body.watched else 0,
                    duration,
                    int(body.watched),
                    time.time(),
                    "manual-" + secrets.token_hex(8),
                ),
            )
        return {"ok": True}

    @router.post("/playback/{session_id}/prepare")
    async def prepare_session(session_id: str, request: Request):
        _, data, asset = session(request, session_id)
        if data["mode"] in ("hls", "copy"):
            await prepare(session_id, data, asset)
        return {"ready": True, "mode": data["mode"]}

    @router.get("/playback/{session_id}/status")
    def status(session_id: str, request: Request):
        """Whether the session is open, how many pieces (or file reads) its
        browser has been given and the last error preparing one."""
        user = request.state.user
        with accounts.connect() as db:
            row = db.execute(
                "SELECT closed, expires, data FROM playback_sessions WHERE id=? AND user_id=?",
                (session_id, user["id"]),
            ).fetchone()
        if not row:
            raise HTTPException(404, "This playback session has ended. Start playback again.")
        entry = traces.get(session_id) or {}
        return {
            "open": not row["closed"] and row["expires"] > time.time(),
            "mode": json.loads(row["data"])["mode"],
            "served": entry.get("served", 0),
            "error": entry.get("error"),
        }

    @router.delete("/playback/{session_id}")
    async def close(session_id: str, request: Request):
        _, data, asset = session(request, session_id)
        with accounts.connect() as db:
            db.execute(
                "UPDATE playback_sessions SET closed=1 WHERE id=?", (session_id,)
            )
        # A direct session may have converted too, for a TV's stream.
        if data["mode"] in ("hls", "copy") or converts(asset["node_id"]):
            try:
                await nodes.execute(
                    asset["node_id"], "hls_stop", {"session_id": session_id}, timeout=10
                )
            except NodeError:
                pass
        return {"ok": True}

    app.include_router(router)
    return {
        "session": session,
        "read_response": read_response,
        # For the TV app (screens.py), which plays a session from its cast links.
        "cast_token": cast_token,
        "poster_file": poster_file,
    }

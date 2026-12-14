"""Browser-ready copies: a file a browser can play as it is, made once.

Most library files arrive as MKV, often with AC-3 or DTS sound. A browser can
decode their video (H.264, HEVC, AV1) but not the container or the sound, so
every play used to go through a live conversion. Once a file is in the library,
the computer holding it makes an MP4 beside it, in its own cache: the video
copied, the main soundtrack as AAC stereo first (copied when it is AAC
already), the other soundtracks MP4 can carry copied after it, the index at
the front (+faststart). Direct play reads that copy. The same pass reads out
every text subtitle track (WebVTT, or ASS for styled ones) into small files
beside it, recorded with the copy, so the server fetches a subtitle with an
ordinary read instead of reading the whole film again (embedded_subtitles).

Video some browsers can't decode at all (AV1 on most iPhones, HEVC in
Firefox and on older computers, anything else that isn't H.264) also gets an
H.264 copy, encoded once in the background at the lowest priority (one at a
time on each computer, every computer at once, HEVC last as most phones and
browsers decode it already): at most
1080p, 8-bit, keyframes every 2 s, every soundtrack as AAC stereo, text
subtitles. Every browser plays it directly, so a play never waits on a live
conversion. HDR video is left to the live conversion for now (no tone mapping
in the packaged tools). Quick copies come first; one encode runs at a time.

The library file is never changed or removed: it stays the copy of record,
with every soundtrack and subtitle it came with (image subtitles and styled
ASS included). Deterministic plumbing, no model call. A copy is only made with
room to spare (at least 20 GiB and 15% of the disk free afterwards); a
copy whose library file changed or went away is removed.
"""

import asyncio
import hashlib
import json
import logging
import os
import shutil
import time
from pathlib import Path

from .hls_cache import LOUDNESS, STEREO
from .media_state import file_version

log = logging.getLogger(__name__)

COPY_CODECS = ("h264", "hevc", "av1")
BROWSER_AUDIO = ("aac", "mp3", "opus", "vorbis")  # What direct play accepts first.
MP4_AUDIO = ("aac", "ac3", "eac3", "mp3", "opus", "flac", "alac")  # Copied as they are.
# Copies carry no subtitles: Sparrow sends its own, read from the library file,
# and a TV or phone playing a copy itself showed the file's whatever the
# viewer chose (an MP4 always marks one subtitle track to show).
TICK = 600  # Seconds between looks for files that need a copy.
RETRY = 24 * 3600  # A copy that failed is tried again a day later.


def needs_copy(facts, path):
    """A browser could play this file's video, but not the file itself."""
    if facts.get("video_codec") not in COPY_CODECS:
        return False
    audio = facts.get("audio_tracks") or []
    container = Path(path).suffix.lower() in (".mp4", ".m4v")
    return not container or bool(audio and audio[0]["codec"] not in BROWSER_AUDIO)


def needs_universal(facts):
    """Video only some browsers decode: everything but H.264."""
    return bool(facts.get("video_codec")) and facts["video_codec"] != "h264"


def main_audio(facts):
    audio = facts.get("audio_tracks") or []
    return next((t for t in audio if t.get("default")), audio[0] if audio else None)


# ── On the computer holding the file ──────────────────────────────────────


async def make_copy(executor, root_id, relative, source, args):
    from .node_executor import TEXT_SUBTITLE_CODECS, NodeError, probe_file, run_media

    version = file_version(source)
    if args.get("version") != version:
        raise NodeError("The file changed since it was checked. Refresh it first.")
    folder = Path(executor.cache_root) / "playable"
    folder.mkdir(parents=True, exist_ok=True)
    prune(executor, folder)
    key = hashlib.sha256(
        json.dumps([root_id, relative, version], sort_keys=True).encode()
    ).hexdigest()[:32]
    out, note = folder / f"{key}.mp4", folder / f"{key}.json"
    if out.is_file() and note.is_file():
        record = json.loads(note.read_text())
        # Made with today's sound, or made again (it's quick).
        if record.get("version") == file_version(out) and record.get("loudness") == LOUDNESS:
            return record
    facts = await probe_file(source)
    if not needs_copy(facts, source):
        raise NodeError("This file already plays in a browser as it is.")
    disk = shutil.disk_usage(folder)
    if disk.free - facts["size_bytes"] < max(20 * 1024**3, disk.total * 15 // 100):
        raise NodeError("Not enough free space for a browser-ready copy; it plays converted.")
    stream = json.loads(
        await run_media(
            "ffprobe", "-select_streams", str(facts["video_index"]),
            "-show_entries", "stream=pix_fmt,profile", "-of", "json", source, timeout=45,
        )
    )["streams"][0]
    first = main_audio(facts)
    maps = ["-map", f'0:{facts["video_index"]}']
    codecs = ["-c", "copy"]
    if facts["video_codec"] == "hevc":
        codecs += ["-tag:v", "hvc1"]  # Safari plays HEVC only tagged hvc1.
    audio_out = 0
    if first:
        # The main soundtrack first, as levelled stereo (STEREO); then every
        # soundtrack as it is.
        maps += ["-map", f'0:{first["index"]}']
        codecs += ["-filter:a:0", STEREO, "-c:a:0", "aac", "-b:a:0", "192k", "-ac:a:0", "2",
                   "-metadata:s:a:0", "title=Stereo"]
        audio_out = 1
        for track in facts["audio_tracks"]:
            if track["codec"] not in MP4_AUDIO:
                continue  # Kept in the library file; MP4 can't carry it.
            maps += ["-map", f'0:{track["index"]}']
            audio_out += 1
        codecs += ["-disposition:a", "0", "-disposition:a:0", "default"]
    part = folder / f"{key}.part.mp4"
    # Every text subtitle track, read out in the same pass (the copy reads the
    # whole file anyway): kept beside the copy for the server to fetch.
    subtitle_parts = {
        t["index"]: folder / f"{key}.s{t['index']}.part.{'ass' if t['codec'] in ('ass', 'ssa') else 'vtt'}"
        for t in facts.get("subtitle_tracks") or [] if t["codec"] in TEXT_SUBTITLE_CODECS
    }

    async def copy(subtitles):
        await run_media(
            "ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error",
            "-i", source, *maps, *codecs, "-dn", "-movflags", "+faststart",
            "-f", "mp4", "-y", part,
            *[arg for index, target in subtitles.items() for arg in (
                "-map", f"0:{index}", "-f", "ass" if target.suffix == ".ass" else "webvtt", "-y", target)],
            timeout=3600,
            # Reads and writes the whole film: never ahead of a stream.
            background=True,
        )

    subtitles = {}
    try:
        try:
            await copy(subtitle_parts)
        except NodeError:
            if not subtitle_parts:
                raise
            # A subtitle track ffmpeg can't write must not cost the copy: the
            # server reads them out itself.
            log.info("Subtitles not read out with the copy of %s; copying without them", relative)
            for spare in subtitle_parts.values():
                spare.unlink(missing_ok=True)
            subtitle_parts = {}
            await copy({})
        made = await probe_file(part)
        if (
            # A file's length can include a subtitle that outlasts the picture.
            abs(made["duration"] - facts["duration"]) > max(2.0, facts["duration"] * 0.005)
            or made["video_codec"] != facts["video_codec"]
            or len(made["audio_tracks"]) != audio_out
            or made["subtitle_tracks"]
        ):
            raise NodeError("The browser-ready copy didn't match the file; it plays converted.")
        if file_version(source) != version:
            raise NodeError("The file changed while it was copied.")
        os.replace(part, out)
        for index, spare in subtitle_parts.items():
            if not spare.is_file() or spare.stat().st_size > 16 * 1024 * 1024:
                continue
            kept = spare.with_name(spare.name.replace(".part.", "."))
            os.replace(spare, kept)
            subtitles[str(index)] = {
                "root_id": "cache",
                "path": f"playable/{kept.name}",
                "version": file_version(kept),
                "format": kept.suffix[1:],
            }
    finally:
        part.unlink(missing_ok=True)
        for spare in subtitle_parts.values():
            spare.unlink(missing_ok=True)
    record = {
        "root_id": "cache",
        "path": f"playable/{out.name}",
        "version": file_version(out),
        "source": {"root_id": root_id, "path": relative, "version": version},
        "audio_source": first["index"] if first else None,
        "video_codec": facts["video_codec"],
        "pix_fmt": stream.get("pix_fmt", ""),
        "profile": stream.get("profile", ""),
        "loudness": LOUDNESS,
        "made": time.time(),
        # Text subtitle tracks read out in the same pass: index -> its file.
        "subtitles": subtitles,
    }
    note.write_text(json.dumps(record))
    return record


HDR_TRANSFERS = ("smpte2084", "arib-std-b67")
_encoding = {}  # Copy key -> the encode making it, which a second ask joins.


async def make_universal(executor, root_id, relative, source, args):
    """The H.264 copy every browser plays (see the module notes). Asked again
    while it is being made (the server restarted), the ask joins that encode."""
    key = json.dumps([str(source), args.get("version")], sort_keys=True)
    if key not in _encoding:
        _encoding[key] = asyncio.ensure_future(
            _make_universal(executor, root_id, relative, source, args)
        )
        _encoding[key].add_done_callback(
            # Popped, and its outcome read so a failure no one awaits isn't logged.
            lambda done: (_encoding.pop(key, None), done.cancelled() or done.exception())
        )
    return await asyncio.shield(_encoding[key])


async def _make_universal(executor, root_id, relative, source, args):
    from .node_executor import NodeError, probe_file, run_media

    version = file_version(source)
    if args.get("version") != version:
        raise NodeError("The file changed since it was checked. Refresh it first.")
    folder = Path(executor.cache_root) / "playable"
    folder.mkdir(parents=True, exist_ok=True)
    prune(executor, folder)
    key = hashlib.sha256(
        json.dumps([root_id, relative, version, "h264"], sort_keys=True).encode()
    ).hexdigest()[:32]
    out, note = folder / f"{key}.mp4", folder / f"{key}.json"
    if out.is_file() and note.is_file():
        record = json.loads(note.read_text())
        if record.get("version") == file_version(out):
            if record.get("loudness") == LOUDNESS:
                return record
            # Made with older sound: only the sound is made again.
            record = await _resound(source, out, folder / f"{key}.part.mp4", record)
            note.write_text(json.dumps(record))
            return record
    facts = await probe_file(source)
    if not needs_universal(facts):
        raise NodeError("This video already plays in every browser.")
    stream = json.loads(
        await run_media(
            "ffprobe", "-select_streams", str(facts["video_index"]),
            "-show_entries", "stream=color_transfer", "-of", "json", source, timeout=45,
        )
    )["streams"][0]
    if stream.get("color_transfer") in HDR_TRANSFERS:
        raise NodeError("HDR video plays converted live for now.")
    # About 8 Mb/s at most for 1080p: room for the copy and the margin.
    estimate = int(facts["duration"] * 1_000_000)
    disk = shutil.disk_usage(folder)
    if disk.free - estimate < max(20 * 1024**3, disk.total * 15 // 100):
        raise NodeError("Not enough free space for a copy every browser plays; it plays converted.")
    first = main_audio(facts)
    audio = facts.get("audio_tracks") or []
    ordered = ([first] if first else []) + [t for t in audio if first and t["index"] != first["index"]]
    maps = ["-map", f'0:{facts["video_index"]}']
    for track in ordered:
        maps += ["-map", f'0:{track["index"]}']
    codecs = [
        "-c:v", "libx264", "-preset", "faster", "-crf", "20",
        "-profile:v", "high", "-level:v", "4.1", "-pix_fmt", "yuv420p",
        "-maxrate", "8M", "-bufsize", "16M",
        "-vf", "scale=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-force_key_frames", "expr:gte(t,n_forced*2)",
    ]
    if ordered:
        codecs += ["-filter:a", STEREO, "-c:a", "aac", "-b:a", "160k", "-ac", "2",
                   "-disposition:a", "0", "-disposition:a:0", "default"]
    part = folder / f"{key}.part.mp4"
    try:
        await run_media(
            "ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error",
            "-i", source, *maps, *codecs, "-dn", "-map_chapters", "-1",
            "-movflags", "+faststart", "-f", "mp4", "-y", part,
            # A slow computer encodes at about real time; the rest is margin.
            timeout=max(3600, facts["duration"] * 3 + 900), background=True,
        )
        made = await probe_file(part)
        if (
            abs(made["duration"] - facts["duration"]) > max(2.0, facts["duration"] * 0.005)
            or made["video_codec"] != "h264"
            or len(made["audio_tracks"]) != len(ordered)
            or made["subtitle_tracks"]
        ):
            raise NodeError("The copy every browser plays didn't match the file; it plays converted.")
        if file_version(source) != version:
            raise NodeError("The file changed while it was copied.")
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    record = {
        "root_id": "cache",
        "path": f"playable/{out.name}",
        "version": file_version(out),
        "source": {"root_id": root_id, "path": relative, "version": version},
        "audio_source": first["index"] if first else None,
        # Library soundtrack index -> its place among the copy's soundtracks.
        "audio_order": [t["index"] for t in ordered],
        "video_codec": "h264",
        "pix_fmt": "yuv420p",
        "loudness": LOUDNESS,
        "made": time.time(),
    }
    note.write_text(json.dumps(record))
    return record


async def _resound(source, out, part, record):
    """A copy made with older sound: its picture kept as it is, every
    soundtrack made again from the library file (STEREO), and no subtitles
    (copies carry none: see the note by MP4_AUDIO). Minutes, not the hours of a picture."""
    from .node_executor import NodeError, probe_file, run_media

    before = await probe_file(out)
    disk = shutil.disk_usage(out.parent)
    if disk.free - before["size_bytes"] < max(20 * 1024**3, disk.total * 15 // 100):
        raise NodeError("Not enough free space to make the copy's sound again.")
    order = record.get("audio_order") or []
    maps = ["-map", "0:v:0"]
    for index in order:
        maps += ["-map", f"1:{index}"]
    codecs = ["-c:v", "copy"]
    if order:
        codecs += ["-filter:a", STEREO, "-c:a", "aac", "-b:a", "160k", "-ac", "2",
                   "-disposition:a", "0", "-disposition:a:0", "default"]
    try:
        await run_media(
            "ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error",
            "-i", out, "-i", source, *maps, *codecs, "-dn", "-map_chapters", "-1",
            "-movflags", "+faststart", "-f", "mp4", "-y", part,
            timeout=max(1800, before["duration"]), background=True,
        )
        made = await probe_file(part)
        if (
            abs(made["duration"] - before["duration"]) > max(2.0, before["duration"] * 0.005)
            or made["video_codec"] != before["video_codec"]
            or len(made["audio_tracks"]) != len(order)
            or made["subtitle_tracks"]
        ):
            raise NodeError("The copy's new sound didn't match it; the copy was kept as it was.")
        if file_version(source) != record["source"]["version"]:
            raise NodeError("The file changed while the copy's sound was made.")
        os.replace(part, out)
    finally:
        part.unlink(missing_ok=True)
    return {**record, "version": file_version(out), "loudness": LOUDNESS, "resounded": time.time()}


def prune(executor, folder):
    """Remove copies whose library file changed or is gone, and stray parts."""
    for note in folder.glob("*.json"):
        try:
            record = json.loads(note.read_text())
            source = record["source"]
            current = executor.path(source["root_id"], source["path"])
            keep = current.is_file() and file_version(current) == source["version"]
        except Exception:  # Unreadable note or a source outside the roots now.
            keep = False
        if not keep:
            (folder / (note.stem + ".mp4")).unlink(missing_ok=True)
            for subtitle in folder.glob(note.stem + ".s*"):
                subtitle.unlink(missing_ok=True)
            note.unlink(missing_ok=True)
    for part in [*folder.glob("*.part.mp4"), *folder.glob("*.part.vtt"), *folder.glob("*.part.ass")]:
        if time.time() - part.stat().st_mtime > 4 * 3600:
            part.unlink(missing_ok=True)


# ── On the server: which files need a copy, one at a time ─────────────────


class PlayableCopies:
    def __init__(self, accounts, nodes, settings=None):
        self.accounts, self.nodes = accounts, nodes
        self.settings = settings  # The server's config, read each pass.
        self.wake = asyncio.Event()
        # Called with the asset id once a quick copy is made (its subtitles,
        # read out in the same pass, are then fetched: embedded_subtitles).
        self.copied = None
        self.quick = asyncio.Lock()  # One pass over quick copies at a time.

    def everywhere(self):
        """Whether H.264 copies are kept (Computers → Playback copies)."""
        return bool(getattr(self.settings(), "universal_copies", True)) if self.settings else True

    def usage(self):
        """What the H.264 copies take, for the setting."""
        count = size = 0
        with self.accounts.connect() as db:
            for row in db.execute("SELECT data FROM assets"):
                copy = json.loads(row["data"]).get("universal")
                if copy:
                    count += 1
                    size += (copy.get("version") or {}).get("size_bytes", 0)
        return {
            "on": self.everywhere(),
            "count": count,
            "size_bytes": size,
            "waiting": len(self.pending("universal")),
        }

    def _save(self, asset_id, key, value):
        """Set (or, with None, remove) one entry of an asset's record."""
        with self.accounts.connect() as db:
            row = db.execute("SELECT data FROM assets WHERE id=?", (asset_id,)).fetchone()
            if not row:
                return
            data = json.loads(row["data"])
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
            from .node_executor import canonical

            db.execute("UPDATE assets SET data=? WHERE id=?", (canonical(data), asset_id))

    def pending(self, kind="playable"):
        """Assets on a computer that can make copies, still needing one:
        ``playable`` the quick browser-ready copy, ``universal`` the H.264 one."""
        if kind == "universal" and not self.everywhere():
            return []
        wanted = needs_copy if kind == "playable" else (lambda facts, path: needs_universal(facts))
        online = {
            n["id"]: n for n in self.nodes.list()
            if n["online"] and not n["disabled"] and n["capabilities"].get(kind)
        }
        with self.accounts.connect() as db:
            rows = db.execute("SELECT id,node_id,root_id,path,data FROM assets").fetchall()
        out = []
        for row in rows:
            if row["node_id"] not in online or row["root_id"] == "cache":
                continue
            data = json.loads(row["data"])
            facts = data.get("facts") or {}
            if not facts.get("version") or not wanted(facts, row["path"]):
                continue
            copy = data.get(kind) or {}
            if (copy.get("source") or {}).get("version") == facts["version"] and (
                # Made with older sound, on a computer that makes today's.
                copy.get("loudness") == LOUDNESS
                or online[row["node_id"]]["capabilities"].get("loudness", 0) < LOUDNESS
            ):
                continue
            failed = data.get(f"{kind}_failed") or {}
            if failed.get("version") == facts["version"] and time.time() - failed.get("at", 0) < RETRY:
                continue
            out.append((row["id"], row["node_id"], row["root_id"], row["path"], facts))
        return out

    async def forget_universal(self):
        """Playback copies switched off: remove the H.264 copies there are, on
        each computer that is on (the rest when they're back)."""
        from .node_executor import NodeError

        online = {
            n["id"] for n in self.nodes.list()
            if n["online"] and n["capabilities"].get("media_remove")
        }
        with self.accounts.connect() as db:
            rows = db.execute("SELECT id,node_id,data FROM assets").fetchall()
        for row in rows:
            data = json.loads(row["data"])
            copy = data.get("universal")
            if not copy:
                if "universal_failed" in data:
                    self._save(row["id"], "universal_failed", None)
                continue
            if row["node_id"] not in online:
                continue
            try:
                await self.nodes.execute(
                    row["node_id"], "playable_remove",
                    {"root_id": "cache", "path": copy["path"]}, timeout=60,
                )
            except (NodeError, OSError) as exc:
                log.info("Copy of %s not removed: %s", row["id"], exc)
                continue
            self._save(row["id"], "universal", None)
            self._save(row["id"], "universal_failed", None)
            log.info("Copy every browser plays removed for %s", row["id"])

    async def run_pending(self):
        if not self.everywhere():
            await self.forget_universal()
        await self.run_quick()
        # One encode at a time on each computer, every computer at once; video
        # the fewest browsers decode first (HEVC plays on Apple devices and in
        # most Chrome). Quick copies for files that landed meanwhile are made
        # between encodes.
        queues = {}
        for item in sorted(
            self.pending("universal"), key=lambda i: i[4].get("video_codec") == "hevc"
        ):
            queues.setdefault(item[1], []).append(item)

        async def encode(items):
            for item in items:
                if not self.everywhere():
                    return  # Switched off meanwhile: the next pass removes them.
                await self.make_universal(*item)
                await self.run_quick()

        await asyncio.gather(*(encode(items) for items in queues.values()))

    async def make_universal(self, asset_id, node_id, root_id, path, facts):
        from .node_executor import NodeError

        args = {"root_id": root_id, "path": path, "version": facts["version"]}
        started = time.time()
        try:
            record = await self.nodes.execute(
                node_id, "playable_universal", args,
                timeout=max(3700, facts.get("duration", 0) * 3 + 1000),
            )
        except (NodeError, OSError) as exc:
            log.info("Copy every browser plays of %s not made: %s", asset_id, exc)
            self._save(asset_id, "universal_failed", {
                "version": facts["version"], "at": time.time(), "error": str(exc)[:300],
            })
            return
        try:
            # Its keyframe index, so a copied stream from it starts at once.
            await self.nodes.execute(
                node_id, "hls_keyframes",
                {k: record[k] for k in ("root_id", "path", "version")}, timeout=900,
            )
        except (NodeError, OSError) as exc:
            log.info("Keyframes of the copy of %s not read: %s", asset_id, exc)
        self._save(asset_id, "universal", record)
        log.info("Copy every browser plays made for %s in %.0f s", asset_id, time.time() - started)

    async def run_quick(self):
        async with self.quick:
            await self._run_quick()

    async def _run_quick(self):
        from .node_executor import NodeError

        for asset_id, node_id, root_id, path, facts in self.pending():
            args = {"root_id": root_id, "path": path, "version": facts["version"]}
            try:
                # The keyframe index too, so the first play needn't read the file.
                await self.nodes.execute(node_id, "hls_keyframes", args, timeout=900)
                record = await self.nodes.execute(node_id, "playable_copy", args, timeout=3700)
            except (NodeError, OSError) as exc:
                log.info("Browser-ready copy of %s not made: %s", asset_id, exc)
                self._save(asset_id, "playable_failed", {
                    "version": facts["version"], "at": time.time(), "error": str(exc)[:300],
                })
                continue
            self._save(asset_id, "playable", record)
            log.info("Browser-ready copy made for %s", asset_id)
            if self.copied:
                self.copied(asset_id)

    async def loop(self):
        await asyncio.sleep(60)  # Let the server finish starting first.
        while True:
            self.wake.clear()
            try:
                await self.run_pending()
            except Exception:  # A look that fails must not end the loop.
                log.exception("Browser-ready copies: look failed")
            try:
                await asyncio.wait_for(self.wake.wait(), TICK)
            except asyncio.TimeoutError:
                pass

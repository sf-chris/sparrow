"""Browser-ready copies: a file a browser can play as it is, made once.

Most library files arrive as MKV, often with AC-3 or DTS sound. A browser can
decode their video (H.264, HEVC, AV1) but not the container or the sound, so
every play used to go through a live conversion. Once a file is in the library,
the computer holding it makes an MP4 beside it, in its own cache: the video
copied, the main soundtrack as AAC stereo first (copied when it is AAC
already), the other soundtracks MP4 can carry copied after it, text subtitles
as MP4 text, the index at the front (+faststart). Direct play reads that copy.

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

from .media_state import file_version

log = logging.getLogger(__name__)

COPY_CODECS = ("h264", "hevc", "av1")
BROWSER_AUDIO = ("aac", "mp3", "opus", "vorbis")  # What direct play accepts first.
MP4_AUDIO = ("aac", "ac3", "eac3", "mp3", "opus", "flac", "alac")  # Copied as they are.
MP4_TEXT = ("subrip", "mov_text", "text")
TICK = 600  # Seconds between looks for files that need a copy.
RETRY = 24 * 3600  # A copy that failed is tried again a day later.


def needs_copy(facts, path):
    """A browser could play this file's video, but not the file itself."""
    if facts.get("video_codec") not in COPY_CODECS:
        return False
    audio = facts.get("audio_tracks") or []
    container = Path(path).suffix.lower() in (".mp4", ".m4v")
    return not container or bool(audio and audio[0]["codec"] not in BROWSER_AUDIO)


def main_audio(facts):
    audio = facts.get("audio_tracks") or []
    return next((t for t in audio if t.get("default")), audio[0] if audio else None)


# ── On the computer holding the file ──────────────────────────────────────


async def make_copy(executor, root_id, relative, source, args):
    from .node_executor import NodeError, probe_file, run_media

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
        if record.get("version") == file_version(out):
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
        maps += ["-map", f'0:{first["index"]}']
        if first["codec"] != "aac":
            codecs += ["-c:a:0", "aac", "-b:a:0", "192k", "-ac:a:0", "2",
                       "-metadata:s:a:0", "title=Stereo"]
        audio_out = 1
        for track in facts["audio_tracks"]:
            if track["codec"] not in MP4_AUDIO:
                continue  # Kept in the library file; MP4 can't carry it.
            if track["index"] == first["index"] and first["codec"] == "aac":
                continue  # Already first, as it is.
            maps += ["-map", f'0:{track["index"]}']
            audio_out += 1
        codecs += ["-disposition:a", "0", "-disposition:a:0", "default"]
    texts = [t for t in facts["subtitle_tracks"] if t["codec"] in MP4_TEXT]
    for track in texts:
        maps += ["-map", f'0:{track["index"]}']
    if texts:
        codecs += ["-c:s", "mov_text"]
    part = folder / f"{key}.part.mp4"
    try:
        await run_media(
            "ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error",
            "-i", source, *maps, *codecs, "-dn", "-movflags", "+faststart",
            "-f", "mp4", "-y", part, timeout=3600,
        )
        made = await probe_file(part)
        if (
            # A file's length can include a subtitle that outlasts the picture.
            abs(made["duration"] - facts["duration"]) > max(2.0, facts["duration"] * 0.005)
            or made["video_codec"] != facts["video_codec"]
            or len(made["audio_tracks"]) != audio_out
            or len(made["subtitle_tracks"]) != len(texts)
        ):
            raise NodeError("The browser-ready copy didn't match the file; it plays converted.")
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
        "video_codec": facts["video_codec"],
        "pix_fmt": stream.get("pix_fmt", ""),
        "profile": stream.get("profile", ""),
        "made": time.time(),
    }
    note.write_text(json.dumps(record))
    return record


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
            note.unlink(missing_ok=True)
    for part in folder.glob("*.part.mp4"):
        if time.time() - part.stat().st_mtime > 4 * 3600:
            part.unlink(missing_ok=True)


# ── On the server: which files need a copy, one at a time ─────────────────


class PlayableCopies:
    def __init__(self, accounts, nodes):
        self.accounts, self.nodes = accounts, nodes
        self.wake = asyncio.Event()

    def _save(self, asset_id, key, value):
        with self.accounts.connect() as db:
            row = db.execute("SELECT data FROM assets WHERE id=?", (asset_id,)).fetchone()
            if not row:
                return
            data = json.loads(row["data"])
            data[key] = value
            from .node_executor import canonical

            db.execute("UPDATE assets SET data=? WHERE id=?", (canonical(data), asset_id))

    def pending(self):
        """Assets on a computer that can make copies, still needing one."""
        online = {
            n["id"]: n for n in self.nodes.list()
            if n["online"] and not n["disabled"] and n["capabilities"].get("playable")
        }
        with self.accounts.connect() as db:
            rows = db.execute("SELECT id,node_id,root_id,path,data FROM assets").fetchall()
        out = []
        for row in rows:
            if row["node_id"] not in online or row["root_id"] == "cache":
                continue
            data = json.loads(row["data"])
            facts = data.get("facts") or {}
            if not facts.get("version") or not needs_copy(facts, row["path"]):
                continue
            copy = data.get("playable") or {}
            if (copy.get("source") or {}).get("version") == facts["version"]:
                continue
            failed = data.get("playable_failed") or {}
            if failed.get("version") == facts["version"] and time.time() - failed.get("at", 0) < RETRY:
                continue
            out.append((row["id"], row["node_id"], row["root_id"], row["path"], facts))
        return out

    async def run_pending(self):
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

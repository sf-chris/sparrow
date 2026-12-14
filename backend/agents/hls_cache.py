"""Bounded, seekable browser streams beside storage.

A static, authorized VOD playlist can request any piece. A contiguous ffmpeg
producer starts at the requested point and writes atomic piece files. A seek
beyond the prepared window restarts that producer at the new point.

Two kinds of stream:

- copy: the video as it is, cut at its own keyframes into fragmented MP4
  pieces, with only the sound made browser-friendly (stereo AAC-LC, always). For a browser that can decode the video, so nothing is
  re-encoded and the picture keeps its quality; a piece takes a fraction of a
  second. The pieces follow a keyframe index read once per file version
  (``keyframes``) and kept beside the stream cache.
- convert: H.264/AAC MPEG-TS pieces, for a browser or TV that can't decode the
  video. The opening comes in 2-second pieces so the picture starts sooner,
  then 6-second ones. A session started before this plan ("plan" absent)
  keeps 6-second pieces throughout.
"""

import asyncio
import hashlib
import json
import os
import re
import shutil
import struct
import time
from pathlib import Path

from .node_executor import LOUDNESS, NodeError, executable, probe_file, file_version, run_media

VERSION = 2  # What a server can ask this node for; see capabilities()["hls"].
OPENING = (2, 2, 2)  # Converted pieces at the start: the picture starts sooner.
SEGMENT = 6  # Every converted piece after the opening.
COPY_GROUP = 2.0  # A copied piece runs from a keyframe to the first one 2 s on.
COPY_CODECS = ("h264", "hevc", "av1")  # Video a browser can take as it is, in MP4.
# Every soundtrack Sparrow makes, in streams and copies alike: stereo at the
# loudness streaming services play at. A film mixed for the cinema sits near
# -24 LUFS with its dialogue far below the effects, and was very quiet on a TV.
# Folded to stereo with the centre (dialogue) channel at full level, then
# levelled to -16 LUFS with its range narrowed (EBU R128), it's clear at an
# ordinary volume. Changing it? Count the change in node_executor.LOUDNESS:
# copies made before have their sound made again.
STEREO = "aresample=ochl=stereo:clev=1,loudnorm=I=-16:TP=-2:LRA=7,aresample=48000"
LOOKAHEAD = 6  # Copied pieces prepared ahead of the newest one asked for.
WAIT = 90.0  # Seconds a request waits for its piece.
CONVERSIONS = 2  # Converting producers at once on one computer.
STREAMS = 8  # Producers of any kind at once.
# Errors this long with no piece yet: the video can't be read here. Say so now,
# not after the 90 s wait (an undecodable video logs an error per frame).
NOISY_LOG = 16 * 1024
# Copied pieces are stamped 10 s on from the source's own clock, so nothing is
# negative (B-frames decode before 0) and pieces from any producer line up.
CLOCK_US = 10_000_000
GRACE_US = 500_000  # A fragment's decode time sits a frame or two before its keyframe.


def convert_plan(duration, plan=VERSION):
    """Start times of the converted pieces: 0, 2, 4, 6, 12, 18 ...

    A session from before the short opening (plan 1) has 0, 6, 12 ..."""
    starts, at = [], 0.0
    for length in OPENING if plan >= 2 else ():
        if at >= duration:
            return starts
        starts.append(at)
        at += length
    while at < duration:
        starts.append(at)
        at += SEGMENT
    return starts


def copy_plan(keyframes_us, group=COPY_GROUP):
    """Which keyframes start a copied piece: the first, then each one at least
    ``group`` seconds after the last piece began."""
    if not keyframes_us:
        return []
    picks = [0]
    step = int(group * 1_000_000)
    for i in range(1, len(keyframes_us)):
        if keyframes_us[i] - keyframes_us[picks[-1]] >= step:
            picks.append(i)
    return picks


def seconds(us):
    """Microseconds as the exact decimal ffmpeg reads back."""
    return f"{us // 1_000_000}.{us % 1_000_000:06d}"


def bit_depth(pix_fmt):
    found = re.search(r"p(\d+)", pix_fmt or "")
    return int(found.group(1)) if found and found.group(1) in ("10", "12", "16") else 8


# ── Fragmented MP4 boxes, as much as the splitter needs ────────────────────


def children(data, start=0, end=None):
    end = len(data) if end is None else end
    at = start
    while at + 8 <= end:
        size, kind = struct.unpack(">I4s", data[at : at + 8])
        head = 8
        if size == 1:
            size = struct.unpack(">Q", data[at + 8 : at + 16])[0]
            head = 16
        elif size == 0:
            size = end - at
        if size < head:
            return
        yield kind, at + head, at + size
        at += size


def child(data, kind, start=0, end=None):
    return next(((s, e) for k, s, e in children(data, start, end) if k == kind), None)


def full_box_int(data, start, v0, v1):
    """A 32-bit field of a versioned box: at offset v0, or v1 in version 1."""
    at = start + (v1 if data[start] else v0)
    return struct.unpack(">I", data[at : at + 4])[0]


def video_track(moov):
    """(track id, timescale) of the video track in an init segment's moov."""
    for kind, start, end in children(moov, 8):
        if kind != b"trak":
            continue
        tkhd, mdia = child(moov, b"tkhd", start, end), child(moov, b"mdia", start, end)
        if not tkhd or not mdia:
            continue
        hdlr, mdhd = child(moov, b"hdlr", *mdia), child(moov, b"mdhd", *mdia)
        if not hdlr or not mdhd or moov[hdlr[0] + 8 : hdlr[0] + 12] != b"vide":
            continue
        return full_box_int(moov, tkhd[0], 12, 20), full_box_int(moov, mdhd[0], 12, 20)
    return None


def fragment_time(moof, track):
    """When a fragment's video begins (its decode time), in the track's units."""
    for kind, start, end in children(moof, 8):
        if kind != b"traf":
            continue
        tfhd, tfdt = child(moof, b"tfhd", start, end), child(moof, b"tfdt", start, end)
        if not tfhd or not tfdt:
            continue
        if struct.unpack(">I", moof[tfhd[0] + 4 : tfhd[0] + 8])[0] != track:
            continue
        if moof[tfdt[0]]:
            return struct.unpack(">Q", moof[tfdt[0] + 4 : tfdt[0] + 12])[0]
        return struct.unpack(">I", moof[tfdt[0] + 4 : tfdt[0] + 8])[0]
    return None


class HLSCache:
    def __init__(self, cache_root):
        self.root = Path(cache_root) / "hls"
        self.root.mkdir(parents=True, exist_ok=True)
        self.indexes = Path(cache_root) / "keyframes"
        self.jobs = {}
        self.scans = {}
        self.lock = asyncio.Lock()

    def prune(self, keep=""):
        folders = []
        total = 0
        for folder in self.root.iterdir():
            if not folder.is_dir():
                continue
            size = sum(p.stat().st_size for p in folder.iterdir() if p.is_file())
            total += size
            folders.append((folder.stat().st_mtime, folder, size))
        for modified, folder, size in sorted(folders):
            if folder.name.startswith(keep or "\0") or folder.name in self.jobs:
                continue
            if time.time() - modified > 24 * 3600 or total > 8 * 1024**3:
                shutil.rmtree(folder, ignore_errors=True)
                total -= size

    async def stop(self, session_id):
        for key in (session_id, session_id + "-copy"):
            job = self.jobs.pop(key, None)
            if job:
                await self._end(job)
        return {"stopped": True}

    async def _end(self, job):
        process = job["process"]
        if process.returncode is None:
            process.kill()
            await process.wait()
        for task in ("watchdog", "splitter"):
            if job.get(task):
                job[task].cancel()

    # ── The keyframe index ─────────────────────────────────────────────────

    async def keyframes(self, source, args):
        """Where the video's keyframes are, read once per file version. The
        whole file is read, so a large film takes a few seconds the first time."""
        version = file_version(source)
        if args.get("version") and args["version"] != version:
            raise NodeError("The video changed. Refresh it before continuing.")
        key = hashlib.sha256(
            json.dumps([str(source), version], sort_keys=True).encode()
        ).hexdigest()[:32]
        saved = self.indexes / f"{key}.json"
        if saved.is_file():
            try:
                return json.loads(saved.read_text())
            except ValueError:
                saved.unlink(missing_ok=True)
        # One read per file, however many requests arrive while it runs.
        if key not in self.scans:
            self.scans[key] = asyncio.ensure_future(self._scan(source, version, saved))
            self.scans[key].add_done_callback(lambda _: self.scans.pop(key, None))
        scan = asyncio.shield(self.scans[key])
        # A caller that can't wait (a play starting) gets a timeout while the
        # read goes on, so the next play has it.
        return await (asyncio.wait_for(scan, float(args["wait"])) if args.get("wait") else scan)

    async def _scan(self, source, version, saved):
        facts = await probe_file(source)
        video = facts["video_index"]
        stream = json.loads(
            await run_media(
                "ffprobe", "-select_streams", str(video), "-show_entries",
                "stream=codec_name,time_base,pix_fmt,profile,level", "-of", "json",
                source, timeout=45,
            )
        )["streams"][0]
        num, den = (int(x) for x in stream.get("time_base", "1/1000").split("/"))
        listing = await run_media(
            "ffprobe", "-select_streams", str(video), "-show_entries", "packet=pts,flags",
            "-of", "csv=p=0", source, timeout=900,
            # A whole-file read: at the lowest priority, beside streams.
            background=True,
        )
        found = set()
        for line in listing.decode(errors="replace").splitlines():
            pts, _, flags = line.partition(",")
            if "K" in flags and pts.strip().lstrip("-").isdigit():
                # Rounded down: a seek to it never lands after the keyframe.
                found.add(int(pts) * num * 1_000_000 // den)
        if version != file_version(source):
            raise NodeError("The video changed while its keyframes were read.")
        keyframes = sorted(t for t in found if t >= 0)
        if not keyframes:
            raise NodeError("This video lists no keyframes, so it can only be converted.")
        index = {
            "version": version,
            "codec": stream.get("codec_name", ""),
            "pix_fmt": stream.get("pix_fmt", ""),
            "profile": stream.get("profile", ""),
            "level": stream.get("level", 0),
            "bit_depth": bit_depth(stream.get("pix_fmt", "")),
            "keyframes_us": keyframes,
        }
        self.indexes.mkdir(parents=True, exist_ok=True)
        # Indexes are small (a few KB a film); keep the newest few thousand.
        kept = sorted(self.indexes.glob("*.json"), key=lambda p: p.stat().st_mtime)
        for old in kept[:-3000]:
            old.unlink(missing_ok=True)
        spare = saved.with_suffix(".part")
        spare.write_text(json.dumps(index))
        os.replace(spare, saved)
        return index

    # ── Pieces ─────────────────────────────────────────────────────────────

    async def segment(self, source, args):
        session_id = args.get("session_id", "")
        if not re.fullmatch("[a-f0-9]{32}", session_id):
            raise NodeError("Invalid playback session.")
        index = int(args.get("index", -1))
        if file_version(source) != args["version"]:
            raise NodeError("The video changed after playback began.")
        if args.get("kind") == "copy":
            return await self._copy(source, session_id, index, args)
        if index < 0:
            raise NodeError("Invalid playback segment.")
        return await self._convert(source, session_id, index, args)

    def _audio(self, facts, args):
        """The chosen soundtrack as levelled stereo AAC-LC (STEREO), in every
        stream. Never copied,
        even when it is AAC already: HE-AAC and 5.1 AAC play in some browsers
        and stall others (an iPhone took a 5.1 HE-AAC piece and never asked for
        the next), and stereo AAC-LC plays everywhere for a fraction of a core."""
        audio = args.get("audio_index")
        if audio is None:
            return ["-an"]
        track = next((t for t in facts["audio_tracks"] if t["index"] == audio), None)
        if not track:
            raise NodeError("The chosen audio track does not exist.")
        return [
            "-map", f"0:{audio}", "-filter:a", STEREO, "-c:a", "aac", "-profile:a", "aac_low",
            "-b:a", "160k", "-ac", "2", "-ar", "48000",
        ]

    async def _start(self, key, folder, command, job):
        if not command[0]:
            raise NodeError("The packaged ffmpeg tool is unavailable.")
        log = open(folder / "conversion.log", "wb")
        process = await asyncio.create_subprocess_exec(
            *command,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE if job.get("pipe") else asyncio.subprocess.DEVNULL,
            stderr=log,
        )
        log.close()
        job.update(process=process, touched=time.monotonic(), key=key)
        self.jobs[key] = job

        async def watchdog():
            while process.returncode is None:
                await asyncio.sleep(10)
                # Stop abandoned playback and cap generated disk use.
                size = sum(p.stat().st_size for p in folder.iterdir() if p.is_file())
                if (
                    time.monotonic() - job["touched"] > 60
                    or size > 8 * 1024**3
                    or shutil.disk_usage(folder).free < 128 * 1024**2
                ):
                    process.kill()
                    await process.wait()
                    break
            # Completed/abandoned producers must not hold cache entries
            # forever. A later seek can start a fresh producer.
            if job.get("splitter"):
                await asyncio.wait([job["splitter"]])
            if self.jobs.get(key) is job:
                self.jobs.pop(key, None)

        job["watchdog"] = asyncio.create_task(watchdog())
        return job

    def _room(self, folder, converting=True):
        """Conversions are heavy (a core or more each), so two at once; copied
        streams only cut the file and make the sound, so a switch of soundtrack,
        a second viewer or a stream being replaced never runs out of room."""
        active = [j for j in self.jobs.values() if j["process"].returncode is None]
        heavy = [j for j in active if not j.get("pipe")]
        if converting and len(heavy) >= CONVERSIONS:
            raise NodeError(
                "This computer is already converting two other videos. Try again when one finishes."
            )
        if len(active) >= STREAMS:
            raise NodeError(
                "This computer is already preparing eight playback streams. Try again when one finishes."
            )
        if shutil.disk_usage(folder).free < 512 * 1024 * 1024:
            raise NodeError("This node needs at least 512 MB free to prepare playback.")

    @staticmethod
    def _finished(job):
        """Nothing more will be written: the producer (and its splitter) ended."""
        if job.get("splitter"):
            return job["splitter"].done()
        return job["process"].returncode is not None

    async def _wait(self, piece, job, folder):
        """The piece once it's written; a stream that fails says why at once."""
        log = folder / "conversion.log"
        deadline = time.monotonic() + WAIT
        while time.monotonic() < deadline:
            if piece.exists():
                return file_version(piece)
            finished = self._finished(job)
            noisy = log.exists() and log.stat().st_size > NOISY_LOG
            if finished or noisy:
                if piece.exists():
                    continue
                if noisy:
                    await self._end(job)
                    if self.jobs.get(job["key"]) is job:
                        self.jobs.pop(job["key"], None)
                errors = log.read_text(errors="replace") if log.exists() else ""
                lines = list(dict.fromkeys(l.strip() for l in errors.splitlines() if l.strip()))
                splitter = job.get("splitter")
                if splitter and splitter.done() and not splitter.cancelled() and splitter.exception():
                    lines.insert(0, str(splitter.exception()))
                raise NodeError(
                    "The playback copy could not be prepared. " + " ".join(lines[:4])[:600]
                )
            await asyncio.sleep(0.05)
        raise NodeError(
            "Preparing this playback segment took too long. Try again or choose a compatible copy."
        )

    async def _convert(self, source, session_id, index, args):
        folder = self.root / session_id
        folder.mkdir(exist_ok=True)
        os.utime(folder, None)
        self.prune(keep=session_id)
        segment = folder / f"{index:06d}.ts"
        result = {"path": f"hls/{session_id}/{index:06d}.ts"}
        if segment.exists():
            if session_id in self.jobs:
                self.jobs[session_id]["touched"] = time.monotonic()
            return {**result, "version": file_version(segment)}
        async with self.lock:
            job = self.jobs.get(session_id)
            generated = [int(p.stem) for p in folder.glob("*.ts") if p.stem.isdigit()]
            latest = max(generated, default=job["first"] - 1 if job else -1)
            restart = (
                not job
                or job["process"].returncode is not None
                or index < job["first"]
                or index > latest + 2
            )
            if restart:
                if job:
                    await self.stop(session_id)
                self._room(folder)
                facts = await probe_file(source)
                plan = convert_plan(facts["duration"], int(args.get("plan") or 1))
                if index >= len(plan):
                    raise NodeError("Playback position is beyond this media.")
                begin = plan[index]
                # A keyframe exactly where each later piece of the playlist
                # begins, counted from this start; the muxer cuts at each one.
                keys = ",".join(f"{at - begin:.3f}" for at in plan[index + 1 :]) or "0"
                command = [
                    executable("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-ss", str(begin), "-i", str(source),
                    "-map", f'0:{facts["video_index"]}',
                    *self._audio(facts, args),
                    "-sn", "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
                    # Every core: the picture should be ready before it's wanted.
                    "-threads", str(os.cpu_count() or 2),
                    "-vf",
                    "scale=w='min(1920,iw)':h='min(1080,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
                    "-pix_fmt", "yuv420p", "-r", "24",
                    "-g", "240", "-keyint_min", "48", "-sc_threshold", "0",
                    "-force_key_frames", keys,
                    "-output_ts_offset", str(begin),
                    "-f", "hls", "-hls_time", "1", "-hls_list_size", "0",
                    "-hls_playlist_type", "vod",
                    "-hls_flags", "temp_file+independent_segments",
                    "-start_number", str(index),
                    "-hls_segment_filename", str(folder / "%06d.ts"),
                    "-y", str(folder / "generated.m3u8"),
                ]
                for stale in folder.glob("*.ts"):
                    stale.unlink(missing_ok=True)
                job = await self._start(session_id, folder, command, {"first": index})
            job["touched"] = time.monotonic()
        return {**result, "version": await self._wait(segment, job, folder)}

    async def _copy(self, source, session_id, index, args):
        """A copied piece, or the stream's init segment (index -1)."""
        key = session_id + "-copy"
        folder = self.root / key
        folder.mkdir(exist_ok=True)
        os.utime(folder, None)
        self.prune(keep=session_id)
        keyframes = (await self.keyframes(source, {"version": args["version"]}))["keyframes_us"]
        starts = [keyframes[i] for i in copy_plan(keyframes, float(args.get("group") or COPY_GROUP))]
        init = index < 0
        if init:
            index = min(max(0, int(args.get("start") or 0)), len(starts) - 1)
        if index >= len(starts):
            raise NodeError("Playback position is beyond this media.")
        piece = folder / ("init.mp4" if init else f"{index:06d}.mp4")
        result = {"path": f"hls/{key}/{piece.name}"}
        job = self.jobs.get(key)
        if job:
            job["touched"] = time.monotonic()
            if not init and index >= job["first"]:
                job["asked"] = max(job["asked"], index)
        if piece.exists():
            return {**result, "version": file_version(piece)}
        async with self.lock:
            job = self.jobs.get(key)
            restart = (
                not job
                or self._finished(job)
                or (not init and not job["first"] <= index <= job["written"] + LOOKAHEAD + 2)
            )
            if restart:
                if job:
                    await self._end(job)
                    self.jobs.pop(key, None)
                self._room(folder, converting=False)
                facts = await probe_file(source)
                if facts["video_codec"] not in COPY_CODECS:
                    raise NodeError("This video has to be converted for the browser.")
                begin = starts[index]
                # Land on the keyframe itself: ffmpeg seeks a little before the
                # time it's given when the video has B-frames.
                after = next((t for t in keyframes if t > begin), begin + 1_000_000)
                seek = begin + min(200_000, max(1, (after - begin) // 2))
                command = [
                    executable("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
                    "-copyts", "-ss", seconds(seek), "-i", str(source),
                    "-map", f'0:{facts["video_index"]}', "-c:v", "copy",
                    *(["-tag:v", "hvc1"] if facts["video_codec"] == "hevc" else []),
                    *self._audio(facts, args),
                    "-sn", "-dn", "-map_metadata", "-1", "-map_chapters", "-1",
                    "-fflags", "+bitexact",
                    # The source's clock, shifted, with no edit list: every
                    # piece keeps its own time whichever producer made it.
                    "-output_ts_offset", seconds(CLOCK_US),
                    "-avoid_negative_ts", "disabled", "-use_editlist", "0",
                    "-f", "mp4",
                    "-movflags", "+frag_keyframe+empty_moov+default_base_moof+frag_discont",
                    "pipe:1",
                ]
                for stale in folder.glob("*.part"):
                    stale.unlink(missing_ok=True)
                job = {"first": index, "asked": index, "written": index - 1, "pipe": True}
                await self._start(key, folder, command, job)
                job["splitter"] = asyncio.create_task(self._split(job, folder, starts))
            job["touched"] = time.monotonic()
        return {**result, "version": await self._wait(piece, job, folder)}

    async def _split(self, job, folder, starts):
        """Cut the producer's fragmented MP4 into the playlist's pieces: each
        fragment (one per keyframe) joins the piece its time falls in."""
        reader = job["process"].stdout
        head, track, out, piece, keep = b"", None, None, None, False

        async def box():
            top = await reader.readexactly(8)
            size, kind = struct.unpack(">I4s", top)
            if size == 1:
                extra = await reader.readexactly(8)
                size, top = struct.unpack(">Q", extra)[0], top + extra
            if size < len(top):
                raise NodeError("The playback copy was malformed.")
            return kind, top + await reader.readexactly(size - len(top))

        def finish():
            out.close()
            os.replace(folder / f"{piece:06d}.mp4.part", folder / f"{piece:06d}.mp4")
            job["written"] = max(job["written"], piece)

        try:
            while True:
                try:
                    kind, data = await box()
                except asyncio.IncompleteReadError:
                    break
                if track is None:
                    if kind != b"moof":
                        head += data
                        continue
                    moov = child(head, b"moov")
                    track = video_track(head[moov[0] - 8 : moov[1]]) if moov else None
                    if not track:
                        raise NodeError("The playback copy has no video track.")
                    init = folder / "init.mp4"
                    if not init.exists():
                        (folder / "init.mp4.part").write_bytes(head)
                        os.replace(folder / "init.mp4.part", init)
                if kind == b"moof":
                    at = fragment_time(data, track[0])
                    if at is not None:
                        us = at * 1_000_000 // track[1] - CLOCK_US
                        number = None
                        for i in range(job["first"], len(starts)):
                            if starts[i] - GRACE_US > us:
                                break
                            number = i
                        if number is None:
                            keep = False  # Before the first piece: the seek landed early.
                        elif number != piece:
                            if out is not None:
                                finish()
                                out = None
                            piece = number
                            # Hold back while far enough ahead of what's asked.
                            while piece > job["asked"] + LOOKAHEAD and job["process"].returncode is None:
                                await asyncio.sleep(0.2)
                            keep = not (folder / f"{piece:06d}.mp4").exists()
                            if keep:
                                out = open(folder / f"{piece:06d}.mp4.part", "wb")
                if keep:
                    out.write(data)
            if await job["process"].wait() == 0 and out is not None:
                finish()
                out = None
        finally:
            if out is not None:
                out.close()

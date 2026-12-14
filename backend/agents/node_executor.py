"""Portable, bounded media operations and a local receipt ledger.

No server-provided shell commands are accepted. Windows paths are interpreted
only on Windows; the coordinator uses root IDs and relative POSIX references.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
from pathlib import Path, PurePosixPath, PureWindowsPath
from contextlib import contextmanager
from weakref import WeakValueDictionary

from .durations import frame_rate
from .media_state import file_version

PROTOCOL = 1
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".m4v", ".mov", ".avi", ".webm", ".ts", ".wmv"}
SUBTITLE_EXTENSIONS = {".srt", ".vtt", ".ass", ".ssa", ".sub"}
READ_CHUNK = 1024 * 1024
# Operations whose results are read once: delivered results are cleared and
# their records pruned, so reads, polls and rendered pictures do not pile up.
TRANSIENT_KINDS = (
    "read", "stat", "hls_segment", "hls_keyframes", "subtitle_extract", "subtitle_pictures",
    "download_select", "download_status", "browse",
)
_TRANSIENT_SQL = ",".join(f"'{kind}'" for kind in TRANSIENT_KINDS)
RESERVED = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)


class NodeError(ValueError):
    pass


def is_library(root_id):
    """A computer's library folders: library, library-2, library-3 ..."""
    return bool(re.fullmatch(r"library(-\d{1,2})?", str(root_id or "")))


def library_roots(paths):
    """Root ids for a computer's library folders, main one first."""
    return {
        ("library" if number == 1 else f"library-{number}"): path
        for number, path in enumerate([p for p in paths if p], 1)
    }


def root_marker(path):
    """Make a chosen folder and mark it, so a swapped disk is noticed."""
    import secrets

    path = Path(path).expanduser().resolve()
    path.mkdir(parents=True, exist_ok=True)
    marker = path / ".sparrow-root-id"
    if not marker.exists():
        marker.write_text(secrets.token_hex(16))
    return str(path), marker.read_text().strip()


def tools_dir():
    """The media tools and download app installed with this Sparrow Node, if any."""
    folder = os.getenv("SPARROW_TOOLS_DIR")
    return Path(folder) if folder and Path(folder, "bin").is_dir() else None


def tools_manifest():
    folder = tools_dir()
    try:
        return json.loads((folder / "manifest.json").read_text()) if folder else None
    except (OSError, ValueError):
        return None


def executable(name):
    """A media tool: configured, packaged with the installer, the node's own, else PATH."""
    import sys

    suffix = ".exe" if os.name == "nt" else ""
    bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "bin" / (name + suffix)
    configured = os.getenv("SPARROW_" + name.upper())
    if configured:
        return configured
    if bundled.is_file():
        return str(bundled)
    own = tools_dir()
    if own and os.access(own / "bin" / (name + suffix), os.X_OK):
        return str(own / "bin" / (name + suffix))
    return shutil.which(name)


def node_version():
    """The Sparrow Node version this runs: stamped in a node's package, else this server's."""
    stamped = os.getenv("SPARROW_NODE_VERSION")
    if stamped:
        return stamped
    try:
        from .node_package import version

        return version()
    except Exception:  # A frozen Windows node has no package of its own to read.
        return None


def node_release():
    """The commit and date of the Sparrow Node this runs, as people recognise it."""
    stamped = os.getenv("SPARROW_NODE_RELEASE")
    if stamped:
        try:
            label = json.loads(stamped)
            return {"commit": str(label.get("commit") or ""), "date": str(label.get("date") or "")}
        except (ValueError, AttributeError):
            pass
    try:
        from .release import current

        label = current()
        return {"commit": label["commit"], "date": label["date"]}
    except Exception:  # A frozen Windows node carries no release label.
        return {"commit": "", "date": ""}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_file(path):
    result = hashlib.sha256()
    with open(path, "rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            result.update(block)
    return result.hexdigest()


# Counts changes to the sound Sparrow makes (hls_cache.STEREO): copies made
# with an older count have their sound made again.
LOUDNESS = 1
# Background encodes running now, stopped when Sparrow Node restarts (an
# update) rather than left running on their own.
BACKGROUND = set()
# Reading text subtitles out of a file reads all of it (minutes for a large
# film on a slow disk, longer at the lowest priority while a stream plays).
SUBTITLE_TIMEOUT = 1200
TEXT_SUBTITLE_CODECS = ("subrip", "ass", "ssa", "webvtt", "mov_text", "text")


def background_command(tool):
    """The command that runs ``tool`` at the lowest priority. On Linux that
    includes the idle disk class (``ionice -c3``): the disk serves it only
    when nothing else is waiting, so a stream being watched from the same
    disk keeps its reads (the kernel's schedulers still give idle work a turn
    after a short wait, so it finishes). CPU priority is set as it starts."""
    ionice = shutil.which("ionice") if sys.platform.startswith("linux") else None
    return [ionice, "-c3", tool] if ionice else [tool]


async def run_media(binary, *arguments, timeout=60, background=False):
    """Run a packaged media tool. ``background`` runs it at the lowest priority
    (processor and, on Linux, disk), so long work (a stored copy's encode, a
    whole-file read) never slows a stream being watched."""
    tool = executable(binary)
    if not tool:
        raise NodeError(
            f"{binary} is missing. Repair the Sparrow media-tools installation."
        )
    priority = {}
    command = [tool]
    if background:
        if os.name == "nt":
            priority["creationflags"] = 0x00000040  # IDLE_PRIORITY_CLASS
        else:
            priority["preexec_fn"] = lambda: os.nice(19)
            command = background_command(tool)
    process = await asyncio.create_subprocess_exec(
        *command,
        "-nostdin" if binary == "ffmpeg" else "-v",
        *(["error"] if binary == "ffprobe" else []),
        *map(str, arguments),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **priority,
    )
    if background:
        BACKGROUND.add(process)
    try:
        output, errors = await asyncio.wait_for(process.communicate(), timeout)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if process.returncode is None:
            process.kill()
        await process.communicate()
        raise
    finally:
        BACKGROUND.discard(process)
    if process.returncode:
        raise NodeError(
            f'{binary} could not process this file: {errors.decode(errors="replace")[-1200:]}'
        )
    return output


async def probe_file(path):
    before = file_version(path)
    output = await run_media(
        "ffprobe", "-show_format", "-show_streams", "-of", "json", path, timeout=45
    )
    payload = json.loads(output)
    video = next(
        (
            s
            for s in payload.get("streams", [])
            if s["codec_type"] == "video"
            and not s.get("disposition", {}).get("attached_pic")
        ),
        None,
    )
    duration = float(payload.get("format", {}).get("duration") or 0)
    if not video or duration <= 0:
        raise NodeError(
            "This file does not contain playable video with a known duration."
        )
    if before != file_version(path):
        raise NodeError(
            "The file changed while it was being inspected. Try again once it finishes writing."
        )

    def track(s):
        return {
            "index": s["index"],
            "codec": s.get("codec_name", ""),
            "language": s.get("tags", {}).get("language", "und"),
            "title": s.get("tags", {}).get("title", ""),
            "default": bool(s.get("disposition", {}).get("default")),
            "forced": bool(s.get("disposition", {}).get("forced")),
            "hearing_impaired": bool(s.get("disposition", {}).get("hearing_impaired")),
        }

    short_side = min(video.get("height", 0), video.get("width", 0))
    quality = (
        "2160p"
        if short_side >= 1600
        else "1080p" if short_side >= 800 else "720p" if short_side >= 570 else "480p"
    )
    audio = [track(s) for s in payload["streams"] if s["codec_type"] == "audio"]
    return {
        "version": before,
        "size_bytes": before["size_bytes"],
        "duration": duration,
        "width": video.get("width", 0),
        "height": video.get("height", 0),
        "video_codec": video.get("codec_name", ""),
        "fps": frame_rate(video),
        "video_index": video["index"],
        "format": payload.get("format", {}).get("format_name", ""),
        "quality": quality,
        "audio_tracks": audio,
        "audio_languages": [t["language"] for t in audio],
        "subtitle_tracks": [
            track(s) for s in payload["streams"] if s["codec_type"] == "subtitle"
        ],
    }


class Executor:
    def __init__(
        self, data_dir, roots, markers=None, downloader=None, fetcher=None,
        *, places=None, exclude=(), on_folders=None,
    ):
        # fetcher(source, offset) yields the bytes of a copy arriving from elsewhere.
        self.fetcher = fetcher
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "node.db"
        self.cache_root = self.data_dir / "cache"
        self.cache_root.mkdir(exist_ok=True)
        self._set_roots(roots)
        # Where folders may be browsed and chosen; on_folders saves a new choice.
        self.places, self.exclude = places, [self.data_dir, *exclude]
        self.on_folders = on_folders
        self._hls_cache = None
        self.markers = markers or {}
        self.downloader = downloader
        # How this computer's download app is doing, when something supervises
        # it: running, starting, missing, failed or off. None means unknown.
        self.downloader_state = None
        # The jobs the household wants this computer to do (see computers.py).
        self.jobs = {}
        # More for capabilities(), from whoever runs this computer (updates).
        self.extra = None
        self._mutation_lock = asyncio.Lock()
        self._operation_locks = WeakValueDictionary()
        self._last_prune = 0
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY, payload TEXT NOT NULL,
                    result TEXT, state TEXT NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS job_revisions(id TEXT PRIMARY KEY, revision INTEGER NOT NULL);
            """)

    def _set_roots(self, roots):
        self.roots = {
            key: Path(path).expanduser().resolve()
            for key, path in roots.items()
            if path
        }
        self.roots["cache"] = self.cache_root.resolve()

    def starting_points(self):
        from .folders import starting_points

        return starting_points(self.places, self.exclude)

    async def _set_folders(self, args):
        """Use newly chosen folders, made and marked inside this computer's places."""
        from .folders import FolderError, labelled, overlap, within

        if not self.on_folders:
            raise NodeError("Change this server's folders in its settings.")
        libraries = [str(p) for p in (args.get("libraries") or []) if p][:8]
        staging = str(args.get("staging") or "")
        if args.get("keep_extra", True):
            # Other disks keep their order, so their titles stay where they are.
            extra = sorted(
                (k for k in self.roots if is_library(k) and k != "library"),
                key=lambda k: int(k.split("-")[1]),
            )
            libraries = libraries[:1] + [str(self.roots[k]) for k in extra]
        if (not staging or staging == "auto") and "staging" in self.roots:
            staging = str(self.roots["staging"])  # Unchanged when only the library moves.
        if not libraries:
            raise NodeError("Choose a library folder.")
        points = self.starting_points()
        own = ""
        if staging == "auto":
            staging = own = self._auto_staging(libraries[0], points)
        try:
            chosen = [
                p if p == own else str(within(p, points))
                for p in [*libraries, *([staging] if staging else [])]
            ]
        except FolderError as exc:
            raise NodeError(str(exc)) from None
        # A computer that only keeps titles needs no incoming folder.
        problem = overlap(labelled(chosen[: len(libraries)], staging and chosen[-1]))
        if problem:
            raise NodeError(problem)
        marked = [root_marker(p) for p in chosen]
        roots = library_roots([p for p, _ in marked[: len(libraries)]])
        if staging:
            roots["staging"] = marked[-1][0]
        markers = dict(zip(roots, [m for _, m in marked]))
        saved = self.on_folders(roots, markers)
        if asyncio.iscoroutine(saved):
            await saved
        self._set_roots(roots)
        self.markers = markers
        return self.capabilities()

    def _auto_staging(self, library, points):
        """An incoming folder nobody has to choose: beside the library, on its disk,
        else in Sparrow Node's own folder."""
        from .folders import FolderError, within

        library = Path(library).expanduser().resolve(strict=False)
        parent = library.parent
        name = "Incoming" if parent.name.lower() == "sparrow" else "Sparrow Incoming"
        beside = parent / name
        # The library may not exist yet either: what matters is where it would be made.
        anchor = parent
        while not anchor.exists() and anchor != anchor.parent:
            anchor = anchor.parent
        try:
            within(str(beside), points)
            usable = (
                beside.is_dir() and os.access(beside, os.W_OK)
            ) or (not beside.exists() and anchor.is_dir() and os.access(anchor, os.W_OK))
        except (FolderError, OSError):
            usable = False
        if usable and beside != library and library not in beside.parents:
            return str(beside)
        return str((self.data_dir / "Incoming").resolve())

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.db_path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def path(self, root_id, relative="", *, write=False):
        root = self.roots.get(root_id)
        if not root or not root.is_dir():
            raise NodeError("The selected storage folder is unavailable.")
        marker = self.markers.get(root_id)
        if marker:
            marker_path = root / ".sparrow-root-id"
            if not marker_path.is_file() or marker_path.read_text().strip() != marker:
                raise NodeError(
                    "The storage volume changed or is disconnected. Reconnect the original volume."
                )
        if not isinstance(relative, str) or "\\" in relative or "\x00" in relative:
            raise NodeError("Invalid relative media path.")
        posix, windows = PurePosixPath(relative), PureWindowsPath(relative)
        if (
            posix.is_absolute()
            or windows.drive
            or any(p in (".", "..") for p in posix.parts)
        ):
            raise NodeError("The path must stay inside its approved folder.")
        if any(
            ":" in p
            or p.endswith((" ", "."))
            or RESERVED.match(p)
            or p.startswith(".sparrow")
            for p in posix.parts
        ):
            raise NodeError("This filename is reserved or unsupported on Windows.")
        target = root.joinpath(*posix.parts)
        current = root
        for part in posix.parts:
            current = current / part
            try:
                info = current.lstat()
                if (
                    stat.S_ISLNK(info.st_mode)
                    or getattr(info, "st_file_attributes", 0) & 0x400
                ):
                    raise NodeError(
                        "Links and junctions cannot cross a storage boundary."
                    )
            except FileNotFoundError:
                if not write:
                    raise NodeError("This file or folder is unavailable.")
        resolved = target.resolve(strict=False)
        if resolved != root and root not in resolved.parents:
            raise NodeError("The path escapes the storage folder.")
        return resolved

    def capabilities(self):
        result = []
        for root_id in self.roots:
            if root_id == "cache":
                continue
            try:
                root = self.path(root_id)
                usage = shutil.disk_usage(root)
                result.append(
                    {
                        "id": root_id,
                        "available": True,
                        "free_bytes": usage.free,
                        "total_bytes": usage.total,
                        # Folders on one disk share it; the meter counts it once.
                        "disk": str(os.stat(root).st_dev),
                        "writable": os.access(root, os.W_OK),
                        # Shown to people choosing folders; never interpreted by the server.
                        **({"label": str(root)} if root_id != "cache" else {}),
                    }
                )
            except (NodeError, OSError) as exc:
                result.append({"id": root_id, "available": False, "error": str(exc)})
        return {
            "protocol": PROTOCOL,
            "platform": __import__("platform").system(),
            "hostname": __import__("platform").node()[:100],
            # Folders can be browsed and chosen from Sparrow.
            "folders": bool(self.on_folders),
            "roots": result,
            "probe": bool(executable("ffprobe")),
            "transcode": bool(executable("ffmpeg")),
            # Streams this node prepares: 2 = copied video and a short opening
            # (hls_cache), and browser-ready copies made beside the library.
            "hls": 2,
            "playable": bool(executable("ffmpeg")),
            # A stored H.264 copy for video some browsers can't decode.
            "universal": bool(executable("ffmpeg")),
            # Removes a title's files on request, and stored copies (remove_media,
            # playable_remove).
            "media_remove": True,
            # subtitle_extract reads several tracks in one pass ("indexes").
            "subtitle_batch": 1,
            # The sound copies and streams are made with (see LOUDNESS).
            "loudness": LOUDNESS,
            "subtitle_model": (
                __import__(
                    "backend.agents.subtitle_node", fromlist=["model_path"]
                ).model_path(self.data_dir)
                / "model.bin"
            ).is_file(),
            # Which Sparrow Node this is, and which media tools it carries.
            "version": node_version(),
            "release": node_release(),
            "tools": tools_manifest(),
            "download": bool(self.downloader and self.downloader.get("type") != "none"),
            "downloader_state": self.downloader_state
            or ("running" if self.downloader and self.downloader.get("type") != "none" else "none"),
            "speech": self.speech_status(),
            **(self.extra() if self.extra else {}),
        }

    def speech_status(self):
        """Whether this computer can listen to soundtracks, and on what (see speech_setup)."""
        try:
            from .speech_setup import status

            return status(self.data_dir)
        except Exception as exc:  # Never let a speech check stop a heartbeat.
            return {"ready": False, "device": "cpu", "gpu": None, "error": f"Subtitle check failed: {type(exc).__name__}"}

    def pending_results(self):
        with self.db() as db:
            if time.time() - self._last_prune > 300:
                db.execute(
                    f"DELETE FROM operations WHERE delivered=1 AND created<? AND json_extract(payload,'$.kind') IN ({_TRANSIENT_SQL})",
                    (time.time() - 86400,),
                )
                self._last_prune = time.time()
            return [
                {"id": r["id"], "result": json.loads(r["result"])}
                for r in db.execute(
                    "SELECT id,result FROM operations WHERE state='done' AND delivered=0 LIMIT 8"
                )
            ]

    async def shutdown(self):
        for process in list(BACKGROUND):
            if process.returncode is None:
                process.kill()
        if self._hls_cache:
            for identity in list(self._hls_cache.jobs):
                await self._hls_cache.stop(identity)

    async def stop_owned_downloads(self):
        if not self.downloader or self.downloader.get("type") == "none":
            return
        with self.db() as db:
            rows = db.execute(
                "SELECT payload FROM operations WHERE json_extract(payload,'$.kind')='download_add'"
            ).fetchall()
        for row in rows:
            args = json.loads(row["payload"]).get("args", {})
            try:
                await self._download("download_stop", {"hash": args["info_hash"]})
            except (NodeError, OSError):
                pass

    def delivered(self, operation_id):
        with self.db() as db:
            db.execute("UPDATE operations SET delivered=1 WHERE id=?", (operation_id,))
            # The coordinator acknowledged receipt. Preserve the operation identity,
            # but do not retain entire streamed movies in the node database.
            db.execute(
                f"UPDATE operations SET result=? WHERE id=? AND json_extract(payload,'$.kind') IN ({_TRANSIENT_SQL})",
                (
                    canonical(
                        {
                            "ok": False,
                            "error": "This transient result was delivered. Issue a fresh read.",
                        }
                    ),
                    operation_id,
                ),
            )

    async def execute(self, command):
        operation_id = command["id"]
        if not re.fullmatch("[a-zA-Z0-9_-]{1,100}", operation_id):
            raise NodeError("Invalid operation ID.")
        payload = canonical(
            {k: command.get(k) for k in ("kind", "args", "job_id", "revision")}
        )
        lock = self._operation_locks.setdefault(operation_id, asyncio.Lock())
        async with lock:
            with self.db() as db:
                row = db.execute(
                    "SELECT * FROM operations WHERE id=?", (operation_id,)
                ).fetchone()
                if row:
                    if row["payload"] != payload:
                        raise NodeError(
                            "An operation ID cannot be reused with different arguments."
                        )
                    if row["state"] == "done":
                        return json.loads(row["result"])
                else:
                    db.execute(
                        "INSERT INTO operations VALUES (?, ?, NULL, 'running', 0, ?)",
                        (operation_id, payload, time.time()),
                    )
            try:
                if command.get("expires", 0) < time.time():
                    raise NodeError("Operation authority has expired.")
                job_id, revision = command.get("job_id"), int(
                    command.get("revision") or 0
                )
                if job_id:
                    with self.db() as db:
                        old = db.execute(
                            "SELECT revision FROM job_revisions WHERE id=?", (job_id,)
                        ).fetchone()
                        if old and revision < old["revision"]:
                            raise NodeError(
                                "This request revision is no longer authorised."
                            )
                        db.execute(
                            "INSERT INTO job_revisions VALUES (?, ?) ON CONFLICT(id) DO UPDATE SET revision=MAX(revision,excluded.revision)",
                            (job_id, revision),
                        )
                kind, args = command["kind"], command.get("args") or {}
                if kind in (
                    "publish",
                    "delete_staging",
                    "download_add",
                    "download_remove",
                    "download_stop",
                    "download_start",
                    "download_select",
                    "discard_staging",
                    "withdraw",
                    "set_folders",
                ):
                    async with self._mutation_lock:
                        if command.get("expires", 0) < time.time():
                            raise NodeError("Operation authority has expired.")
                        if job_id:
                            with self.db() as db:
                                latest = db.execute(
                                    "SELECT revision FROM job_revisions WHERE id=?",
                                    (job_id,),
                                ).fetchone()
                            if latest and revision < latest["revision"]:
                                raise NodeError(
                                    "This request revision was superseded while waiting."
                                )
                        value = await self._dispatch(kind, args, operation_id)
                else:
                    value = await self._dispatch(kind, args, operation_id)
                result = {"ok": True, "value": value}
            except (NodeError, OSError, ValueError, asyncio.TimeoutError) as exc:
                result = {
                    "ok": False,
                    "error": str(exc) or "Media operation timed out.",
                }
            with self.db() as db:
                db.execute(
                    "UPDATE operations SET state='done', result=? WHERE id=?",
                    (canonical(result), operation_id),
                )
            return result

    async def _dispatch(self, kind, args, operation_id):
        if kind == "capabilities":
            return self.capabilities()
        if kind == "hls_stop":
            return (
                await self._hls_cache.stop(args["session_id"])
                if self._hls_cache
                else {"stopped": True}
            )
        if kind.startswith("download_"):
            return await self._download(kind, args)
        if kind in ("browse", "make_folder"):
            from .folders import FolderError, browse, make_folder

            points = self.starting_points()
            try:
                if kind == "browse":
                    return await asyncio.to_thread(browse, str(args.get("path") or ""), points)
                path = await asyncio.to_thread(
                    make_folder, str(args.get("path") or ""), str(args.get("name") or ""), points
                )
                return {"path": path}
            except FolderError as exc:
                raise NodeError(str(exc)) from None
        if kind == "set_folders":
            return await self._set_folders(args)
        root_id = args.get("root_id", "library")
        if kind == "list":
            root = self.path(root_id, args.get("path", ""))
            if root.is_file():
                files = [root]
            else:
                # Never follow symlink/reparse directories, including outside the root.
                files = []
                for directory, dirs, names in os.walk(root, followlinks=False):
                    dirs[:] = [
                        d
                        for d in dirs
                        if not d.startswith(".")
                        and not (Path(directory) / d).is_symlink()
                        and not getattr(
                            (Path(directory) / d).lstat(), "st_file_attributes", 0
                        )
                        & 0x400
                    ]
                    for name in names:
                        candidate = Path(directory) / name
                        if (
                            candidate.suffix.lower() in VIDEO_EXTENSIONS
                            and not candidate.is_symlink()
                        ):
                            files.append(candidate)
                        if len(files) > 10000:
                            raise NodeError(
                                "This scan exceeds 10,000 files. Choose a smaller subfolder."
                            )
            out = []
            for path in sorted(files):
                relative = path.relative_to(self.roots[root_id]).as_posix()
                self.path(root_id, relative)
                out.append(
                    {
                        "path": relative,
                        "root_id": root_id,
                        "name": path.name,
                        "version": file_version(path),
                        "size_bytes": path.stat().st_size,
                    }
                )
            return out
        if kind == "receive":
            return await self._receive(root_id, args, operation_id)
        if kind == "link":
            return await self._link(root_id, args)
        if kind == "remove_media":
            # A file already gone (removed by hand) counts as removed, as long
            # as its storage is connected (path() checks the volume).
            return await self._remove_media(
                root_id, self.path(root_id, args.get("path", ""), write=True), args
            )
        path = self.path(root_id, args.get("path", ""))
        if kind in ("checksum", "companions", "release"):
            return await self._library_file(kind, root_id, path, args)
        if kind == "subtitle_candidates":
            from .subtitle_node import candidates

            return await candidates(self, path, args)
        if kind == "subtitle_pictures":
            from .subtitle_node import picture_sheets

            if args.get("version") != file_version(path):
                raise NodeError("The file changed since track selection.")
            return await picture_sheets(path, int(args["index"]))
        if kind == "subtitle_prepare":
            from .subtitle_node import prepare

            return await prepare(self, path, args)
        if kind == "subtitle_evidence":
            from .subtitle_node import evidence

            return await evidence(self, path, args)
        if kind == "subtitle_listen":
            from .subtitle_node import listen

            return await listen(self, path, args)
        if kind == "subtitle_audio":
            from .subtitle_node import audio_copy

            return await audio_copy(self, path, args)
        if kind in ("hls_segment", "hls_keyframes"):
            if self._hls_cache is None:
                from .hls_cache import HLSCache

                self._hls_cache = HLSCache(self.cache_root)
            if kind == "hls_keyframes":
                if path.suffix.lower() not in VIDEO_EXTENSIONS:
                    raise NodeError("Choose a supported video file.")
                return await self._hls_cache.keyframes(path, args)
            return await self._hls_cache.segment(path, args)
        if kind == "playable_copy":
            from .playable import make_copy

            if path.suffix.lower() not in VIDEO_EXTENSIONS or root_id == "cache":
                raise NodeError("Choose a supported video file.")
            return await make_copy(self, root_id, args["path"], path, args)
        if kind == "playable_remove":
            # A stored copy and its note; nothing outside the copies folder.
            if root_id != "cache" or not re.fullmatch(
                r"playable/[0-9a-f]{32}\.mp4", str(args.get("path", ""))
            ):
                raise NodeError("Choose a stored playback copy.")
            path.unlink(missing_ok=True)
            path.with_suffix(".json").unlink(missing_ok=True)
            for subtitle in path.parent.glob(path.stem + ".s*"):
                subtitle.unlink(missing_ok=True)  # Read out with the copy.
            return {"removed": True}
        if kind == "playable_universal":
            from .playable import make_universal

            if path.suffix.lower() not in VIDEO_EXTENSIONS or root_id == "cache":
                raise NodeError("Choose a supported video file.")
            return await make_universal(self, root_id, args["path"], path, args)
        if kind == "subtitle_extract":
            if args.get("version") != file_version(path):
                raise NodeError("The file changed since track selection.")
            facts = await probe_file(path)
            # "indexes": several tracks in one read of the file
            # (capabilities: subtitle_batch); "index": one, as before.
            batch = "indexes" in args
            indexes = list(dict.fromkeys(int(i) for i in (args["indexes"] if batch else [args["index"]])))
            if not indexes or len(indexes) > 16:
                raise NodeError("Choose between one and 16 subtitle tracks.")
            tracks = {t["index"]: t for t in facts["subtitle_tracks"]}
            for index in indexes:
                if index not in tracks or tracks[index]["codec"] not in TEXT_SUBTITLE_CODECS:
                    raise NodeError(
                        "This track needs image-subtitle support or a text alternative."
                    )
            # Styled tracks stay ASS so drawings and effect layers can be told
            # from dialogue; WebVTT conversion turns shapes into text.
            styled = {i: tracks[i]["codec"] in ("ass", "ssa") for i in indexes}
            with tempfile.TemporaryDirectory(prefix="sparrow-subtitles-") as folder:
                outputs = {i: Path(folder) / f"{i}.{'ass' if styled[i] else 'vtt'}" for i in indexes}
                # It reads the whole file: at the lowest priority, so a stream
                # being watched from the same disk keeps its reads.
                await run_media(
                    "ffmpeg", "-v", "error", "-i", path,
                    *[part for i in indexes for part in
                      ("-map", f"0:{i}", "-f", "ass" if styled[i] else "webvtt", outputs[i])],
                    timeout=SUBTITLE_TIMEOUT, background=True,
                )
                results, total = {}, 0
                for index in indexes:
                    output = outputs[index].read_bytes() if outputs[index].exists() else b""
                    total += len(output)
                    if len(output) > 16 * 1024 * 1024 or total > 15 * 1024 * 1024:
                        raise NodeError("This subtitle track exceeds the supported size.")
                    text = output.decode("utf-8", errors="replace")
                    results[index] = {"text": text, "format": "ass"} if styled[index] else {"vtt": text}
            return {"tracks": {str(i): r for i, r in results.items()}} if batch else results[indexes[0]]
        if kind == "probe":
            if path.suffix.lower() not in VIDEO_EXTENSIONS:
                raise NodeError("Choose a supported video file.")
            return await probe_file(path)
        if kind in ("stat", "read"):
            # Saved dialogue evidence is the one non-media document readable,
            # and only at its exact cache location.
            # So is a soundtrack decoded for another computer to listen to.
            evidence = root_id == "cache" and re.fullmatch(
                r"subtitle-evidence/[a-f0-9]{32}/evidence\.json|subtitle-audio/[a-f0-9]{32}/audio\.wav",
                str(args.get("path", "")),
            )
            if not path.is_file() or (
                path.suffix.lower() not in VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS
                and not evidence
            ):
                raise NodeError("This is not a supported media file.")
            version = file_version(path)
            if args.get("version") and args["version"] != version:
                raise NodeError(
                    "This media copy has changed. Refresh it before continuing."
                )
            if kind == "stat":
                return {"version": version, "size_bytes": version["size_bytes"]}
            offset, length = int(args.get("offset", 0)), int(
                args.get("length", READ_CHUNK)
            )
            if offset < 0 or not 1 <= length <= READ_CHUNK:
                raise NodeError("Invalid media byte range.")
            with path.open("rb") as source:
                source.seek(offset)
                data = source.read(length)
            if version != file_version(path):
                raise NodeError("The media changed while reading.")
            return {
                "bytes": base64.b64encode(data).decode(),
                "offset": offset,
                "version": version,
            }
        if kind == "publish":
            if root_id != "staging":
                raise NodeError(
                    "Publication sources must be in staging; existing media is preserved."
                )
            expected = args.get("version")
            if expected != file_version(path):
                raise NodeError("The source changed after verification.")
            if not is_library(args.get("destination_root", "library")):
                raise NodeError("Publish into a library folder.")
            target = self.path(
                args.get("destination_root", "library"), args["destination"], write=True
            )
            if target.suffix.lower() not in VIDEO_EXTENSIONS:
                raise NodeError("Choose a video destination.")
            target.parent.mkdir(parents=True, exist_ok=True)
            incoming = target.parent / ".sparrow-incoming"
            incoming.mkdir(exist_ok=True)
            if incoming.is_symlink():
                raise NodeError("Unsafe incoming folder.")
            temp = incoming / operation_id
            for stale in incoming.iterdir():
                # Copies interrupted a day ago and never resumed are abandoned.
                if stale != temp and stale.is_file() and not stale.is_symlink() and time.time() - stale.stat().st_mtime > 86400:
                    stale.unlink(missing_ok=True)
            needed = max(
                0,
                expected["size_bytes"] - (temp.stat().st_size if temp.exists() else 0),
            )
            if shutil.disk_usage(target.parent).free < needed + 64 * 1024 * 1024:
                raise NodeError(
                    "There is not enough free space to safely publish this file."
                )

            # Resumable copy with end-to-end identity verification; source retained for seeding.
            def copy():
                offset = temp.stat().st_size if temp.exists() else 0
                if offset > expected["size_bytes"]:
                    raise NodeError("The incoming copy is inconsistent.")
                with path.open("rb") as source, temp.open("ab") as output:
                    source.seek(offset)
                    shutil.copyfileobj(source, output, 1024 * 1024)
                    output.flush()
                    os.fsync(output.fileno())
                checksum = sha256_file(path)
                if checksum != sha256_file(temp) or expected != file_version(path):
                    temp.unlink(missing_ok=True)
                    raise NodeError(
                        "The copied bytes did not match the verified source; the original is safe."
                    )
                placed = not target.exists()
                if not placed:
                    if sha256_file(target) != checksum:
                        raise NodeError(
                            "A different file already exists at the destination."
                        )
                else:
                    # Atomic no-clobber publication on NTFS and normal local Linux filesystems.
                    os.link(temp, target)
                temp.unlink(missing_ok=True)
                return checksum, placed

            checksum, placed = await asyncio.to_thread(copy)
            facts = await probe_file(target)
            return {
                "path": args["destination"],
                "root_id": args.get("destination_root", "library"),
                "sha256": checksum,
                "facts": facts,
                # Whether this publication created the file (an identical
                # file already there belongs to whoever put it there).
                "placed": placed,
            }
        if kind == "discard_staging":
            # A whole abandoned transfer folder, partial files included; the
            # coordinator checks nothing was published from it.
            parts = PurePosixPath(args.get("path", "")).parts
            if root_id != "staging" or len(parts) != 1 or not parts[0].startswith("dl-"):
                raise NodeError("Only an isolated transfer folder in staging may be discarded.")
            if path.is_symlink() or not path.is_dir():
                return {"removed": False}
            shutil.rmtree(path)
            return {"removed": True}
        if kind == "withdraw":
            # Only a file this node's own successful publication created, still
            # holding the bytes it published: never other media.
            with self.db() as db:
                rows = db.execute(
                    "SELECT result FROM operations WHERE json_extract(payload,'$.kind')='publish' "
                    "AND json_extract(payload,'$.args.destination')=? "
                    "AND COALESCE(json_extract(payload,'$.args.destination_root'),'library')=? "
                    "AND state='done' AND json_extract(result,'$.ok')=1 "
                    "AND json_extract(result,'$.value.placed')=1",
                    (args.get("path", ""), root_id),
                ).fetchall()
            published = {json.loads(row["result"])["value"]["sha256"] for row in rows}
            if not is_library(root_id) or not published or not path.is_file() or path.is_symlink():
                raise NodeError("Only a copy Sparrow published here can be withdrawn.")
            if await asyncio.to_thread(sha256_file, path) not in published:
                raise NodeError("This file changed after Sparrow published it, so it was kept.")
            path.unlink()
            return {"removed": True}
        if kind == "delete_staging":
            if (
                root_id != "staging"
                or not args.get("path")
                or len(PurePosixPath(args["path"]).parts) < 2
            ):
                raise NodeError(
                    "Only a file inside an isolated staging folder may be removed."
                )
            if path.is_dir():
                raise NodeError("Delete individual staging files, not folders.")
            path.unlink()
            return {"removed": True}
        raise NodeError("Unknown node operation.")

    async def _library_file(self, kind, root_id, path, args):
        """Facts about, and removal of, a library copy that has moved elsewhere."""
        if not is_library(root_id) or not path.is_file() or path.is_symlink():
            if kind == "release" and is_library(root_id) and not path.exists():
                return {"removed": False, "absent": True}
            raise NodeError("Choose a file in a library folder.")
        if kind == "companions":
            # Subtitle files named after the video travel with it.
            out = []
            for sidecar in sorted(path.parent.iterdir()):
                if (
                    sidecar.name.startswith(path.stem + ".")
                    and sidecar.suffix.lower() in SUBTITLE_EXTENSIONS
                    and sidecar.is_file()
                    and not sidecar.is_symlink()
                ):
                    out.append(
                        {
                            "path": sidecar.relative_to(self.roots[root_id]).as_posix(),
                            "size_bytes": sidecar.stat().st_size,
                            "version": file_version(sidecar),
                            "sha256": await asyncio.to_thread(sha256_file, sidecar),
                        }
                    )
            return out
        version = file_version(path)
        if args.get("version") and args["version"] != version:
            raise NodeError("This media copy has changed. Refresh it before continuing.")
        if kind == "release" and isinstance(args.get("linked"), dict):
            # Moved by a link: the other name must still be these very bytes.
            other = self.path(args["linked"].get("root_id", ""), args["linked"].get("path", ""))
            if not other.is_file() or other.is_symlink() or not os.path.samefile(path, other):
                raise NodeError("This file changed after it was moved, so it was kept.")
            async with self._mutation_lock:
                path.unlink()
            return {"removed": True}
        checksum = await asyncio.to_thread(sha256_file, path)
        if file_version(path) != version:
            raise NodeError("The file changed while it was being read.")
        if kind == "checksum":
            return {"sha256": checksum, "version": version, "size_bytes": version["size_bytes"]}
        # release: only the exact bytes whose verified copy now lives elsewhere.
        if checksum != args.get("sha256"):
            raise NodeError("This file changed after it was copied, so it was kept.")
        async with self._mutation_lock:
            path.unlink()
        return {"removed": True}

    async def _remove_media(self, root_id, path, args):
        """Remove a library video someone chose to stop storing: the file, the
        subtitle files named after it, the folders that leaves empty (never the
        library folder itself) and the playback copies made from it. Only the
        exact file that was checked: a changed file is kept."""
        if not is_library(root_id) or path.is_symlink() or (
            path.exists() and not path.is_file()
        ):
            raise NodeError("Choose a file in a library folder.")
        if not path.exists():
            return {"removed": False, "absent": True, "bytes": 0}
        if path.suffix.lower() not in VIDEO_EXTENSIONS:
            raise NodeError("Choose a video file.")
        if args.get("version") != file_version(path):
            raise NodeError("This file changed since it was checked, so it was kept. Refresh it first.")
        root = self.roots[root_id]
        freed = path.stat().st_size
        async with self._mutation_lock:
            sidecars = [
                s for s in path.parent.iterdir()
                if s.name.startswith(path.stem + ".")
                and s.suffix.lower() in SUBTITLE_EXTENSIONS
                and s.is_file() and not s.is_symlink()
            ]
            path.unlink()
            for sidecar in sidecars:
                freed += sidecar.stat().st_size
                sidecar.unlink()
            folder = path.parent
            while folder != root and root in folder.parents:
                try:
                    folder.rmdir()  # Only when nothing else is in it.
                except OSError:
                    break
                folder = folder.parent
        from .playable import prune

        copies = Path(self.cache_root) / "playable"
        if copies.is_dir():
            prune(self, copies)
        return {"removed": True, "bytes": freed, "sidecars": len(sidecars)}

    async def _link(self, root_id, args):
        """Move a library file to another library folder on the same disk by
        giving it a second name: nothing is copied. The old name goes later."""
        from_root = str(args.get("from_root") or "")
        if not is_library(root_id) or not is_library(from_root) or from_root == root_id:
            raise NodeError("Links go between two library folders.")
        source = self.path(from_root, args.get("path", ""))
        target = self.path(root_id, args.get("path", ""), write=True)
        if (
            source.suffix.lower() not in VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS
            or not source.is_file()
            or source.is_symlink()
        ):
            raise NodeError("Choose a media file.")
        if args.get("version") != file_version(source):
            raise NodeError("The original changed since it was checked.")

        def result(placed):
            return {
                "path": args["path"],
                "root_id": root_id,
                "version": file_version(target),
                "placed": placed,
            }

        if target.exists():
            if target.is_file() and os.path.samefile(source, target):
                return result(False)
            raise NodeError("A different file already exists at the destination.")
        if self.roots[root_id].stat().st_dev != source.stat().st_dev:
            raise NodeError("These folders are on different disks.")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.link(source, target)
        except FileExistsError:
            if not os.path.samefile(source, target):
                raise NodeError("A different file already exists at the destination.") from None
            return result(False)
        except OSError:
            raise NodeError("This disk can't give a file two names.") from None
        return result(True)

    async def _receive(self, root_id, args, operation_id):
        """A resumable, verified copy into a library folder from another disk
        on this computer or, through the fetcher, from another computer."""
        if not is_library(root_id):
            raise NodeError("Copies arrive only in a library folder.")
        target = self.path(root_id, args.get("path", ""), write=True)
        if target.suffix.lower() not in VIDEO_EXTENSIONS | SUBTITLE_EXTENSIONS:
            raise NodeError("Choose a media destination.")
        size, expected = int(args["size_bytes"]), str(args["sha256"])

        def result(placed):
            return {
                "path": args["path"],
                "root_id": root_id,
                "sha256": expected,
                "version": file_version(target),
                "placed": placed,
            }

        if target.exists():
            if await asyncio.to_thread(sha256_file, target) == expected:
                return result(False)
            raise NodeError("A different file already exists at the destination.")
        target.parent.mkdir(parents=True, exist_ok=True)
        incoming = target.parent / ".sparrow-incoming"
        incoming.mkdir(exist_ok=True)
        if incoming.is_symlink():
            raise NodeError("Unsafe incoming folder.")
        temp = incoming / operation_id
        have = temp.stat().st_size if temp.exists() else 0
        if have > size:
            temp.unlink()
            have = 0
        if shutil.disk_usage(target.parent).free < size - have + 64 * 1024 * 1024:
            raise NodeError("There is not enough free space to safely copy this file.")
        if have < size and args.get("from_root"):
            if not is_library(args["from_root"]):
                raise NodeError("Copies come only from a library folder.")
            source = self.path(args["from_root"], args["from_path"])
            if args.get("version") != file_version(source):
                raise NodeError("The original changed since it was checked.")

            def copy():
                with source.open("rb") as reader, temp.open("ab") as output:
                    reader.seek(have)
                    shutil.copyfileobj(reader, output, READ_CHUNK)
                    output.flush()
                    os.fsync(output.fileno())

            await asyncio.to_thread(copy)
        elif have < size:
            if not self.fetcher:
                raise NodeError("This computer can't receive copies. Update Sparrow Node.")
            with temp.open("ab") as output:
                async for chunk in self.fetcher(args["source"], have):
                    have += len(chunk)
                    if have > size:
                        break
                    await asyncio.to_thread(output.write, chunk)
                output.flush()
                os.fsync(output.fileno())
        if temp.stat().st_size != size or await asyncio.to_thread(sha256_file, temp) != expected:
            temp.unlink(missing_ok=True)
            raise NodeError("The copy did not match the original. It will be copied again.")
        try:
            os.link(temp, target)
        except FileExistsError:
            if await asyncio.to_thread(sha256_file, target) != expected:
                raise NodeError("A different file already exists at the destination.") from None
            temp.unlink()
            return result(False)
        temp.unlink()
        return result(True)

    async def _download(self, kind, args):
        from ..models import TorrentClientConfig
        from ..services.torrent_client import TorrentManager

        if not self.downloader:
            raise NodeError("No download app is configured on this node.")
        manager = TorrentManager(TorrentClientConfig.from_dict(self.downloader))
        if not await manager.connect():
            raise NodeError("The node cannot reach its download app.")
        if kind == "download_add":
            info_hash = args.get("info_hash", "")
            if not re.fullmatch("[a-f0-9]{40}", info_hash):
                raise NodeError("Invalid content hash.")
            path = self.path("staging", args["path"], write=True)
            existing = await manager.get_torrent_status(info_hash)
            if existing:
                if (
                    not existing.get("save_path")
                    or Path(existing["save_path"]).resolve() != path
                ):
                    raise NodeError(
                        "This torrent already exists outside this request’s staging folder. Sparrow will not take over or remove it."
                    )
                return {"hash": info_hash, "existing": True}
            from ..services.torrent_client import build_magnet

            if path == self.roots["staging"]:
                raise NodeError("Downloads need an isolated staging folder.")
            path.mkdir(parents=True, exist_ok=True)
            result = await manager.add_magnet(
                build_magnet(info_hash, args.get("name", "")), str(path)
            )
            if not result:
                raise NodeError(
                    "The download app did not confirm this transfer. Reconcile its hash before retrying."
                )
            return {"hash": result}
        info_hash = args.get("hash", "")
        if not re.fullmatch("[a-f0-9]{40}", info_hash):
            raise NodeError("Invalid content hash.")
        if kind == "download_status":
            result = await manager.get_torrent_status(info_hash)
            if result:
                result = dict(result)
                result["status"] = getattr(
                    result.get("status"), "value", result.get("status")
                )
                result.pop("save_path", None)
            return result
        current = await manager.get_torrent_status(info_hash)
        if current:
            with self.db() as db:
                owned = db.execute(
                    "SELECT payload FROM operations WHERE json_extract(payload,'$.kind')='download_add' AND json_extract(payload,'$.args.info_hash')=?",
                    (info_hash,),
                ).fetchall()
            paths = [
                self.path(
                    "staging", json.loads(r["payload"])["args"]["path"], write=True
                )
                for r in owned
            ]
            if (
                not current.get("save_path")
                or Path(current["save_path"]).resolve() not in paths
            ):
                raise NodeError(
                    "This transfer is outside Sparrow’s recorded staging folders. Its controls were left untouched."
                )
        elif kind in ("download_stop", "download_remove"):
            return {"confirmed": True, "already_absent": True}
        if kind == "download_stop":
            result = await manager.stop_torrent(info_hash)
        elif kind == "download_start":
            result = await manager.start_torrent(info_hash)
        elif kind == "download_select":
            if not current:
                return {"pending": True}
            from ..services.torrent_client import select_files

            from .scout import resolve

            files = [str(f) for f in (args.get("files") or [])][:200]
            titles = [str(t) for t in (args.get("titles") or [])][:3]
            return await select_files(manager, info_hash, files, lambda listing, wanted: resolve(listing, wanted, titles))
        elif kind == "download_remove":
            # Downloader never deletes files; folder jail owns any later cleanup.
            result = await manager.delete_torrent(info_hash, delete_files=False)
        else:
            raise NodeError("Unknown download operation.")
        if result is False:
            raise NodeError(
                "The download app did not confirm the requested control. It will retry when connected."
            )
        return {"confirmed": True}
        raise NodeError("Unknown download operation.")

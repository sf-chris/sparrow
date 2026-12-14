"""Text subtitles inside library files, read out once per file version and kept.

Reading a subtitle track out of a film means the storage computer reads the
whole file (a 13 GB film takes a minute or more), so no play should wait on
it. Every text track is read out ahead of time and kept on disk under the
server's data folder (a small memory cache in front), keyed by the file's
version, so it survives restarts and a changed file is read again:

- When a file lands, the computer holding it makes its browser-ready copy
  (playable.make_copy) and reads out every text track in that same pass into
  small files beside the copy, recorded with it; the server fetches those
  with an ordinary read.
- Files that get no copy, copies made before this, and computers that don't
  read subtitles out with their copy yet are read out here in the background
  (``index_pending``): one file at a time on each computer, every text track
  in one pass where the computer can (capability ``subtitle_batch``), at the
  lowest priority there. Computers that can't yet (one track a pass, at full
  priority) only get files that landed in the last day, until they update.
- Opening a title reads out the tracks its viewer will want, if not kept yet.
- A play asking for a track that isn't kept reads it then, as the fallback.
  However many players, cast links and warm-ups ask while it runs, it is read
  once; a read that outlasts the person waiting goes on and is kept for their
  next try.

A storage computer has four workers for everything it serves. Reads for a
player run one at a time per computer; background reads (indexing, warm-ups)
run one at a time beside them, the newest title opened first among warm-ups,
so they never queue a pile of whole-file reads in front of someone pressing
Play. Deterministic plumbing, no model call.
"""

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import time
from collections import OrderedDict
from pathlib import Path

from .node_executor import READ_CHUNK, NodeError, canonical

log = logging.getLogger("sparrow.playback")

TEXT_SUBTITLES = ("subrip", "ass", "ssa", "webvtt", "mov_text", "text")
# How long a storage computer may take over one whole-file read (its own
# limit, see node_executor.SUBTITLE_TIMEOUT, plus a margin for the queue).
EXTRACT_TIMEOUT = 1320
# A track that failed is not read again for this long (a player retrying, or
# a page reloaded, must not start another whole-file read straight away).
FAILURE_MEMORY = 60
BATCH = 16  # Tracks a computer reads out in one pass at most.
TICK = 600  # Seconds between looks for files whose subtitles aren't kept.
RETRY = 24 * 3600  # A file whose subtitles couldn't be read is tried a day later.
NEW_FILE = 24 * 3600  # What counts as just landed, for computers not updated yet.


class Pending(Exception):
    """The track is still being read; it is kept when it arrives."""


class EmbeddedSubtitles:
    def __init__(self, nodes, folder, *, accounts=None, memory=16):
        self.nodes = nodes
        self.accounts = accounts
        self.folder = Path(folder)
        self.memory = OrderedDict()  # key -> WebVTT, newest last
        self.limit = memory
        self.tasks = {}  # key -> the asyncio task reading it (one may read several)
        self.failed = {}  # key -> (monotonic time, message)
        self.reading = {}  # node id -> lock: a player's reads, one at a time
        self.background = {}  # node id -> lock: indexing and warm-ups, one at a time
        self.turn = {}  # node id -> the newest warm-up, which goes next
        self.wake = asyncio.Event()

    # ── What is kept ─────────────────────────────────────────────────────

    @staticmethod
    def key(node_id, root_id, path, version, index):
        identity = canonical([node_id or "local", root_id, path, canonical(version), int(index)])
        return hashlib.sha256(identity.encode()).hexdigest()

    def _file(self, key):
        return self.folder / key[:2] / f"{key}.vtt"

    def kept(self, key):
        return key in self.memory or self._file(key).is_file()

    def cached(self, key):
        if key in self.memory:
            self.memory.move_to_end(key)
            return self.memory[key]
        try:
            vtt = self._file(key).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        self._remember(key, vtt)
        return vtt

    def _remember(self, key, vtt):
        self.memory[key] = vtt
        self.memory.move_to_end(key)
        while len(self.memory) > self.limit:
            self.memory.popitem(last=False)

    def _keep(self, key, vtt):
        self._remember(key, vtt)
        target = self._file(key)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            spare = target.with_suffix(".part")
            spare.write_text(vtt, encoding="utf-8")
            spare.replace(target)
        except OSError as exc:  # Kept in memory; the disk copy is a courtesy.
            log.warning("Could not keep a subtitle track on disk: %s", exc)

    def collect(self, current):
        """Remove kept tracks of files that changed or left the library
        (``current``: the keys of every text track in the library now)."""
        removed = 0
        for kept in self.folder.glob("*/*.vtt"):
            if kept.stem not in current:
                kept.unlink(missing_ok=True)
                self.memory.pop(kept.stem, None)
                removed += 1
        return removed

    def _recent_failure(self, key):
        failure = self.failed.get(key)
        if failure and time.monotonic() - failure[0] < FAILURE_MEMORY:
            return failure[1]
        self.failed.pop(key, None)
        return None

    @staticmethod
    def stored(asset):
        """Tracks read out with the file's browser-ready copy, on the computer
        holding it: {index: its file}, for this version of the file only."""
        copy = asset.get("playable") or {}
        version = (asset.get("facts") or {}).get("version")
        if not version or (copy.get("source") or {}).get("version") != version:
            return {}
        return {int(i): entry for i, entry in (copy.get("subtitles") or {}).items()}

    def batches(self, node_id):
        """Whether the storage computer reads several tracks in one pass."""
        if not node_id or node_id == "local":
            return True  # This server's own storage runs this version.
        info = self.nodes.info(node_id) or {}
        return bool((info.get("capabilities") or {}).get("subtitle_batch"))

    # ── Reading ──────────────────────────────────────────────────────────

    def start(self, node_id, root_id, path, version, indexes, *, queue=True, stored=None):
        """Begin reading the tracks not already kept or being read, in one
        pass where the storage computer can; returns {index: task}. ``queue``
        waits a turn among a player's reads (background work holds its own)."""
        wanted, running = [], {}
        for index in dict.fromkeys(int(i) for i in indexes):
            key = self.key(node_id, root_id, path, version, index)
            if key in self.tasks:
                running[index] = self.tasks[key]
            elif self.cached(key) is None and not self._recent_failure(key):
                wanted.append(index)
        if self.batches(node_id):
            groups = [wanted[i:i + BATCH] for i in range(0, len(wanted), BATCH)]
        else:
            groups = [[i] for i in wanted]
        for group in groups:
            keys = {i: self.key(node_id, root_id, path, version, i) for i in group}
            mine = {i: e for i, e in (stored or {}).items() if i in keys}
            task = asyncio.ensure_future(self._read(node_id, root_id, path, version, keys, queue, mine))
            for index, key in keys.items():
                self.tasks[key] = task
                running[index] = task

            def done(finished, keys=keys):
                for key in keys.values():
                    if self.tasks.get(key) is finished:
                        self.tasks.pop(key, None)
                if not finished.cancelled():
                    finished.exception()  # Kept per track in self.failed.

            task.add_done_callback(done)
        return running

    async def _fetch(self, node_id, entry):
        """A track kept beside the browser-ready copy: a small file, read
        with ordinary reads."""
        size = int((entry.get("version") or {}).get("size_bytes") or 0)
        if not 0 < size <= 16 * 1024 * 1024:
            raise NodeError("The kept subtitle file is empty or too large.")
        data = bytearray()
        while len(data) < size:
            result = await self.nodes.execute(node_id, "read", {
                "root_id": entry["root_id"], "path": entry["path"], "version": entry["version"],
                "offset": len(data), "length": min(READ_CHUNK, size - len(data)),
            }, timeout=30)
            block = base64.b64decode(result["bytes"], validate=True)
            if not block:
                raise NodeError("The kept subtitle file was cut short.")
            data += block
        text = bytes(data).decode("utf-8", errors="replace")
        return {"text": text, "format": "ass"} if entry.get("format") == "ass" else {"vtt": text}

    async def _read(self, node_id, root_id, path, version, keys, queue=True, stored=None):
        """Read these tracks ({index: key}); keep each one that arrives."""
        lock = self.reading.setdefault(node_id or "local", asyncio.Lock()) if queue else None
        async with lock or contextlib.nullcontext():
            keys = {i: k for i, k in keys.items() if self.cached(k) is None}
            results = {}
            for index, entry in (stored or {}).items():
                if index in keys:
                    try:
                        results[index] = await self._fetch(node_id, entry)
                    except (NodeError, ValueError, KeyError) as exc:
                        # Gone from the computer's cache: read out of the file.
                        log.info("Kept subtitle %s not fetched: %s", entry.get("path"), exc)
            remaining = sorted(i for i in keys if i not in results)
            args = {"root_id": root_id, "path": path, "version": version}
            broken = set()
            try:
                if len(remaining) == 1:
                    results[remaining[0]] = await self.nodes.execute(
                        node_id, "subtitle_extract", {**args, "index": remaining[0]},
                        timeout=EXTRACT_TIMEOUT)
                elif remaining:
                    answer = await self.nodes.execute(
                        node_id, "subtitle_extract", {**args, "indexes": remaining},
                        timeout=EXTRACT_TIMEOUT)
                    results.update({int(i): r for i, r in (answer.get("tracks") or {}).items()})
            except NodeError as exc:
                for index in remaining:
                    self.failed[keys[index]] = (time.monotonic(), str(exc))
                    broken.add(index)
                if len(remaining) == len(keys):
                    raise
            for index, key in keys.items():
                if index in broken:
                    continue
                result = results.get(index)
                try:
                    if not result:
                        raise NodeError("The storage computer returned no text for this subtitle track.")
                    self._keep(key, await as_vtt(result))
                    self.failed.pop(key, None)
                except NodeError as exc:
                    self.failed[key] = (time.monotonic(), str(exc))

    async def vtt(self, node_id, root_id, path, version, index, *, stored=None, wait=150.0):
        """The track as WebVTT. Raises Pending when it isn't read within
        ``wait`` seconds (the read goes on and is kept), NodeError if it can't
        be read."""
        key = self.key(node_id, root_id, path, version, index)
        found = self.cached(key)
        if found is not None:
            return found
        failure = self._recent_failure(key)
        if failure:
            raise NodeError(failure)
        task = self.start(node_id, root_id, path, version, [index], stored=stored)[int(index)]
        try:
            await asyncio.wait_for(asyncio.shield(task), wait)
        except asyncio.TimeoutError as exc:
            raise Pending() from exc
        found = self.cached(key)
        if found is None:
            raise NodeError(self._recent_failure(key) or "This subtitle track could not be read.")
        return found

    async def _background(self, node_id, root_id, path, version, indexes, stored=None):
        """Read these tracks as background work (the caller holds its turn)."""
        running = self.start(node_id, root_id, path, version, indexes, queue=False, stored=stored)
        for task in dict.fromkeys(running.values()):
            try:
                await asyncio.shield(task)
            except Exception as exc:  # Kept per track in self.failed.
                log.debug("Subtitle read-out stopped: %s", exc)

    async def warm(self, node_id, root_id, path, version, indexes, stored=None):
        """Read these tracks ahead of Play, as background work; a newer
        warm-up waiting replaces this one. Failures are only logged."""
        node = node_id or "local"
        ticket = object()
        self.turn[node] = ticket
        async with self.background.setdefault(node, asyncio.Lock()):
            if self.turn.get(node) is not ticket:
                return  # Another title was opened since: it goes instead.
            await self._background(node_id, root_id, path, version, indexes, stored)

    # ── Indexing the library ─────────────────────────────────────────────

    def _save(self, asset_id, field, value):
        """Set (or, with None, remove) one entry of an asset's record."""
        with self.accounts.connect() as db:
            row = db.execute("SELECT data FROM assets WHERE id=?", (asset_id,)).fetchone()
            if not row:
                return
            data = json.loads(row["data"])
            if value is None:
                if field not in data:
                    return
                data.pop(field)
            else:
                data[field] = value
            db.execute("UPDATE assets SET data=? WHERE id=?", (canonical(data), asset_id))

    def pending(self):
        """Library files whose text tracks aren't all kept, by computer, and
        the keys of every text track in the library (for ``collect``)."""
        from .playable import needs_copy

        online = {
            n["id"]: n for n in self.nodes.list()
            if n["online"] and not n["disabled"] and n["capabilities"].get("transcode")
        }
        copies = os.getenv("SPARROW_PLAYABLE_COPIES", "on") != "off"
        with self.accounts.connect() as db:
            rows = db.execute("SELECT id,node_id,root_id,path,data FROM assets").fetchall()
        queues, current, now = {}, set(), time.time()
        for row in rows:
            if row["root_id"] == "cache":
                continue
            data = json.loads(row["data"])
            facts = data.get("facts") or {}
            version = facts.get("version")
            indexes = [t["index"] for t in facts.get("subtitle_tracks") or []
                       if t.get("codec") in TEXT_SUBTITLES]
            if not version or not indexes:
                continue
            keys = {i: self.key(row["node_id"], row["root_id"], row["path"], version, i) for i in indexes}
            current.update(keys.values())
            node = online.get(row["node_id"])
            missing = [i for i, k in keys.items() if not self.kept(k) and k not in self.tasks]
            if not node or not missing:
                continue
            batch = bool(node["capabilities"].get("subtitle_batch"))
            failed = data.get("subtitles_failed") or {}
            if (failed.get("version") == version and now - failed.get("at", 0) < RETRY
                    # A computer that updated since gets another try at once.
                    and (failed.get("batch") or not batch)):
                continue
            stored = self.stored(data)
            if not stored:
                copy, copy_failed = data.get("playable") or {}, data.get("playable_failed") or {}
                if (copies and batch and node["capabilities"].get("playable")
                        and needs_copy(facts, row["path"])
                        and (copy.get("source") or {}).get("version") != version
                        and copy_failed.get("version") != version):
                    continue  # Its browser-ready copy, coming, reads them out in that pass.
                if not batch and now - data.get("verified_at", 0) > NEW_FILE:
                    continue  # Not updated yet: one track a pass at full priority, so new files only.
            queues.setdefault(row["node_id"], []).append(
                (row["id"], row["root_id"], row["path"], version, missing, stored, batch)
            )
        return queues, current, len(rows)

    async def index_pending(self):
        """Read out what isn't kept: one file at a time on each computer,
        every computer at once; then remove what left the library."""
        queues, current, rows = self.pending()

        async def run(node_id, items):
            for asset_id, root_id, path, version, missing, stored, batch in items:
                async with self.background.setdefault(node_id or "local", asyncio.Lock()):
                    await self._background(node_id, root_id, path, version, missing, stored)
                keys = [self.key(node_id, root_id, path, version, i) for i in missing]
                left = [k for k in keys if not self.kept(k)]
                if left:
                    error = (self.failed.get(left[0]) or (0, "Not read."))[1]
                    log.info("Subtitles of %s not read out: %s", asset_id[:8], error[:200])
                    self._save(asset_id, "subtitles_failed", {
                        "version": version, "at": time.time(), "error": error[:300], "batch": batch,
                    })
                else:
                    self._save(asset_id, "subtitles_failed", None)

        await asyncio.gather(*(run(node_id, items) for node_id, items in queues.items()))
        if rows:
            self.collect(current)

    async def loop(self):
        await asyncio.sleep(90)  # Let the server finish starting first.
        while True:
            self.wake.clear()
            try:
                await self.index_pending()
            except Exception:  # A look that fails must not end the loop.
                log.exception("Subtitle read-out: look failed")
            try:
                await asyncio.wait_for(self.wake.wait(), TICK)
            except asyncio.TimeoutError:
                pass


async def as_vtt(result):
    """A node's answer as WebVTT: styled tracks arrive as ASS (older storage
    nodes send WebVTT only)."""
    if "vtt" in result:
        return result["vtt"]
    if result.get("error"):
        raise NodeError(result["error"])
    from .subtitle_worker import cues_from_text, render

    try:
        # A large typeset track takes seconds to parse: off the event loop,
        # and once per track version.
        return await asyncio.to_thread(
            lambda: render(cues_from_text(result["text"], result["format"]), vtt=True)
        )
    except (ValueError, KeyError) as exc:
        raise NodeError(str(exc) or "This subtitle track could not be read.") from exc


def wanted_tracks(tracks, values):
    """The text tracks a viewer's player would want at the start: those in
    their subtitle languages (the first track when they always want
    subtitles), and the file's default and forced tracks. None when
    subtitles are off, unless the file forces one."""
    text = [t for t in tracks if t.get("codec") in TEXT_SUBTITLES]
    mode = values.get("subtitle_mode", "auto")
    languages = [str(l).lower() for l in values.get("subtitle_languages") or []]
    wanted = [t for t in text if t.get("forced")]
    if mode != "off":
        from .media_state import language_code

        # As the player chooses (Watch: chooseSubtitles).
        matched = [t for t in text
                   if any(language_code(t.get("language") or "").startswith(l) for l in languages)]
        wanted += matched + [t for t in text if t.get("default")]
        if mode == "always" and not matched and text:
            wanted.append(text[0])
    return list(dict.fromkeys(t["index"] for t in wanted))

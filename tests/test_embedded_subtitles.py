"""Subtitles inside library files are read out ahead of any play and kept:
the library indexed in the background (every text track in one pass, from the
browser-ready copy's pass where it made them), one whole-file read however
many ask, a late read kept for the next try, kept on disk across restarts,
background reads one at a time beside a player's reads."""
import asyncio
import base64
import contextlib
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.agents import embedded_subtitles
from backend.agents.embedded_subtitles import EmbeddedSubtitles, Pending, wanted_tracks
from backend.agents.node_executor import NodeError, background_command

VERSION = {"size_bytes": 13_040_000_000, "mtime_ns": 1}


def vtt(index):
    return f"WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nTrack {index}.\n"


class FakeNodes:
    """A storage computer whose whole-file reads take as long as a test says."""

    def __init__(self, batch=True, fail=None):
        self.calls, self.paths, self.running, self.most = [], [], 0, 0
        self.release = asyncio.Event()
        self.release.set()
        self.batch, self.fail = batch, fail
        self.files, self.reads = {}, []  # Small files in its cache, and reads of them.

    def capabilities(self):
        return {"transcode": True, "playable": True, **({"subtitle_batch": 1} if self.batch else {})}

    def info(self, node_id):
        return {"capabilities": self.capabilities()}

    def list(self):
        return [{"id": "antivac", "online": True, "disabled": False, "capabilities": self.capabilities()}]

    async def execute(self, node_id, kind, args, timeout=60):
        if kind == "read":
            self.reads.append(args["path"])
            data = self.files[args["path"]][args["offset"]:args["offset"] + args["length"]]
            return {"bytes": base64.b64encode(data).decode()}
        assert kind == "subtitle_extract"
        self.calls.append((args.get("index"), args.get("indexes"), timeout))
        self.paths.append(args["path"])
        self.running += 1
        self.most = max(self.most, self.running)
        try:
            await self.release.wait()
            if self.fail:
                raise NodeError(self.fail)
            if "indexes" in args:
                return {"tracks": {str(i): {"vtt": vtt(i)} for i in args["indexes"]}}
            return {"vtt": vtt(args["index"])}
        finally:
            self.running -= 1


class EmbeddedSubtitleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.folder = Path(self.temp.name) / "subtitle-cache"

    def tearDown(self):
        self.temp.cleanup()

    def cache(self, nodes):
        return EmbeddedSubtitles(nodes, self.folder)

    async def test_one_read_however_many_ask_and_kept_across_restarts(self):
        nodes = FakeNodes()
        nodes.release.clear()
        cache = self.cache(nodes)
        asks = [asyncio.ensure_future(cache.vtt("antivac", "lib", "film.mkv", VERSION, 3)) for _ in range(4)]
        await asyncio.sleep(0.05)
        nodes.release.set()
        self.assertEqual(await asyncio.gather(*asks), [vtt(3)] * 4)
        self.assertEqual(len(nodes.calls), 1)
        # Long enough for a whole film read slowly beside a stream.
        self.assertGreaterEqual(nodes.calls[0][2], 1200)
        # A server restart: read from disk, not from the file again.
        again = self.cache(FakeNodes())
        self.assertEqual(await again.vtt("antivac", "lib", "film.mkv", VERSION, 3), vtt(3))
        self.assertEqual(again.nodes.calls, [])
        # A changed file is read again.
        changed = {**VERSION, "mtime_ns": 2}
        await again.vtt("antivac", "lib", "film.mkv", changed, 3)
        self.assertEqual(len(again.nodes.calls), 1)

    async def test_a_late_read_is_kept_for_the_next_try(self):
        nodes = FakeNodes()
        nodes.release.clear()
        cache = self.cache(nodes)
        with self.assertRaises(Pending):
            await cache.vtt("antivac", "lib", "film.mkv", VERSION, 3, wait=0.05)
        # The player asks again while it runs: it joins the same read.
        second = asyncio.ensure_future(cache.vtt("antivac", "lib", "film.mkv", VERSION, 3))
        await asyncio.sleep(0.05)
        nodes.release.set()
        self.assertEqual(await second, vtt(3))
        self.assertEqual(len(nodes.calls), 1)
        self.assertEqual(await cache.vtt("antivac", "lib", "film.mkv", VERSION, 3), vtt(3))
        self.assertEqual(len(nodes.calls), 1)

    async def test_a_failed_read_is_not_started_again_straight_away(self):
        nodes = FakeNodes(fail="ffmpeg could not process this file")
        cache = self.cache(nodes)
        for _ in range(3):
            with self.assertRaises(NodeError):
                await cache.vtt("antivac", "lib", "film.mkv", VERSION, 3)
        self.assertEqual(len(nodes.calls), 1)
        nodes.fail = None
        with patch.object(embedded_subtitles, "FAILURE_MEMORY", 0):
            self.assertEqual(await cache.vtt("antivac", "lib", "film.mkv", VERSION, 3), vtt(3))
        self.assertEqual(len(nodes.calls), 2)

    async def test_a_warm_up_reads_its_tracks_in_one_pass_and_a_player_joins_it(self):
        nodes = FakeNodes()
        nodes.release.clear()
        cache = self.cache(nodes)
        warm = asyncio.ensure_future(cache.warm("antivac", "lib", "film.mkv", VERSION, [2, 3]))
        await asyncio.sleep(0.05)
        play = asyncio.ensure_future(cache.vtt("antivac", "lib", "film.mkv", VERSION, 3))
        await asyncio.sleep(0.05)
        nodes.release.set()
        await warm
        self.assertEqual(await play, vtt(3))
        self.assertEqual(nodes.calls, [(None, [2, 3], embedded_subtitles.EXTRACT_TIMEOUT)])
        self.assertEqual(await cache.vtt("antivac", "lib", "film.mkv", VERSION, 2), vtt(2))
        self.assertEqual(len(nodes.calls), 1)

    async def test_an_older_node_reads_one_track_at_a_time(self):
        nodes = FakeNodes(batch=False)
        cache = self.cache(nodes)
        await cache.warm("antivac", "lib", "film.mkv", VERSION, [2, 3])
        self.assertEqual(sorted(c[0] for c in nodes.calls), [2, 3])
        self.assertEqual(nodes.most, 1)

    async def test_browsing_never_queues_reads_in_front_of_play(self):
        nodes = FakeNodes()
        nodes.release.clear()
        cache = self.cache(nodes)
        # Three titles opened in a row: the first reads, the last waits its
        # turn and the middle one is dropped.
        opened = [asyncio.ensure_future(cache.warm("antivac", "lib", f"{name}.mkv", VERSION, [2]))
                  for name in ("first", "second", "third")]
        await asyncio.sleep(0.05)
        self.assertEqual(len(nodes.calls), 1)
        # Play on another title reads beside the running warm-up, not after it.
        play = asyncio.ensure_future(cache.vtt("antivac", "lib", "chosen.mkv", VERSION, 3))
        await asyncio.sleep(0.05)
        self.assertEqual(len(nodes.calls), 2)
        self.assertEqual(nodes.most, 2)
        nodes.release.set()
        await asyncio.gather(play, *opened)
        self.assertEqual(nodes.paths, ["first.mkv", "chosen.mkv", "third.mkv"])

    async def test_styled_tracks_arrive_as_ass_and_are_kept_as_webvtt(self):
        class Styled(FakeNodes):
            async def execute(self, node_id, kind, args, timeout=60):
                self.calls.append(args)
                return {"format": "ass", "text": (
                    "[Script Info]\nScriptType: v4.00+\n\n[Events]\n"
                    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                    "Dialogue: 0,0:00:01.00,0:00:03.00,Default,,0,0,0,,Styled line.\n")}

        cache = self.cache(Styled())
        text = await cache.vtt("antivac", "lib", "film.mkv", VERSION, 4)
        self.assertTrue(text.startswith("WEBVTT"))
        self.assertIn("Styled line.", text)


class FakeAccounts:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.execute("CREATE TABLE assets(id TEXT PRIMARY KEY, item_id TEXT, node_id TEXT, "
                       "root_id TEXT, path TEXT, data TEXT)")

    @contextlib.contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    def add(self, asset_id, path, *, tracks=(2, 3), audio="aac", age=0, **data):
        facts = {
            "version": VERSION, "video_codec": "h264", "audio_tracks": [{"index": 1, "codec": audio}],
            "subtitle_tracks": [{"index": i, "codec": "subrip", "language": "eng"} for i in tracks]
            + [{"index": 9, "codec": "hdmv_pgs_subtitle", "language": "eng"}],
        }
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO assets VALUES (?, 'item', 'antivac', 'lib', ?, ?)", (
                asset_id, path, json.dumps({"facts": facts, "verified_at": time.time() - age, **data})))

    def data(self, asset_id):
        with self.connect() as db:
            return json.loads(db.execute("SELECT data FROM assets WHERE id=?", (asset_id,)).fetchone()["data"])

    def remove(self, asset_id):
        with self.connect() as db:
            db.execute("DELETE FROM assets WHERE id=?", (asset_id,))


class LibraryIndexTests(unittest.IsolatedAsyncioTestCase):
    """The main path: subtitles are read out when a file lands, not at Play."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.accounts = FakeAccounts(str(Path(self.temp.name) / "sparrow.db"))

    def tearDown(self):
        self.temp.cleanup()

    def cache(self, nodes):
        return EmbeddedSubtitles(nodes, Path(self.temp.name) / "subtitle-cache", accounts=self.accounts)

    def queued(self, cache):
        return [item[0] for items in cache.pending()[0].values() for item in items]

    async def test_every_text_track_is_read_out_in_one_pass_and_kept(self):
        nodes = FakeNodes()
        cache = self.cache(nodes)
        self.accounts.add("film", "film.mp4")  # Plays as it is: no copy coming.
        await cache.index_pending()
        # Image (picture) tracks are left to subtitle preparation.
        self.assertEqual(nodes.calls, [(None, [2, 3], embedded_subtitles.EXTRACT_TIMEOUT)])
        self.assertEqual(self.queued(cache), [])
        await cache.index_pending()
        self.assertEqual(len(nodes.calls), 1)
        # A play later is served what was kept, with no read of the file.
        nodes.fail = "must not read the file at play"
        self.assertEqual(await cache.vtt("antivac", "lib", "film.mp4", VERSION, 3), vtt(3))

    async def test_tracks_read_out_with_the_copy_are_fetched_with_ordinary_reads(self):
        nodes = FakeNodes()
        cache = self.cache(nodes)
        # Its copy is coming: that pass reads the subtitles out, not another.
        self.accounts.add("film", "film.mkv", audio="ac3")
        self.assertEqual(self.queued(cache), [])
        nodes.files = {"playable/k.s2.vtt": vtt(2).encode(), "playable/k.s3.vtt": vtt(3).encode()}
        copy = {"source": {"root_id": "lib", "path": "film.mkv", "version": VERSION}, "subtitles": {
            str(i): {"root_id": "cache", "path": f"playable/k.s{i}.vtt", "format": "vtt",
                     "version": {"size_bytes": len(vtt(i)), "mtime_ns": 5}} for i in (2, 3)}}
        self.accounts.add("film", "film.mkv", audio="ac3", playable=copy)
        await cache.index_pending()
        self.assertEqual(nodes.calls, [])
        self.assertEqual(sorted(nodes.reads), ["playable/k.s2.vtt", "playable/k.s3.vtt"])
        self.assertEqual(await cache.vtt("antivac", "lib", "film.mkv", VERSION, 2), vtt(2))
        # Gone from the computer's cache: read out of the file instead.
        nodes.files = {}
        fresh = self.cache(nodes)
        fresh.folder = Path(self.temp.name) / "elsewhere"
        stored = EmbeddedSubtitles.stored(self.accounts.data("film"))
        self.assertEqual(await fresh.vtt("antivac", "lib", "film.mkv", VERSION, 3, stored=stored), vtt(3))
        self.assertEqual(nodes.calls, [(3, None, embedded_subtitles.EXTRACT_TIMEOUT)])

    async def test_a_failure_waits_a_day_unless_the_computer_updates(self):
        nodes = FakeNodes(batch=False, fail="ffmpeg could not process this file")
        cache = self.cache(nodes)
        self.accounts.add("film", "film.mp4")
        await cache.index_pending()
        failed = self.accounts.data("film")["subtitles_failed"]
        self.assertEqual((failed["version"], failed["batch"]), (VERSION, False))
        self.assertEqual(self.queued(cache), [])
        # Updated (reads out every track in one pass, at the lowest priority).
        nodes.batch, nodes.fail = True, None
        with patch.object(embedded_subtitles, "FAILURE_MEMORY", 0):
            await cache.index_pending()
        self.assertEqual(nodes.calls[-1], (None, [2, 3], embedded_subtitles.EXTRACT_TIMEOUT))
        self.assertNotIn("subtitles_failed", self.accounts.data("film"))

    async def test_computers_not_updated_yet_only_read_out_new_files(self):
        nodes = FakeNodes(batch=False)
        cache = self.cache(nodes)
        self.accounts.add("old", "old.mp4", age=3 * 86400)
        self.accounts.add("new", "new.mp4")
        self.assertEqual(self.queued(cache), ["new"])
        await cache.index_pending()
        self.assertEqual(sorted(nodes.calls), [(2, None, 1320), (3, None, 1320)])
        self.assertEqual(nodes.most, 1)

    async def test_tracks_of_files_that_left_the_library_are_removed(self):
        cache = self.cache(FakeNodes())
        self.accounts.add("film", "film.mp4")
        self.accounts.add("other", "other.mp4", tracks=(4,))
        await cache.index_pending()
        self.assertEqual(len(list(cache.folder.glob("*/*.vtt"))), 3)
        self.accounts.remove("film")
        await cache.index_pending()
        self.assertEqual(len(list(cache.folder.glob("*/*.vtt"))), 1)


class WantedTrackTests(unittest.TestCase):
    TRACKS = [
        {"index": 2, "codec": "subrip", "language": "eng", "title": "English"},
        {"index": 3, "codec": "subrip", "language": "eng", "title": "English SDH", "hearing_impaired": True},
        {"index": 4, "codec": "subrip", "language": "fre", "forced": True},
        {"index": 5, "codec": "hdmv_pgs_subtitle", "language": "eng"},
        {"index": 6, "codec": "ass", "language": "spa", "default": True},
    ]

    def test_the_viewers_languages_with_forced_and_default_tracks(self):
        self.assertEqual(
            wanted_tracks(self.TRACKS, {"subtitle_mode": "auto", "subtitle_languages": ["en"]}),
            [4, 2, 3, 6],
        )

    def test_off_keeps_only_forced_tracks(self):
        self.assertEqual(wanted_tracks(self.TRACKS, {"subtitle_mode": "off", "subtitle_languages": ["en"]}), [4])

    def test_always_without_a_match_takes_the_first(self):
        tracks = [t for t in self.TRACKS if t["index"] in (2, 5)]
        self.assertEqual(wanted_tracks(tracks, {"subtitle_mode": "always", "subtitle_languages": ["de"]}), [2])
        self.assertEqual(wanted_tracks(tracks, {"subtitle_mode": "auto", "subtitle_languages": ["de"]}), [])


class BackgroundPriorityTests(unittest.TestCase):
    def test_linux_whole_file_reads_use_the_idle_disk_class(self):
        with patch("backend.agents.node_executor.sys.platform", "linux"), \
                patch("backend.agents.node_executor.shutil.which", return_value="/usr/bin/ionice"):
            self.assertEqual(background_command("/opt/ffmpeg"), ["/usr/bin/ionice", "-c3", "/opt/ffmpeg"])
        with patch("backend.agents.node_executor.sys.platform", "linux"), \
                patch("backend.agents.node_executor.shutil.which", return_value=None):
            self.assertEqual(background_command("/opt/ffmpeg"), ["/opt/ffmpeg"])
        with patch("backend.agents.node_executor.sys.platform", "darwin"):
            self.assertEqual(background_command("/opt/ffmpeg"), ["/opt/ffmpeg"])


if __name__ == "__main__":
    unittest.main()

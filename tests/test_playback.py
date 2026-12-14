import asyncio
import base64
import json
import secrets
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from pathlib import Path
from types import SimpleNamespace
import httpx
from fastapi import FastAPI
from backend.storage import Storage
from backend.models import SparrowConfig, LibraryItem, MediaType
from backend.agents.account_api import install_accounts, COOKIE
from backend.agents.nodes import Nodes
from backend.agents.catalogue import Catalogue
from backend.agents.playback import install_playback, byte_range
from backend.agents.node_executor import LOUDNESS, NodeError, executable, run_media, probe_file


async def make_video(folder, seconds=24):
    subtitle = folder / "original.srt"
    subtitle.write_text(
        "1\n00:00:01,000 --> 00:00:03,000\nFirst subtitle.\n\n2\n00:00:07,000 --> 00:00:10,000\nA second caption.\n\n3\n00:00:19,000 --> 00:00:22,000\nThe final subtitle.\n"
    )
    source = folder / "fixture.mp4"
    await run_media(
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=320x240:r=24",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=440",
        "-f",
        "lavfi",
        "-i",
        "sine=frequency=880",
        "-i",
        subtitle,
        "-t",
        str(seconds),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-map",
        "2:a",
        "-map",
        "3:0",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        "-c:s",
        "mov_text",
        "-metadata:s:a:0",
        "language=eng",
        "-metadata:s:a:1",
        "language=spa",
        "-metadata:s:s:0",
        "language=eng",
        "-movflags",
        "+faststart",
        "-y",
        source,
    )
    return source


class PlaybackTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if not executable("ffmpeg") or not executable("ffprobe"):
            self.skipTest("Packaged media tools required")
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.library = self.root / "library"
        self.library.mkdir()
        self.storage = Storage(str(self.root / "server"))
        await self.storage.load_all()
        await self.storage.save_config(
            SparrowConfig(
                library_dir=str(self.library), staging_dir=str(self.root / "incoming")
            )
        )
        self.app = FastAPI()
        self.accounts = install_accounts(self.app, self.storage, lambda: None)
        self.owner = self.accounts.create_user(
            "owner", "fixture-password-123", "Owner", bootstrap=True
        )
        self.nodes = Nodes(self.storage, lambda: None)
        self.catalogue = Catalogue(self.storage, self.nodes)
        install_playback(
            self.app, self.storage, self.accounts, self.nodes, self.catalogue
        )
        self.source = await make_video(self.library)
        self.facts = await probe_file(self.source)
        await self.storage.add_library_item(
            LibraryItem(
                id="movie",
                title="Fixture",
                media_type=MediaType.MOVIE,
                path=str(self.source),
            )
        )
        self.asset = self.catalogue.save_asset(
            "movie", "local", "library", "fixture.mp4", self.facts
        )
        self.client = self.browser(self.owner)

    def browser(self, user):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
            headers={"X-Sparrow-Request": "1"},
            cookies={COOKIE: self.accounts.new_session(user["id"])},
        )

    async def asyncTearDown(self):
        await self.client.aclose()
        hls = self.nodes.local()._hls_cache
        if hls:
            for identity in list(hls.jobs):
                await hls.stop(identity)
        self.temp.cleanup()

    async def start(self, **values):
        response = await self.client.post(
            "/api/v1/playback", json={"asset_id": self.asset, **values}
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_direct_ranges_captions_and_progress_ordering(self):
        first = await self.start()
        self.assertEqual(first["mode"], "direct")
        response = await self.client.get(first["url"], headers={"Range": "bytes=20-79"})
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.content, self.source.read_bytes()[20:80])
        self.assertEqual(
            response.headers["content-range"],
            f"bytes 20-79/{self.source.stat().st_size}",
        )
        suffix = await self.client.get(first["url"], headers={"Range": "bytes=-16"})
        self.assertEqual(suffix.content, self.source.read_bytes()[-16:])
        self.assertEqual(
            (
                await self.client.get(
                    first["url"], headers={"Range": "bytes=9999999999-"}
                )
            ).status_code,
            416,
        )
        caption = await self.client.get(first["subtitles"][0]["url"])
        self.assertIn("WEBVTT", caption.text)
        self.assertIn("A second caption.", caption.text)
        # The converted track is kept: asking again does not extract it again.
        with patch.object(self.nodes, "execute", AsyncMock(side_effect=AssertionError("extracted twice"))):
            again = await self.client.get(first["subtitles"][0]["url"])
        self.assertEqual(again.text, caption.text)
        endpoint = f'/api/v1/playback/{first["id"]}/progress'
        self.assertTrue(
            (
                await self.client.put(endpoint, json={"sequence": 2, "position": 12})
            ).json()["saved"]
        )
        self.assertFalse(
            (
                await self.client.put(endpoint, json={"sequence": 1, "position": 20})
            ).json()["saved"]
        )
        self.assertEqual((await self.start())["position"], 12)
        self.assertFalse(
            (
                await self.client.put(endpoint, json={"sequence": 3, "position": 20})
            ).json()["saved"]
        )
        self.assertEqual(
            self.catalogue.asset(self.owner, self.asset)["watch"]["position"], 12
        )
        # A TV this browser drives takes the place back from a newer session.
        claimed = await self.client.put(
            endpoint, json={"sequence": 4, "position": 21, "claim": True}
        )
        self.assertTrue(claimed.json()["saved"])
        self.assertEqual(
            self.catalogue.asset(self.owner, self.asset)["watch"]["position"], 21
        )

    async def test_a_read_that_times_out_is_asked_again_before_the_stream_is_cut(self):
        session = await self.start()
        real = self.nodes.execute
        failures = {"left": 2}

        async def busy(node_id, kind, args, timeout=30, **extra):
            # The storage computer is busy (every worker on a whole-file read)
            # for the first two asks of the opening.
            if kind == "read" and args["offset"] == 0 and failures["left"]:
                failures["left"] -= 1
                raise NodeError("Storage did not respond in time.")
            return await real(node_id, kind, args, timeout=timeout, **extra)

        with patch.object(self.nodes, "execute", side_effect=busy), \
                patch("backend.agents.playback.READ_RETRIES", (0, 0)):
            response = await self.client.get(session["url"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, self.source.read_bytes())
        self.assertEqual(failures["left"], 0)

        async def gone(node_id, kind, args, timeout=30, **extra):
            if kind == "read":
                raise NodeError("Storage did not respond in time.")
            return await real(node_id, kind, args, timeout=timeout, **extra)

        calls = []
        with patch.object(self.nodes, "execute", side_effect=gone) as failing, \
                patch("backend.agents.playback.READ_RETRIES", (0, 0)):
            with self.assertRaises(Exception):
                await self.client.get(session["url"])
            calls = [c for c in failing.call_args_list if c.args[1] == "read"]
        # Asked three times (two retries), then the response is cut.
        self.assertEqual(len(calls), 3)

    async def test_slow_subtitles_answer_retry_later_and_are_kept_when_read(self):
        session = await self.start()
        caption = session["subtitles"][0]
        real = self.nodes.execute
        release = asyncio.Event()
        extracted = []

        async def slow(node_id, kind, args, timeout=30, **extra):
            if kind == "subtitle_extract":
                extracted.append(args)
                await release.wait()
            return await real(node_id, kind, args, timeout=timeout, **extra)

        embedded = self.app.state.embedded_subtitles
        with patch.object(self.nodes, "execute", side_effect=slow):
            original = embedded.vtt

            async def impatient(*args, **kwargs):
                return await original(*args, **{**kwargs, "wait": 0.1})

            with patch.object(embedded, "vtt", side_effect=impatient):
                first = await self.client.get(caption["url"])
                self.assertEqual(first.status_code, 503, first.text)
                self.assertEqual(first.headers["retry-after"], "5")
                # Asked again while it reads: no second whole-file read.
                self.assertEqual((await self.client.get(caption["url"])).status_code, 503)
            release.set()
            for _ in range(100):
                if not embedded.tasks:
                    break
                await asyncio.sleep(0.05)
        self.assertEqual(len(extracted), 1)
        # The late result was kept: served without reading the file again.
        with patch.object(self.nodes, "execute", AsyncMock(side_effect=AssertionError("read again"))):
            kept = await self.client.get(caption["url"])
        self.assertEqual(kept.status_code, 200)
        self.assertIn("A second caption.", kept.text)

    async def test_the_node_reads_several_subtitle_tracks_in_one_pass(self):
        self.assertEqual(self.nodes.local().capabilities()["subtitle_batch"], 1)
        index = self.facts["subtitle_tracks"][0]["index"]
        args = {"root_id": "library", "path": "fixture.mp4", "version": self.facts["version"]}
        both = await self.nodes.execute("local", "subtitle_extract", {**args, "indexes": [index]}, timeout=120)
        self.assertIn("A second caption.", both["tracks"][str(index)]["vtt"])
        one = await self.nodes.execute("local", "subtitle_extract", {**args, "index": index}, timeout=120)
        self.assertEqual(one, both["tracks"][str(index)])
        with self.assertRaises(NodeError):
            await self.nodes.execute(
                "local", "subtitle_extract", {**args, "indexes": [self.facts["video_index"]]}, timeout=120
            )

    async def test_media_urls_enforce_personal_sessions_scope_and_revocation(self):
        first = await self.start()
        invitation = self.accounts.invite("viewer", [])
        user = self.accounts.create_user(
            "viewer", "fixture-password-456", "Viewer", invitation=invitation
        )
        async with self.browser(user) as viewer:
            self.assertEqual((await viewer.get(first["url"])).status_code, 404)
            self.assertEqual(
                (
                    await viewer.post("/api/v1/playback", json={"asset_id": self.asset})
                ).status_code,
                404,
            )
        self.accounts.revoke(self.client.cookies.get(COOKIE))
        self.assertEqual((await self.client.get(first["url"])).status_code, 401)

    async def test_format_fallback_prepares_real_seekable_audio_selected_segments(self):
        second_audio = self.facts["audio_tracks"][1]["index"]
        session = await self.start(
            audio_index=second_audio, position=18, force_transcode=True
        )
        self.assertEqual(session["mode"], "hls")
        playlist = await self.client.get(session["url"])
        self.assertIn("#EXT-X-ENDLIST", playlist.text)
        # The opening comes in 2-second pieces, then 6-second ones.
        lengths = [
            float(line[8:].rstrip(","))
            for line in playlist.text.splitlines()
            if line.startswith("#EXTINF:")
        ]
        self.assertEqual(lengths, [2, 2, 2, 6, 6, 6])
        prefix = session["url"].rsplit("/", 1)[0]
        for index in (3, 0):
            segment = await self.client.get(f"{prefix}/{index}.ts")
            self.assertEqual(
                segment.status_code,
                200,
                segment.text[:200] if segment.status_code != 200 else "",
            )
            self.assertGreater(len(segment.content), 1000)
            path = self.root / f"segment-{index}.ts"
            path.write_bytes(segment.content)
            facts = await probe_file(path)
            self.assertEqual(facts["video_codec"], "h264")
            self.assertEqual(facts["audio_tracks"][0]["codec"], "aac")
        self.assertEqual(
            (await self.client.delete(f'/api/v1/playback/{session["id"]}')).status_code,
            200,
        )
        self.assertEqual((await self.client.get(f"{prefix}/0.ts")).status_code, 404)

    def tv(self):
        """A TV's player: no Sparrow sign-in, its own origin."""
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
            headers={"Origin": "https://receiver.example"},
        )

    async def test_cast_link_plays_without_sign_in_until_access_ends(self):
        session = await self.start()
        cast = session["cast"]
        self.assertTrue(cast["url"].startswith("/api/v1/cast/"))
        self.assertNotIn(session["id"], cast["url"].split("/")[-1][32:])
        async with self.tv() as tv:
            response = await tv.get(cast["url"], headers={"Range": "bytes=20-79"})
            self.assertEqual(response.status_code, 206, response.text[:200])
            self.assertEqual(response.content, self.source.read_bytes()[20:80])
            self.assertEqual(response.headers["access-control-allow-origin"], "*")
            self.assertIn("Content-Range", response.headers["access-control-expose-headers"])
            head = await tv.head(cast["url"])
            self.assertEqual(head.status_code, 200)
            self.assertEqual(int(head.headers["content-length"]), self.source.stat().st_size)
            preflight = await tv.options(
                cast["url"],
                headers={
                    "Access-Control-Request-Method": "GET",
                    "Access-Control-Request-Headers": "range",
                },
            )
            self.assertEqual(preflight.status_code, 204)
            self.assertIn("Range", preflight.headers["access-control-allow-headers"])
            caption = await tv.get(cast["subtitles"][0]["url"])
            self.assertIn("A second caption.", caption.text)
            # A guessed or altered link is refused, like an ended one.
            token = cast["url"].split("/")[4]
            forged = token[:-1] + ("0" if token[-1] != "0" else "1")
            self.assertEqual(
                (await tv.get(cast["url"].replace(token, forged))).status_code, 404
            )
            # The browser's own media address still needs the sign-in.
            self.assertEqual((await tv.get(session["url"])).status_code, 401)
            # Signing that device out ends the TV's link too.
            other = self.browser(self.owner)
            second = (
                await other.post("/api/v1/playback", json={"asset_id": self.asset})
            ).json()
            self.accounts.revoke(self.client.cookies.get(COOKIE))
            self.assertEqual((await tv.get(cast["url"])).status_code, 404)
            self.assertEqual((await tv.get(second["cast"]["url"])).status_code, 200)
            # Losing access to the library ends it.
            with self.accounts.connect() as db:
                db.execute("UPDATE users SET disabled=1 WHERE id=?", (self.owner["id"],))
            self.assertEqual((await tv.get(second["cast"]["url"])).status_code, 404)
            await other.aclose()

    async def test_google_cast_is_told_what_it_plays_and_shows_the_poster(self):
        session = await self.start()
        self.assertIsNone(session["cast"]["poster"])
        art = Path(self.storage.data_dir) / "art"
        art.mkdir(exist_ok=True)
        (art / "poster_7.jpg").write_bytes(b"\xff\xd8poster")
        await self.storage.update_library_item("movie", poster_path="/art/poster_7.jpg")
        session = await self.start()
        tv = session["cast"]["tv"]
        self.assertEqual(
            (tv["url"], tv["content_type"], tv["segments"]),
            (session["cast"]["url"], "video/mp4", None),
        )
        async with self.tv() as client:
            poster = await client.get(session["cast"]["poster"])
            self.assertEqual(poster.status_code, 200)
            self.assertEqual(poster.content, b"\xff\xd8poster")
            self.assertEqual(poster.headers["access-control-allow-origin"], "*")
            # A file that plays as it is has no stream listing.
            listing = session["cast"]["url"].replace("/media", "/hls/tv.m3u8")
            self.assertEqual((await client.get(listing)).status_code, 409)
            # Converted: H.264 and AAC in MPEG-TS, named before any piece.
            converted = (await self.start(force_transcode=True))["cast"]["tv"]
            self.assertEqual(converted["segments"], "ts")
            named = (await client.get(converted["url"])).text
            self.assertIn('CODECS="avc1.640028,mp4a.40.2"', named)
            self.assertEqual(named.splitlines()[-1], "converted.m3u8")
            base = converted["url"].rsplit("/", 1)[0]
            self.assertIn("0.ts", (await client.get(f"{base}/converted.m3u8")).text)
            # The link ends with its session, poster included.
            await self.client.delete(f'/api/v1/playback/{session["id"]}')
            self.assertEqual((await client.get(session["cast"]["poster"])).status_code, 404)

    async def test_cast_link_ends_with_the_session(self):
        session = await self.start()
        async with self.tv() as tv:
            self.assertEqual((await tv.get(session["cast"]["url"])).status_code, 200)
            await self.client.delete(f'/api/v1/playback/{session["id"]}')
            self.assertEqual((await tv.get(session["cast"]["url"])).status_code, 404)

    async def test_cast_stream_carries_the_chosen_subtitle_on_the_video_clock(self):
        session = await self.start(position=12)
        self.assertEqual(session["mode"], "direct")
        stream = session["cast"]["stream"]
        self.assertIsNotNone(stream)
        caption = session["subtitles"][0]
        async with self.tv() as tv:
            master = await tv.get(f'{stream}?subtitle={caption["index"]}&start=12')
            self.assertEqual(master.status_code, 200, master.text)
            self.assertIn("#EXT-X-START:TIME-OFFSET=12.000", master.text)
            self.assertIn('TYPE=SUBTITLES,GROUP-ID="subs"', master.text)
            self.assertIn('LANGUAGE="en"', master.text)
            self.assertIn(f'URI="subs/{caption["index"]}.m3u8"', master.text)
            self.assertIn('SUBTITLES="subs"', master.text)
            self.assertIn('CODECS="avc1.640028,mp4a.40.2"', master.text)
            self.assertNotIn("TYPE=SUBTITLES", (await tv.get(stream)).text)
            self.assertEqual(
                (await tv.get(f"{stream}?subtitle=424242")).status_code, 404
            )
            base = stream.rsplit("/", 1)[0]
            video = await tv.get(f"{base}/video.m3u8")
            self.assertIn("0.ts", video.text)
            self.assertIn("#EXT-X-ENDLIST", video.text)
            segment = await tv.get(f"{base}/0.ts")
            self.assertEqual(segment.status_code, 200, segment.text[:200])
            path = self.root / "cast-0.ts"
            path.write_bytes(segment.content)
            started = float(
                (
                    await run_media(
                        "ffprobe", "-v", "error", "-show_entries", "format=start_time",
                        "-of", "csv=p=0", path,
                    )
                ).decode()
            )
            # Subtitles map cue time 0 to 1.4 s on the stream clock; the video
            # must start there too, or every caption would be early or late.
            self.assertAlmostEqual(started, 126000 / 90000, delta=0.15)
            playlist = await tv.get(f'{base}/subs/{caption["index"]}.m3u8')
            self.assertIn(f'{caption["index"]}.vtt', playlist.text)
            vtt = (await tv.get(f'{base}/subs/{caption["index"]}.vtt')).text
            self.assertTrue(
                vtt.startswith("WEBVTT\nX-TIMESTAMP-MAP=MPEGTS:126000,LOCAL:00:00:00.000\n"),
                vtt[:120],
            )
            self.assertIn("A second caption.", vtt)
            await self.client.delete(f'/api/v1/playback/{session["id"]}')
            self.assertEqual((await tv.get(f"{base}/1.ts")).status_code, 404)

    async def test_changed_file_cannot_start_or_resume_as_verified(self):
        session = await self.start()
        self.source.write_bytes(b"replacement")
        self.assertEqual(
            (
                await self.client.post(
                    "/api/v1/playback", json={"asset_id": self.asset}
                )
            ).status_code,
            409,
        )
        self.assertEqual((await self.client.get(session["url"])).status_code, 409)

    async def test_logs_record_playback_failure_and_recovery_without_exposing_paths(
        self,
    ):
        from unittest.mock import patch, AsyncMock
        from backend.agents.node_executor import NodeError
        from backend.agents.operations import install_operations

        install_operations(self.app, self.storage)
        with patch.object(
            self.nodes,
            "execute",
            new=AsyncMock(side_effect=NodeError("private/path?token=secret")),
        ):
            response = await self.client.post(
                "/api/v1/playback", json={"asset_id": self.asset}
            )
            self.assertEqual(response.status_code, 409)
        failed = (await self.client.get("/api/v1/logs?category=playback")).json()
        self.assertEqual(failed["total"], 1)
        self.assertEqual(failed["entries"][0]["severity"], "error")
        self.assertNotIn("token=secret", str(failed))
        await self.start()
        recovered = (await self.client.get("/api/v1/logs?category=playback")).json()
        self.assertEqual(recovered["total"], 2)
        self.assertEqual(recovered["entries"][0]["severity"], "success")
        await self.start()
        self.assertEqual(
            (await self.client.get("/api/v1/logs?category=playback")).json()["total"], 2
        )


    async def make_mkv(self):
        """The fixture as downloads usually come: MKV, AC-3 sound first, 2 s keyframes."""
        mkv = self.library / "fixture.mkv"
        await run_media(
            "ffmpeg", "-v", "error", "-i", self.source,
            "-map", "0:v", "-map", "0:a:0", "-map", "0:a:1", "-map", "0:s",
            "-c:v", "libx264", "-preset", "ultrafast", "-g", "48",
            "-c:a:0", "ac3", "-c:a:1", "aac", "-c:s", "srt", "-y", mkv,
        )
        facts = await probe_file(mkv)
        return mkv, facts, self.catalogue.save_asset(
            "movie", "local", "library", "fixture.mkv", facts
        )

    async def joined(self, name, *parts):
        path = self.root / name
        path.write_bytes(b"".join(parts))
        return path

    async def first_keyframe(self, path):
        packets = (
            await run_media(
                "ffprobe", "-select_streams", "v", "-show_entries", "packet=pts_time,flags",
                "-of", "csv=p=0", path,
            )
        ).decode().splitlines()
        return float(next(p for p in packets if "K" in p).split(",")[0])

    async def test_a_browser_that_decodes_the_video_gets_it_copied_not_converted(self):
        mkv, facts, asset = await self.make_mkv()
        response = await self.client.post(
            "/api/v1/playback", json={"asset_id": asset, "position": 9}
        )
        session = response.json()
        self.assertEqual(session["mode"], "copy", response.text)
        playlist = (await self.client.get(session["url"])).text
        self.assertIn('#EXT-X-MAP:URI="init.mp4"', playlist)
        lengths = [
            float(line[8:].rstrip(","))
            for line in playlist.splitlines()
            if line.startswith("#EXTINF:")
        ]
        # One piece per keyframe 2 s apart, together the whole video.
        self.assertEqual(len(lengths), 12)
        self.assertAlmostEqual(sum(lengths), facts["duration"], delta=0.05)
        prefix = session["url"].rsplit("/", 1)[0]
        init = await self.client.get(f"{prefix}/init.mp4")
        self.assertEqual(init.status_code, 200, init.text[:200])
        pieces = {}
        for index in (4, 0, 1):
            piece = await self.client.get(f"{prefix}/{index}.m4s")
            self.assertEqual(piece.status_code, 200, piece.text[:200])
            pieces[index] = piece.content
        opening = await probe_file(
            await self.joined("opening.mp4", init.content, pieces[0], pieces[1])
        )
        self.assertEqual(opening["video_codec"], "h264")
        self.assertEqual(opening["width"], facts["width"])
        self.assertEqual([t["codec"] for t in opening["audio_tracks"]], ["aac"])
        # Two 2-second pieces, on the file's clock 10 s on (see below).
        self.assertAlmostEqual(opening["duration"] - 10, 4, delta=0.25)
        # Pieces keep the file's own clock (10 s on), from whichever start.
        later = await self.joined("later.mp4", init.content, pieces[4])
        self.assertAlmostEqual(await self.first_keyframe(later), 8 + 10, delta=0.01)
        # Safari and a TV play the same copied stream; the subtitle stream
        # for a TV is still the converted one.
        async with self.tv() as tv:
            cast = session["cast"]
            self.assertTrue(cast["url"].endswith("/hls/video.m3u8"))
            self.assertIn("init.mp4", (await tv.get(cast["url"])).text)
            base = cast["url"].rsplit("/", 1)[0]
            self.assertEqual((await tv.get(f"{base}/2.m4s")).status_code, 200)
            self.assertIn("converted.m3u8", (await tv.get(cast["stream"])).text)
            self.assertIn("0.ts", (await tv.get(f"{base}/converted.m3u8")).text)
            # Google Cast is told the codecs before it fetches a piece.
            self.assertEqual(cast["tv"]["segments"], "fmp4")
            named = (await tv.get(cast["tv"]["url"])).text
            self.assertIn('CODECS="avc1.640028,mp4a.40.2"', named)
            self.assertEqual(named.splitlines()[-1], "video.m3u8")
        await self.client.delete(f'/api/v1/playback/{session["id"]}')
        self.assertEqual((await self.client.get(f"{prefix}/2.m4s")).status_code, 404)

    async def test_browser_ready_copy_plays_directly_and_the_library_file_is_kept(self):
        from backend.agents.playable import PlayableCopies

        mkv, facts, asset = await self.make_mkv()
        copies = PlayableCopies(self.accounts, self.nodes)
        # The MP4 fixture already plays as it is; only the MKV needs a copy.
        self.assertEqual([p[0] for p in copies.pending()], [asset])
        await copies.run_pending()
        self.assertEqual(copies.pending(), [])
        record = self.catalogue.asset(self.owner, asset)["playable"]
        made = self.nodes.local().path("cache", record["path"])
        copy = await probe_file(made)
        self.assertIn("mp4", copy["format"])
        self.assertEqual(copy["video_codec"], "h264")
        # Levelled AAC stereo first, made from the AC-3; every soundtrack still there.
        self.assertEqual([t["codec"] for t in copy["audio_tracks"]], ["aac", "ac3", "aac"])
        self.assertTrue(copy["audio_tracks"][0]["default"])
        self.assertAlmostEqual(await self.loudness_of(made), -16, delta=2)
        self.assertEqual(record["loudness"], LOUDNESS)
        # No subtitles of its own: Sparrow sends them, as chosen.
        self.assertEqual(copy["subtitle_tracks"], [])
        head = made.read_bytes()[: 1024 * 1024]
        self.assertLess(head.find(b"moov"), head.find(b"mdat"))  # +faststart
        self.assertEqual((await probe_file(mkv))["version"], facts["version"])
        session = await self.start(asset_id=asset)
        self.assertEqual(session["mode"], "direct")
        media = await self.client.get(session["url"], headers={"Range": "bytes=0-99"})
        self.assertEqual(media.status_code, 206)
        self.assertEqual(media.content, made.read_bytes()[:100])
        # The other soundtrack is the library file's, copied live.
        other = await self.start(asset_id=asset, audio_index=facts["audio_tracks"][1]["index"])
        self.assertEqual(other["mode"], "copy")


    async def test_subtitles_are_read_out_with_the_copy_and_kept_before_any_play(self):
        # "You Can See Everything" buffered while every play read its 13 GB
        # file for a subtitle track. They are read out when the file lands.
        from backend.agents.playable import PlayableCopies

        mkv, facts, asset = await self.make_mkv()
        index = facts["subtitle_tracks"][0]["index"]
        embedded = self.app.state.embedded_subtitles
        queued = lambda: [i[0] for items in embedded.pending()[0].values() for i in items]
        # Its copy is coming and reads them out in that pass; the MP4 fixture
        # (no copy needed) is read out on its own.
        self.assertEqual(queued(), [self.asset])
        await PlayableCopies(self.accounts, self.nodes).run_quick()
        record = self.catalogue.asset(self.owner, asset)["playable"]
        kept = record["subtitles"][str(index)]
        self.assertEqual(kept["format"], "vtt")
        self.assertIn("A second caption.", self.nodes.local().path("cache", kept["path"]).read_text())
        self.assertEqual((await probe_file(self.nodes.local().path("cache", record["path"])))["subtitle_tracks"], [])
        real = self.nodes.execute
        calls = []

        async def watch(node_id, kind, args, timeout=30, **extra):
            calls.append((kind, args.get("path"), args.get("indexes")))
            return await real(node_id, kind, args, timeout=timeout, **extra)

        with patch.object(self.nodes, "execute", side_effect=watch):
            await embedded.index_pending()
        self.assertIn(("read", kept["path"], None), calls)
        self.assertIn(("subtitle_extract", "fixture.mp4", None), calls)  # Its one track.
        self.assertNotIn("fixture.mkv", [c[1] for c in calls])
        self.assertEqual(queued(), [])
        # Play: served what was kept, without touching the computer.
        session = await self.start(asset_id=asset)
        with patch.object(self.nodes, "execute", AsyncMock(side_effect=AssertionError("read at play"))):
            caption = await self.client.get(session["subtitles"][0]["url"])
        self.assertEqual(caption.status_code, 200, caption.text)
        self.assertIn("A second caption.", caption.text)
        # Removing the copy removes what was read out with it.
        await self.nodes.execute("local", "playable_remove", {"root_id": "cache", "path": record["path"]})
        self.assertFalse((Path(self.nodes.local().cache_root) / kept["path"]).exists())

    async def test_video_a_browser_cant_decode_plays_from_a_stored_h264_copy(self):
        # Moneyball (AV1) on an iPhone was converted live at every play. Video
        # some browsers can't decode gets an H.264 copy, made once.
        from backend.agents.playable import PlayableCopies

        mkv = self.library / "older.mkv"
        await run_media(
            "ffmpeg", "-v", "error", "-i", self.source,
            "-map", "0:v", "-map", "0:a:0", "-map", "0:a:1", "-map", "0:s",
            "-c:v", "mpeg4", "-q:v", "5", "-g", "48",
            "-c:a:0", "ac3", "-c:a:1", "aac", "-c:s", "srt", "-y", mkv,
        )
        facts = await probe_file(mkv)
        asset = self.catalogue.save_asset("movie", "local", "library", "older.mkv", facts)
        # Until the copy is made, it converts live.
        self.assertEqual((await self.start(asset_id=asset))["form"], "hls")
        # HEVC plays on most phones already: AV1 and older video go first.
        hevc = dict(facts, video_codec="hevc")
        later = self.catalogue.save_asset("movie", "local", "library", "fixture.mp4", hevc)
        copies = PlayableCopies(self.accounts, self.nodes)
        self.assertEqual(
            [p[0] for p in sorted(copies.pending("universal"), key=lambda i: i[4]["video_codec"] == "hevc")],
            [asset, later],
        )
        made_order = []
        real = copies.make_universal

        async def noted(*item):
            made_order.append(item[0])
            if item[0] == asset:
                await real(*item)

        copies.make_universal = noted
        await copies.run_pending()
        self.assertEqual(made_order, [asset, later])
        copies.make_universal = real
        # (The relabelled MP4 is a stand-in: it is no HEVC file to encode.)
        self.catalogue.save_asset("movie", "local", "library", "fixture.mp4", self.facts)
        self.assertEqual(copies.pending("universal"), [])
        record = self.catalogue.asset(self.owner, asset)["universal"]
        made = self.nodes.local().path("cache", record["path"])
        copy = await probe_file(made)
        self.assertEqual(copy["video_codec"], "h264")
        self.assertEqual(await self.audio_of(made), [("aac", "LC", 2), ("aac", "LC", 2)])
        # At streaming loudness. No subtitles of its own: a TV playing the
        # copy showed one the viewer had turned off.
        self.assertAlmostEqual(await self.loudness_of(made), -16, delta=2)
        self.assertEqual(copy["subtitle_tracks"], [])
        # A copy made with older sound has only its sound made again.
        note = made.with_suffix(".json")
        older = {k: v for k, v in json.loads(note.read_text()).items() if k != "loudness"}
        note.write_text(json.dumps(older))
        copies._save(asset, "universal", older)
        picture = await self.picture_of(made)
        self.assertEqual([p[0] for p in copies.pending("universal")], [asset])
        await copies.run_pending()
        self.assertEqual(copies.pending("universal"), [])
        record = self.catalogue.asset(self.owner, asset)["universal"]
        self.assertEqual(record["loudness"], LOUDNESS)
        self.assertIn("resounded", record)
        self.assertEqual(await self.picture_of(made), picture)
        self.assertAlmostEqual(await self.loudness_of(made), -16, delta=2)
        self.assertEqual(await self.audio_of(made), [("aac", "LC", 2), ("aac", "LC", 2)])
        head = made.read_bytes()[: 1024 * 1024]
        self.assertLess(head.find(b"moov"), head.find(b"mdat"))  # +faststart
        self.assertEqual((await probe_file(mkv))["version"], facts["version"])
        # Its first soundtrack plays the copy as it is.
        session = await self.start(asset_id=asset)
        self.assertEqual((session["mode"], session["form"]), ("direct", "h264"))
        media = await self.client.get(session["url"], headers={"Range": "bytes=0-99"})
        self.assertEqual(media.content, made.read_bytes()[:100])
        # The other is copied into a stream from it: still no live encode.
        second = facts["audio_tracks"][1]["index"]
        other = await self.start(asset_id=asset, audio_index=second, position=5)
        self.assertEqual((other["mode"], other["form"]), ("copy", "h264"))
        with self.accounts.connect() as db:
            data = json.loads(
                db.execute("SELECT data FROM playback_sessions WHERE id=?", (other["id"],)).fetchone()[0]
            )
        self.assertEqual(data["copy_source"]["path"], record["path"])
        self.assertEqual(data["copy_source"]["audio_index"], 2)  # video, then soundtrack 2
        ready = await self.client.post(f'/api/v1/playback/{other["id"]}/prepare')
        self.assertEqual(ready.status_code, 200, ready.text)
        prefix = other["url"].rsplit("/", 1)[0]
        init = await self.client.get(f"{prefix}/init.mp4")
        piece = await self.client.get(f"{prefix}/2.m4s")
        self.assertEqual(piece.status_code, 200, piece.text[:200])
        joined = await probe_file(await self.joined("stored.mp4", init.content, piece.content))
        self.assertEqual(joined["video_codec"], "h264")
        # A browser that couldn't play the copy gets the live conversion.
        self.assertEqual((await self.start(asset_id=asset, avoid=["h264"]))["form"], "hls")
        # Computers → Playback copies switched off: the copy goes, none is made.
        self.assertEqual(copies.usage()["count"], 1)
        copies.settings = lambda: SimpleNamespace(universal_copies=False)
        await copies.run_pending()
        self.assertFalse(made.exists())
        self.assertNotIn("universal", self.catalogue.asset(self.owner, asset))
        self.assertEqual(copies.pending("universal"), [])
        self.assertEqual(copies.usage(), {"on": False, "count": 0, "size_bytes": 0, "waiting": 0})
        self.assertEqual((await self.start(asset_id=asset))["form"], "hls")

    async def test_opening_a_title_wakes_what_will_play(self):
        real = self.nodes.execute
        calls = []

        async def watch(node_id, kind, args, timeout=30):
            calls.append((kind, args.get("path"), args.get("offset")))
            return await real(node_id, kind, args, timeout=timeout)

        with patch.object(self.nodes, "execute", side_effect=watch):
            first = await self.client.post(
                f"/api/v1/assets/{self.asset}/warm", json={"supported_video": ["h264"]}
            )
            self.assertEqual(first.status_code, 202, first.text)
            self.assertTrue(first.json()["warming"])
            # Then the English track the player will show is read out.
            embedded = self.app.state.embedded_subtitles
            for _ in range(200):
                if any(c[0] == "subtitle_extract" for c in calls) and not embedded.tasks:
                    break
                await asyncio.sleep(0.05)
            # Opened again soon after: already warm.
            again = await self.client.post(f"/api/v1/assets/{self.asset}/warm", json={})
            self.assertFalse(again.json()["warming"])
        self.assertIn(("read", "fixture.mp4", 0), calls)
        self.assertIn(("hls_keyframes", "fixture.mp4", None), calls)
        self.assertIn(("subtitle_extract", "fixture.mp4", None), calls)
        session = await self.start()
        with patch.object(self.nodes, "execute", AsyncMock(side_effect=AssertionError("read again"))):
            caption = await self.client.get(session["subtitles"][0]["url"])
        self.assertIn("A second caption.", caption.text)
        stranger = self.accounts.create_user(
            "guest", "fixture-password-456", "Guest", invitation=self.accounts.invite("viewer", [])
        )
        async with self.browser(stranger) as other:
            hidden = await other.post(f"/api/v1/assets/{self.asset}/warm", json={})
            self.assertEqual(hidden.status_code, 404)

    async def loudness_of(self, path):
        """The first soundtrack's integrated loudness (LUFS)."""
        process = await asyncio.create_subprocess_exec(
            executable("ffmpeg"), "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0",
            "-af", "ebur128", "-f", "null", "-",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        _, report = await process.communicate()
        return float(report.decode().rsplit(" I:", 1)[1].split("LUFS")[0])

    async def picture_of(self, path):
        return await run_media("ffmpeg", "-v", "error", "-i", path, "-map", "0:v", "-c", "copy", "-f", "md5", "-")

    async def audio_of(self, path):
        stream = json.loads(
            await run_media(
                "ffprobe", "-v", "error", "-select_streams", "a",
                "-show_entries", "stream=codec_name,profile,channels", "-of", "json", path,
            )
        )["streams"]
        return [(a["codec_name"], a.get("profile"), a["channels"]) for a in stream]

    async def test_a_soundtrack_switch_is_prepared_before_the_browser_moves_to_it(self):
        # Dark S01E01 on an iPhone: its second soundtrack was 5.1 AAC, copied
        # into the stream as it was; the phone took one piece and stalled.
        mkv = self.library / "surround.mkv"
        await run_media(
            "ffmpeg", "-v", "error", "-i", self.source,
            "-map", "0:v", "-map", "0:a:0", "-map", "0:a:1",
            "-c:v", "libx264", "-preset", "ultrafast", "-g", "48",
            "-c:a:0", "aac", "-c:a:1", "aac", "-ac:a:1", "6", "-y", mkv,
        )
        facts = await probe_file(mkv)
        asset = self.catalogue.save_asset("movie", "local", "library", "surround.mkv", facts)
        second = facts["audio_tracks"][1]["index"]
        first = await self.start(asset_id=asset, position=4)
        session = await self.start(asset_id=asset, audio_index=second, position=9)
        self.assertEqual(session["mode"], "copy")
        status = await self.client.get(f'/api/v1/playback/{session["id"]}/status')
        self.assertEqual(status.json(), {"open": True, "mode": "copy", "served": 0, "error": None})
        ready = await self.client.post(f'/api/v1/playback/{session["id"]}/prepare')
        self.assertEqual(ready.status_code, 200, ready.text)
        folder = self.nodes.local().path("cache", f'hls/{session["id"]}-copy')
        self.assertTrue((folder / "init.mp4").exists())
        self.assertTrue((folder / "000004.mp4").exists())  # 2 s pieces: 9 s is in the fifth
        prefix = session["url"].rsplit("/", 1)[0]
        init = await self.client.get(f"{prefix}/init.mp4")
        piece = await self.client.get(f"{prefix}/4.m4s")
        self.assertEqual(piece.status_code, 200, piece.text[:200])
        # Stereo AAC-LC, whatever the file carries: it plays everywhere.
        joined = await self.joined("switched.mp4", init.content, piece.content)
        self.assertEqual(await self.audio_of(joined), [("aac", "LC", 2)])
        status = (await self.client.get(f'/api/v1/playback/{session["id"]}/status')).json()
        self.assertEqual((status["served"], status["error"]), (2, None))
        # The stream it replaces closes after the hand-over, and says so.
        await self.client.delete(f'/api/v1/playback/{first["id"]}')
        ended = (await self.client.get(f'/api/v1/playback/{first["id"]}/status')).json()
        self.assertFalse(ended["open"])
        stranger = self.accounts.create_user(
            "guest", "fixture-password-456", "Guest", invitation=self.accounts.invite("viewer", [])
        )
        async with self.browser(stranger) as other:
            hidden = await other.get(f'/api/v1/playback/{session["id"]}/status')
            self.assertEqual(hidden.status_code, 404)

    async def test_a_stream_that_cannot_be_prepared_says_why_before_any_switch(self):
        mkv, facts, asset = await self.make_mkv()
        session = await self.start(asset_id=asset, position=3)
        self.assertEqual(session["mode"], "copy")
        real = self.nodes.execute

        async def busy(node_id, kind, args, timeout=30):
            if kind == "hls_segment":
                raise NodeError("This computer is already converting two other videos.")
            return await real(node_id, kind, args, timeout=timeout)

        with patch.object(self.nodes, "execute", side_effect=busy):
            refused = await self.client.post(f'/api/v1/playback/{session["id"]}/prepare')
        self.assertEqual(refused.status_code, 503)
        self.assertIn("converting two other videos", refused.json()["detail"])
        status = (await self.client.get(f'/api/v1/playback/{session["id"]}/status')).json()
        self.assertIn("converting two other videos", status["error"])

    async def test_forms_a_browser_failed_to_play_are_skipped(self):
        mkv, facts, asset = await self.make_mkv()
        self.assertEqual((await self.start(asset_id=asset))["mode"], "copy")
        converted = await self.start(asset_id=asset, avoid=["copy"])
        self.assertEqual(converted["mode"], "hls")
        # The MP4 fixture plays directly, unless this browser couldn't.
        self.assertEqual((await self.start())["mode"], "direct")
        self.assertEqual((await self.start(avoid=["direct"]))["mode"], "copy")
        self.assertEqual((await self.start(avoid=["direct", "copy"]))["mode"], "hls")
        refused = await self.client.post(
            "/api/v1/playback", json={"asset_id": self.asset, "avoid": ["hls"]}
        )
        self.assertEqual(refused.status_code, 422)


class StreamTests(unittest.IsolatedAsyncioTestCase):
    def test_copied_streams_never_run_out_of_room_for_a_switch(self):
        from backend.agents.hls_cache import HLSCache

        running = SimpleNamespace(returncode=None)
        with tempfile.TemporaryDirectory() as temp:
            cache = HLSCache(temp)
            folder = Path(temp)
            cache.jobs = {f"c{i}": {"process": running, "pipe": True} for i in range(3)}
            cache._room(folder)  # three copies: a conversion still fits
            cache.jobs |= {f"v{i}": {"process": running} for i in range(2)}
            with self.assertRaisesRegex(NodeError, "converting two other videos"):
                cache._room(folder)
            cache._room(folder, converting=False)  # but a copy does
            cache.jobs |= {f"d{i}": {"process": running, "pipe": True} for i in range(3)}
            with self.assertRaisesRegex(NodeError, "eight playback streams"):
                cache._room(folder, converting=False)

    def test_piece_plans(self):
        from backend.agents.hls_cache import convert_plan, copy_plan

        self.assertEqual(convert_plan(13), [0, 2, 4, 6, 12])
        self.assertEqual(convert_plan(13, 1), [0, 6, 12])
        self.assertEqual(convert_plan(3), [0, 2])
        second = 1_000_000
        keys = [0, 1 * second, 2.5 * second, 3 * second, 5 * second, 5.5 * second]
        self.assertEqual(copy_plan(keys), [0, 2, 4])

    async def test_undecodable_video_fails_in_seconds_not_after_ninety(self):
        if not executable("ffmpeg") or not executable("ffprobe"):
            self.skipTest("Packaged media tools required")
        from backend.agents.hls_cache import HLSCache
        from backend.agents.node_executor import NodeError
        from backend.agents.media_state import file_version
        import time

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = await make_video(root, seconds=4)
            # A decoder that can't read a frame logs an error for each one.
            broken = root / "ffmpeg"
            broken.write_text(
                "#!/bin/sh\nwhile true; do echo 'Error while decoding stream #0:0: "
                "Function not implemented' >&2; sleep 0.002; done\n"
            )
            broken.chmod(0o755)
            cache = HLSCache(root / "cache")
            started = time.monotonic()
            with patch("backend.agents.hls_cache.executable", return_value=str(broken)):
                with self.assertRaises(NodeError) as caught:
                    await cache.segment(
                        source,
                        {"session_id": "c" * 32, "index": 0, "version": file_version(source),
                         "audio_index": None, "plan": 2},
                    )
            self.assertLess(time.monotonic() - started, 20)
            self.assertIn("Function not implemented", str(caught.exception))
            self.assertEqual(cache.jobs, {})


class RangeTests(unittest.TestCase):
    def test_range_boundaries(self):
        self.assertEqual(byte_range("bytes=8-100", 10), (8, 9, True))
        self.assertEqual(byte_range("bytes=-100", 10), (0, 9, True))
        for header in (
            "bytes=-0",
            "bytes=11-",
            "bytes=6-5",
            "bytes=1-2,4-5",
            "bytes=-",
            "bytes=abc",
        ):
            with self.subTest(header=header), self.assertRaises(ValueError):
                byte_range(header, 10)

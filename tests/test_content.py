"""Removing what is stored for a title: it stays saved, as not stored."""

import tempfile
import unittest
from pathlib import Path

import httpx
from fastapi import FastAPI

from backend.agents.account_api import COOKIE, install_accounts
from backend.agents.catalogue import Catalogue
from backend.agents.content import install_content
from backend.agents.node_executor import executable, probe_file, run_media
from backend.agents.nodes import Nodes
from backend.agents.playable import PlayableCopies
from backend.agents.recommendations import Recommendations
from backend.models import LibraryItem, MediaType, SparrowConfig
from backend.storage import Storage


async def clip(path, seconds=4):
    path.parent.mkdir(parents=True, exist_ok=True)
    await run_media(
        "ffmpeg", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=s=320x240:r=24:d={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=440:d={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "ac3", "-y", path,
    )
    return await probe_file(path)


class ContentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if not executable("ffmpeg") or not executable("ffprobe"):
            self.skipTest("Packaged media tools required")
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.library = root / "library"
        self.library.mkdir()
        self.storage = Storage(str(root / "server"))
        await self.storage.load_all()
        await self.storage.save_config(
            SparrowConfig(library_dir=str(self.library), staging_dir=str(root / "incoming"))
        )
        self.app = FastAPI()
        self.accounts = install_accounts(self.app, self.storage, lambda: None)
        self.owner = self.accounts.create_user("owner", "fixture-password-123", "Owner", bootstrap=True)
        self.nodes = Nodes(self.storage, lambda: None)
        self.catalogue = Catalogue(self.storage, self.nodes)
        self.events = []

        async def broadcast(event):
            self.events.append(event)

        install_content(self.app, self.storage, self.accounts, self.nodes, self.catalogue, broadcast)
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
        self.temp.cleanup()

    async def film(self):
        folder = self.library / "Fixture (2000)"
        video = folder / "Fixture (2000).mkv"
        facts = await clip(video)
        (folder / "Fixture (2000).en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHello.\n")
        await self.storage.add_library_item(
            LibraryItem(id="movie-603", title="Fixture", media_type=MediaType.MOVIE,
                        path=str(video), tmdb_id=603, year=2000, size_bytes=facts["size_bytes"])
        )
        asset = self.catalogue.save_asset("movie-603", "local", "library", "Fixture (2000)/Fixture (2000).mkv", facts)
        return folder, video, asset

    def saved(self, user=None):
        return Recommendations(self.accounts, self.storage, lambda: None).saved(user or self.owner)

    async def test_removing_a_film_keeps_it_saved_as_not_stored(self):
        folder, video, asset = await self.film()
        copies = PlayableCopies(self.accounts, self.nodes)
        await copies.run_quick()  # A browser-ready copy made from it.
        record = self.catalogue.asset(self.owner, asset)["playable"]
        copy = self.nodes.local().path("cache", record["path"])
        self.assertTrue(copy.is_file())
        listed = self.saved()["titles"]
        self.assertEqual([(t["key"], t["content"], t["verdict"]) for t in listed], [("movie:603", "stored", None)])
        # Only an administrator removes files.
        viewer = self.accounts.create_user(
            "guest", "fixture-password-456", "Guest", invitation=self.accounts.invite("requester", None)
        )
        async with self.browser(viewer) as other:
            refused = await other.post("/api/v1/items/movie-603/remove-files", json={})
            self.assertEqual(refused.status_code, 403)
        self.assertTrue(video.is_file())
        removed = await self.client.post("/api/v1/items/movie-603/remove-files", json={})
        self.assertEqual(removed.status_code, 200, removed.text)
        self.assertEqual(removed.json()["removed"], 1)
        self.assertGreater(removed.json()["freed_bytes"], 0)
        # The file, its subtitle file, the folder they leave empty and the copy go.
        self.assertFalse(video.exists())
        self.assertFalse(folder.exists())
        self.assertTrue(self.library.is_dir())
        self.assertFalse(copy.exists())
        self.assertIsNone(self.catalogue.asset(self.owner, asset))
        # It leaves the collection, and stays saved: not stored.
        self.assertIsNone(self.storage.get_library_item("movie-603"))
        self.assertEqual(self.events[-1], {"type": "library_removed", "data": {"id": "movie-603"}})
        listed = self.saved()
        self.assertEqual([(t["key"], t["content"], t["title"]) for t in listed["titles"]],
                         [("movie:603", "not_stored", "Fixture")])
        self.assertEqual(listed["contents"], {"not_stored": 1})
        self.assertIn("movie:603", self.app.state.kept.all(self.owner))
        # Taken off the list, it's gone.
        off = await self.client.delete("/api/v1/kept/movie/603")
        self.assertEqual(off.status_code, 200)
        self.assertEqual(self.saved()["titles"], [])

    async def test_a_file_that_changed_since_it_was_checked_is_kept(self):
        folder, video, asset = await self.film()
        with video.open("ab") as handle:
            handle.write(b"\0" * 16)
        refused = await self.client.post("/api/v1/items/movie-603/remove-files", json={})
        self.assertEqual(refused.status_code, 409)
        self.assertIn("changed", refused.json()["detail"])
        self.assertTrue(video.is_file())
        self.assertIsNotNone(self.storage.get_library_item("movie-603"))

    async def test_one_season_goes_and_can_be_requested_again(self):
        show = self.library / "Show (2020)"
        facts = {}
        for season in (1, 2):
            facts[season] = await clip(show / f"Season 0{season}" / f"Show - S0{season}E01.mkv")
        await self.storage.add_library_item(
            LibraryItem(
                id="tv-42", title="Show", media_type=MediaType.TV, path=str(show), tmdb_id=42,
                episodes={"1": {"1": {"verified": True}}, "2": {"1": {"verified": True}}},
            )
        )
        for season in (1, 2):
            self.catalogue.save_asset(
                "tv-42", "local", "library", f"Show (2020)/Season 0{season}/Show - S0{season}E01.mkv",
                facts[season], season=season, episode=1,
            )
        first = await self.client.post("/api/v1/items/tv-42/remove-files", json={"season": 1})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual((first.json()["removed"], first.json()["stored"]), (1, 1))
        self.assertFalse((show / "Season 01").exists())
        self.assertTrue((show / "Season 02" / "Show - S02E01.mkv").is_file())
        item = self.storage.get_library_item("tv-42")
        # The request agent no longer counts season 1 as stored.
        self.assertEqual(item.episodes, {"2": {"1": {"verified": True}}})
        self.assertEqual(item.size_bytes, facts[2]["size_bytes"])
        self.assertEqual(self.saved()["titles"][0]["content"], "stored")
        missing = await self.client.post("/api/v1/items/tv-42/remove-files", json={"season": 1})
        self.assertEqual(missing.status_code, 404)
        rest = await self.client.post("/api/v1/items/tv-42/remove-files", json={})
        self.assertEqual(rest.status_code, 200, rest.text)
        self.assertFalse(show.exists())
        self.assertIsNone(self.storage.get_library_item("tv-42"))
        self.assertEqual(self.saved()["titles"][0]["content"], "not_stored")


if __name__ == "__main__":
    unittest.main()

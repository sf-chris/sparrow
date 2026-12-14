"""Swapping a stored film for a smaller copy (swaps.py), end to end on a
storage computer: asked for, fetched under a size limit, published beside the
stored copy, recorded, then the stored copy goes and everyone's place follows."""

import json
import time
import unittest
from pathlib import Path

import httpx
from fastapi import FastAPI

from backend.agents.account_api import COOKIE, install_accounts
from backend.agents.models import AgentKind, AgentSession, JobStatus
from backend.agents.node_executor import run_media
from backend.agents.runtime import ToolCtx, ToolError
from backend.agents.swaps import Swaps, install_swaps
from backend.models import LibraryItem, MediaType
from tests import test_node_acquisition as acquisition

STORED = "Fixture (2019)/Fixture (2019).mkv"


async def encode(path, crf, seconds=24):
    path.parent.mkdir(parents=True, exist_ok=True)
    await run_media(
        "ffmpeg", "-v", "error",
        "-f", "lavfi", "-i", f"testsrc2=s=320x240:r=24:d={seconds}",
        "-f", "lavfi", "-i", f"sine=frequency=440:d={seconds}",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", str(crf),
        "-c:a", "aac", "-metadata:s:a:0", "language=eng", "-y", path,
    )
    return path


class SwapTests(unittest.IsolatedAsyncioTestCase):
    # A storage computer that downloads, as the request tests use.
    asyncSetUp = acquisition.NodeAcquisitionTests.asyncSetUp
    asyncTearDown = acquisition.NodeAcquisitionTests.asyncTearDown
    call = acquisition.NodeAcquisitionTests.call

    async def stored(self):
        """A large copy already in the library, recorded like any other."""
        await encode(self.library / STORED, 0)
        facts = await self.nodes.execute(self.node_id, "probe", {"root_id": "library", "path": STORED})
        item = LibraryItem(
            id="movie-42", title="Fixture", media_type=MediaType.MOVIE, path=STORED, tmdb_id=42, year=2019,
            size_bytes=facts["size_bytes"], metadata={"library_id": self.node_id},
        )
        await self.storage.add_library_item(item)
        asset = self.catalogue.save_asset(item.id, self.node_id, "library", STORED, facts)
        self.job.status = JobStatus.COMPLETE  # The request that stored it.
        self.service.store.save_job(self.job)
        self.swaps = Swaps(self.service.accounts, self.nodes, self.storage, self.catalogue, lambda: self.service)
        self.swaps.attach(self.service)
        return item, asset, facts

    async def land(self, job, crf):
        """The Fetch Agent's copy arrives in this request's staging folder."""
        session = AgentSession(job_id=job.id, job_revision=job.revision, user_id=self.owner["id"])
        self.service.store.save_session(session)
        added = await self.call("client_add", {"info_hash": "a" * 40, "name": "Fixture.2019.small"},
                                ToolCtx(session, self.service.runtime))
        dl = self.storage.get_download(added["download_id"])
        await encode(self.staging / dl.id / "small.mp4", crf)
        self.client_state["a" * 40]["progress"] = 1
        await self.service.reconcile_transfers()
        media = AgentSession(agent=AgentKind.MEDIA, job_id=job.id, download_id=dl.id, job_revision=job.revision)
        self.service.store.save_session(media)
        return dl, session, ToolCtx(media, self.service.runtime)

    def watch(self, asset, position, updated, session_created=None):
        with self.service.accounts.connect() as db:
            db.execute("INSERT OR REPLACE INTO watch_state VALUES (?, ?, ?, ?, 0, ?, 's1', 3)",
                       (self.owner["id"], asset, position, 24.0, updated))
            if session_created is not None:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS playback_sessions(id TEXT PRIMARY KEY, user_id TEXT NOT NULL,"
                    " asset_id TEXT NOT NULL, data TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,"
                    " closed INTEGER NOT NULL DEFAULT 0)"
                )
                db.execute("INSERT OR REPLACE INTO playback_sessions VALUES ('s1', ?, ?, '{}', ?, ?, 0)",
                           (self.owner["id"], asset, session_created, time.time() + 3600))

    def row(self):
        with self.service.accounts.connect() as db:
            row = db.execute("SELECT * FROM copy_swaps").fetchone()
        return row["state"], json.loads(row["data"])

    async def test_a_smaller_copy_replaces_the_stored_one_and_keeps_the_place(self):
        item, old, facts = await self.stored()
        started = await self.swaps.start(self.owner, item, release="Fixture.2019.small")
        job = self.service.store.get_job(started["job_id"])
        self.assertEqual(job.origin, "upgrade")
        self.assertEqual(job.node_id, self.node_id)
        values = job.preferences["values"]
        self.assertTrue(values["prefer_smaller_files"])
        self.assertLess(values["max_file_size_gb"] * 1e9, facts["size_bytes"])
        self.assertEqual(job.preferences["replacing"]["paths"], [STORED])
        self.assertEqual(job.preferences["replacing"]["release"], "Fixture.2019.small")
        # Asking is the request for a film found on disk; its own settings, not this swap's limit.
        authority = [r for r in self.service.curation.rows(self.owner["id"]) if r["tmdb_id"] == 42]
        self.assertEqual(len(authority), 1)
        self.assertFalse(authority[0]["data"]["preferences"]["values"]["max_file_size_gb"])
        # Asking twice while one is on its way is refused.
        with self.assertRaises(Exception):
            await self.swaps.start(self.owner, item)
        # The stored copy doesn't satisfy the request: only a smaller one completes it.
        session = AgentSession(job_id=job.id, job_revision=job.revision, user_id=self.owner["id"])
        self.service.store.save_session(session)
        with self.assertRaisesRegex(ToolError, "Completion refused"):
            await self.call("job_close", {"outcome": "complete"}, ToolCtx(session, self.service.runtime))
        # Both agents are told what this replaces.
        from backend.agents import prompts
        self.assertIn("Replacing a stored copy", prompts.fetch_system(session, job, ""))
        self.assertIn("Fixture.2019.small", prompts.fetch_system(session, job, ""))
        self.assertIn("library/" + STORED, prompts.media_system(session, job, "x", "s", "l"))

        self.watch(old, 12.0, time.time() - 3600)
        dl, session, ctx = await self.land(job, 40)
        swapped = await self.call(
            "upgrade_swap",
            {"old_path": "library/" + STORED, "new_path": f"staging/{dl.id}/small.mp4",
             "new_name": "Fixture (2019) - 240p.mp4"},
            ctx, True,
        )
        recorded = await self.call(
            "inventory_write", {"tmdb_id": 42, "path": swapped["path"], "verified": True}, ctx, True
        )
        self.assertIn("stored_copy", recorded)
        self.assertEqual(self.row()[0], "retiring")
        await self.call("job_close", {"outcome": "complete"}, ToolCtx(session, self.service.runtime))

        await self.swaps.run_pending()
        state, data = self.row()
        self.assertEqual(state, "done", data)
        # The stored copy, and only it, is gone; the new one stays.
        self.assertFalse((self.library / STORED).exists())
        self.assertTrue((self.library / "Fixture (2019)/Fixture (2019) - 240p.mp4").is_file())
        self.assertIsNone(self.catalogue.asset(None, old))
        new = self.catalogue.asset(self.owner, recorded["asset_id"])
        self.assertEqual(new["state"], "ready")
        # The place carried over.
        self.assertAlmostEqual(new["watch"]["position"], 12.0, delta=0.5)
        self.assertGreater(data["freed_bytes"], 0)
        self.assertEqual(self.storage.get_library_item(item.id).size_bytes, new["facts"]["size_bytes"])

    async def test_the_stored_copy_waits_while_someone_is_watching_it(self):
        item, old, _ = await self.stored()
        started = await self.swaps.start(self.owner, item)
        job = self.service.store.get_job(started["job_id"])
        dl, _, ctx = await self.land(job, 40)
        await self.call("fs_move", {"src": f"staging/{dl.id}/small.mp4",
                                     "dst": "library/Fixture (2019)/Fixture (2019) - 240p.mp4"}, ctx, True)
        recorded = await self.call(
            "inventory_write", {"tmdb_id": 42, "path": "library/Fixture (2019)/Fixture (2019) - 240p.mp4",
                                "verified": True}, ctx, True)
        self.watch(old, 5.0, time.time() - 60, session_created=time.time() - 7200)
        await self.swaps.run_pending()
        self.assertEqual(self.row()[0], "retiring")
        self.assertTrue((self.library / STORED).is_file())
        # Paused long enough ago: it goes, and the open stream ends.
        self.watch(old, 5.0, time.time() - 3600, session_created=time.time() - 7200)
        await self.swaps.run_pending()
        self.assertEqual(self.row()[0], "done")
        self.assertFalse((self.library / STORED).exists())
        with self.service.accounts.connect() as db:
            self.assertEqual(db.execute("SELECT closed FROM playback_sessions WHERE id='s1'").fetchone()[0], 1)
        self.assertAlmostEqual(self.catalogue.asset(self.owner, recorded["asset_id"])["watch"]["position"],
                               5.0, delta=0.5)

    async def test_a_copy_that_is_not_smaller_is_refused_and_the_stored_one_kept(self):
        item, old, facts = await self.stored()
        started = await self.swaps.start(self.owner, item)
        job = self.service.store.get_job(started["job_id"])
        dl, _, ctx = await self.land(job, 0)  # As large as the stored copy.
        with self.assertRaisesRegex(ToolError, "smaller at the same picture quality"):
            await self.call(
                "upgrade_swap",
                {"old_path": "library/" + STORED, "new_path": f"staging/{dl.id}/small.mp4",
                 "new_name": "Fixture (2019) - 240p.mp4"},
                ctx, True,
            )
        await self.call("fs_move", {"src": f"staging/{dl.id}/small.mp4",
                                     "dst": "library/Fixture (2019)/Fixture (2019) - 240p.mp4"}, ctx, True)
        with self.assertRaisesRegex(ToolError, "does not meet the request"):
            await self.call("inventory_write", {"tmdb_id": 42, "verified": True,
                                                "path": "library/Fixture (2019)/Fixture (2019) - 240p.mp4"}, ctx, True)
        self.assertEqual(self.row()[0], "fetching")
        # A recorded copy that isn't smaller never removes the stored one.
        twin = "Fixture (2019)/Fixture (2019) - twin.mkv"
        (self.library / twin).write_bytes((self.library / STORED).read_bytes())
        same = await self.nodes.execute(self.node_id, "probe", {"root_id": "library", "path": twin})
        self.swaps.arrived(job, self.catalogue.save_asset(item.id, self.node_id, "library", twin, same))
        await self.swaps.run_pending()
        self.assertEqual(self.row()[0], "kept")
        self.assertTrue((self.library / STORED).is_file())
        self.assertIsNotNone(self.catalogue.asset(None, old))

    async def test_a_request_that_ends_without_a_copy_keeps_the_stored_one(self):
        item, old, _ = await self.stored()
        started = await self.swaps.start(self.owner, item)
        job = self.service.store.get_job(started["job_id"])
        job.status = JobStatus.ABANDONED
        self.service.store.save_job(job)
        await self.swaps.run_pending()
        self.assertEqual(self.row()[0], "ended")
        self.assertTrue((self.library / STORED).is_file())

    async def test_only_an_administrator_asks_and_only_for_films(self):
        item, _, _ = await self.stored()
        app = FastAPI()
        accounts = install_accounts(app, self.storage, lambda: self.service)
        install_swaps(app, accounts, self.nodes, self.storage, self.catalogue, lambda: self.service)
        guest = accounts.create_user("guest", "fixture-password-456", "Guest",
                                     invitation=accounts.invite("requester", None))

        def browser(user):
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://testserver",
                headers={"X-Sparrow-Request": "1"}, cookies={COOKIE: accounts.new_session(user["id"])},
            )

        async with browser(guest) as other:
            refused = await other.post(f"/api/v1/items/{item.id}/smaller-copy", json={})
            self.assertEqual(refused.status_code, 403)
        await self.storage.add_library_item(
            LibraryItem(id="tv-7", title="Show", media_type=MediaType.TV, path="", tmdb_id=7,
                        metadata={"library_id": self.node_id})
        )
        async with browser(self.owner) as owner:
            show = await owner.post("/api/v1/items/tv-7/smaller-copy", json={})
            self.assertEqual(show.status_code, 422)
            too_big = await owner.post(f"/api/v1/items/{item.id}/smaller-copy", json={"max_size_gb": 900})
            self.assertEqual(too_big.status_code, 422)
            asked = await owner.post(f"/api/v1/items/{item.id}/smaller-copy", json={"release": "Small"})
            self.assertEqual(asked.status_code, 200, asked.text)
            listed = await owner.get(f"/api/v1/items/{item.id}/smaller-copy")
            self.assertEqual([s["state"] for s in listed.json()], ["fetching"])


if __name__ == "__main__":
    unittest.main()

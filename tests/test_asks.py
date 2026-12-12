"""Requests that wait for an administrator's OK: a requester asks, nothing
downloads until an administrator approves; approving starts it as theirs."""

import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
from fastapi import FastAPI

from backend.agents.account_api import COOKIE, install_accounts
from backend.agents.asks import episodes_label
from backend.agents.curation import install_curation
from backend.agents.nodes import install_nodes
from backend.agents.product_api import install_product
from backend.agents.service import AgentService
from backend.models import SparrowConfig
from backend.storage import Storage


class AskTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(self.temp.name)
        await self.storage.load_all()
        await self.storage.save_config(SparrowConfig(tmdb_api_key="fixture-not-sent"))
        self.service = AgentService(self.storage, self.temp.name, AsyncMock())
        self.service.emit = AsyncMock()
        self.service.toolbox.tmdb_get = AsyncMock(
            side_effect=lambda path, *a, **k: {
                "id": 42,
                "title": "Harbour Lights",
                "name": "Harbour Lights",
                "release_date": "2010-02-03",
                "poster_path": "/poster.jpg",
                "seasons": [{"season_number": 1, "episode_count": 8}],
            }
        )
        self.started = []

        async def create_job(tmdb_id, wanted, **kwargs):
            if getattr(self, "refuse", ""):
                raise ValueError(self.refuse)
            self.started.append((tmdb_id, wanted, kwargs))
            job = SimpleNamespace(id=f"job-{len(self.started)}")
            job.to_dict = lambda: {"id": job.id}
            return job

        self.service.create_job = create_job
        self.app = FastAPI()
        self.accounts = install_accounts(self.app, self.storage, lambda: self.service)
        self.owner = self.accounts.create_user("owner", "fixture-password-123", "Chris", bootstrap=True)
        self.sam = self.accounts.create_user(
            "sam", "fixture-password-456", "Sam", invitation=self.accounts.invite("requester", None)
        )
        self.lee = self.accounts.create_user(
            "lee", "fixture-password-789", "Lee", invitation=self.accounts.invite("requester", None)
        )
        self.viewer = self.accounts.create_user(
            "viv", "fixture-password-000", "Viv", invitation=self.accounts.invite("viewer", None)
        )
        self.nodes = install_nodes(self.app, self.storage, lambda: self.service)
        install_product(self.app, self.storage, self.accounts, self.nodes, lambda: self.service)
        install_curation(self.app, self.accounts, lambda: self.service)
        self.admin = self.client(self.owner)
        self.requester = self.client(self.sam)

    def client(self, user):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app),
            base_url="http://testserver",
            headers={"X-Sparrow-Request": "1"},
            cookies={COOKIE: self.accounts.new_session(user["id"])},
        )

    async def asyncTearDown(self):
        await self.admin.aclose()
        await self.requester.aclose()
        self.temp.cleanup()

    async def asks(self, client):
        response = await client.get("/api/v1/asks")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_a_requesters_request_waits_for_an_administrator(self):
        asked = await self.requester.post(
            "/api/v1/jobs",
            json={"tmdb_id": 42, "media_type": "movie", "preferences": {"preferred_quality": "1080p"}},
        )
        self.assertEqual(asked.status_code, 202, asked.text)
        ask = asked.json()["ask"]
        self.assertEqual((ask["state"], ask["title"], ask["year"], ask["by"]), ("waiting", "Harbour Lights", "2010", "Sam"))
        self.assertEqual(self.started, [])  # nothing downloads
        # Both see it waiting: Sam their own, the administrator everyone's.
        self.assertEqual([a["id"] for a in (await self.asks(self.requester))["asks"]], [ask["id"]])
        mine = await self.asks(self.admin)
        self.assertEqual((mine["waiting"], mine["asks"][0]["id"]), (1, ask["id"]))
        async with self.client(self.lee) as lee:
            self.assertEqual((await self.asks(lee))["asks"], [])
        title = (await self.admin.get("/api/v1/titles/movie/42")).json()
        self.assertEqual([a["id"] for a in title["asks"]], [ask["id"]])
        # Approved: it starts as Sam's, with Sam's choices.
        approved = await self.admin.post(f"/api/v1/asks/{ask['id']}/approve")
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual((approved.json()["state"], approved.json()["job_id"]), ("approved", "job-1"))
        tmdb_id, wanted, kwargs = self.started[0]
        self.assertEqual((tmdb_id, wanted, kwargs["user_id"]), (42, None, self.sam["id"]))
        self.assertEqual(kwargs["preference_overrides"]["preferred_quality"], "1080p")
        again = await self.admin.post(f"/api/v1/asks/{ask['id']}/approve")
        self.assertEqual(again.status_code, 409)
        self.assertEqual((await self.admin.get("/api/v1/titles/movie/42")).json()["asks"], [])
        self.assertEqual((await self.asks(self.requester))["asks"][0]["state"], "approved")

    async def test_an_administrators_request_starts_at_once(self):
        started = await self.admin.post("/api/v1/jobs", json={"tmdb_id": 42, "media_type": "movie"})
        self.assertEqual(started.status_code, 200, started.text)
        self.assertEqual(started.json(), {"id": "job-1"})
        self.assertEqual(self.started[0][2]["user_id"], self.owner["id"])

    async def test_more_episodes_join_the_waiting_ask(self):
        first = await self.requester.post(
            "/api/v1/jobs", json={"tmdb_id": 42, "media_type": "tv", "wanted_episodes": {"1": [1, 2]}}
        )
        more = await self.requester.post(
            "/api/v1/jobs",
            json={"tmdb_id": 42, "media_type": "tv", "wanted_episodes": {"1": [3, 5]}, "monitoring": "keep_current"},
        )
        self.assertEqual(first.json()["ask"]["id"], more.json()["ask"]["id"])
        self.assertEqual(more.json()["ask"]["episodes"], "S1 E1–E3, E5")
        self.assertEqual(more.json()["ask"]["following"], "keep_current")
        nothing = await self.requester.post("/api/v1/jobs", json={"tmdb_id": 42, "media_type": "tv"})
        self.assertEqual(nothing.status_code, 422)
        await self.admin.post(f"/api/v1/asks/{first.json()['ask']['id']}/approve")
        self.assertEqual(self.started[0][1], {"1": [1, 2, 3, 5]})
        self.assertEqual(self.started[0][2]["monitoring"], "keep_current")

    async def test_declined_withdrawn_and_refused(self):
        ask = (await self.requester.post("/api/v1/jobs", json={"tmdb_id": 42, "media_type": "movie"})).json()["ask"]
        # Only an administrator answers.
        self.assertEqual((await self.requester.post(f"/api/v1/asks/{ask['id']}/approve")).status_code, 403)
        declined = await self.admin.post(f"/api/v1/asks/{ask['id']}/decline", json={"note": "We have it on disc."})
        self.assertEqual(declined.status_code, 200, declined.text)
        seen = (await self.asks(self.requester))["asks"][0]
        self.assertEqual((seen["state"], seen["note"], seen["decided_by"]), ("declined", "We have it on disc.", "Chris"))
        # Withdrawn while it waits: gone from both lists; not someone else's to withdraw.
        again = (await self.requester.post("/api/v1/jobs", json={"tmdb_id": 42, "media_type": "movie"})).json()["ask"]
        async with self.client(self.lee) as lee:
            self.assertEqual((await lee.delete(f"/api/v1/asks/{again['id']}")).status_code, 404)
        self.assertEqual((await self.requester.delete(f"/api/v1/asks/{again['id']}")).status_code, 200)
        self.assertNotIn(again["id"], [a["id"] for a in (await self.asks(self.admin))["asks"]])
        # A request that can't start says why and keeps waiting.
        third = (await self.requester.post("/api/v1/jobs", json={"tmdb_id": 42, "media_type": "movie"})).json()["ask"]
        self.refuse = "No storage has room for this."
        refused = await self.admin.post(f"/api/v1/asks/{third['id']}/approve")
        self.assertEqual(refused.status_code, 422)
        self.assertIn("room", refused.json()["detail"])
        self.assertEqual((await self.asks(self.admin))["waiting"], 1)

    async def test_watchers_cant_ask_and_requesters_cant_turn_on_following(self):
        async with self.client(self.viewer) as viewer:
            self.assertEqual(
                (await viewer.post("/api/v1/jobs", json={"tmdb_id": 42, "media_type": "movie"})).status_code, 403
            )
            self.assertEqual((await self.asks(viewer))["asks"], [])
        follow = await self.requester.put(
            "/api/v1/subscriptions", json={"tmdb_id": 42, "media_type": "tv", "mode": "keep_current"}
        )
        self.assertEqual(follow.status_code, 403)
        self.assertIn("administrator", follow.json()["detail"])

    def test_episode_lines(self):
        self.assertEqual(episodes_label({"2": [1], "1": [4, 1, 2, 3, 7]}), "S1 E1–E4, E7 · S2 E1")
        self.assertEqual(episodes_label(None), "")


if __name__ == "__main__":
    unittest.main()

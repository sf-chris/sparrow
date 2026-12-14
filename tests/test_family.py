"""People who see only the titles an administrator allows (a family's children).

An administrator marks someone who can only watch as seeing just the titles
they allow. Every surface that shows or plays a stored title then leaves out
the rest, as if it weren't here: the catalogue, a title's items, playback
(including mid-stream), the shelf's coming titles, their list's "stored",
For you from what's here. Asks are answered with Allow when the title is
stored or coming; an administrator's request from their ask allows it."""

import json
import time
import unittest
import unittest.mock

from backend.agents import title_index
from backend.agents.family import install_family
from backend.agents.nodes import install_nodes
from backend.agents.playback import install_playback
from backend.agents.product_api import install_product
from backend.models import LibraryItem, MediaType
import tests.test_personal_lists as PL
from tests.test_recommendations import CATALOGUE


class FamilyTests(unittest.IsolatedAsyncioTestCase):
    person = PL.PersonalListTests.person
    as_ = PL.PersonalListTests.as_
    store = PL.PersonalListTests.store
    request = PL.PersonalListTests.request
    say = PL.PersonalListTests.say
    play = PL.PersonalListTests.play
    listed = PL.PersonalListTests.listed

    async def asyncSetUp(self):
        self.previous_index = title_index.current()
        await PL.PersonalListTests.asyncSetUp(self)

        async def broadcast(event):
            self.events.append(event)

        self.nodes = install_nodes(self.app, self.storage, lambda: self.service)
        self.catalogue = install_product(self.app, self.storage, self.accounts, self.nodes, lambda: self.service)
        install_playback(self.app, self.storage, self.accounts, self.nodes, self.catalogue)
        self.family = install_family(self.app, self.accounts, self.storage, broadcast, self.asks)
        self.admin = self.as_(self.owner)

    async def asyncTearDown(self):
        await PL.PersonalListTests.asyncTearDown(self)
        title_index._current = self.previous_index

    async def limit(self, user, approved_only=True):
        answer = await self.admin.patch(f"/api/v1/admin/users/{user['id']}", json={
            "role": user["role"], "library_scope": user["library_scope"], "approved_only": approved_only})
        self.assertEqual(answer.status_code, 200, answer.text)
        return self.accounts.user(user["id"])

    async def allow(self, user, *keys, remove=()):
        answer = await self.admin.put(f"/api/v1/admin/family/{user['id']}",
                                      json={"add": list(keys), "remove": list(remove)})
        self.assertEqual(answer.status_code, 200, answer.text)
        return answer.json()["allowed"]

    async def seen(self, user) -> set[str]:
        """What the catalogue (the Library, Find's "here", Tonight) shows them."""
        answer = await self.as_(user).get("/api/v1/catalogue")
        self.assertEqual(answer.status_code, 200, answer.text)
        return {f'{i["media_type"]}:{i["tmdb_id"]}' for i in answer.json()}

    # The switch --------------------------------------------------------------

    async def test_the_switch_is_for_people_who_watch_only_and_stays_put(self):
        kid = await self.limit(self.kid)
        self.assertTrue(kid["approved_only"])
        # Disabling and restoring access (a page that leaves the field out) keeps it.
        answer = await self.admin.patch(f"/api/v1/admin/users/{kid['id']}", json={
            "role": "viewer", "library_scope": None, "disabled": True})
        self.assertEqual(answer.status_code, 200)
        self.assertTrue(self.accounts.user(kid["id"])["approved_only"])
        # Someone who can request can't be limited this way.
        answer = await self.admin.patch(f"/api/v1/admin/users/{self.teen['id']}", json={
            "role": "requester", "library_scope": None, "approved_only": True})
        self.assertEqual(answer.status_code, 422)
        self.assertFalse(self.accounts.user(self.teen["id"])["approved_only"])
        # An invitation can carry it, so a new child starts limited.
        link = await self.admin.post("/api/v1/admin/invitations", json={"role": "viewer", "approved_only": True})
        self.assertEqual(link.status_code, 200, link.text)
        token = link.json()["path"].split("#", 1)[1]
        child = self.accounts.create_user("pip", "fixture-password-123", "Pip", invitation=token)
        self.assertTrue(child["approved_only"])
        refused = await self.admin.post("/api/v1/admin/invitations", json={"role": "admin", "approved_only": True})
        self.assertEqual(refused.status_code, 422)
        # Only an administrator changes it.
        self.assertEqual((await self.as_(self.teen).patch(f"/api/v1/admin/users/{kid['id']}", json={
            "role": "viewer", "approved_only": False})).status_code, 403)

    # Seeing and playing --------------------------------------------------------

    async def test_only_allowed_titles_are_here_for_them_everywhere(self):
        for n in (1, 2, 3):
            await self.store("movie", n)
        free = self.person("free", "viewer", "Ari")  # sees everything, as before
        kid = await self.limit(self.kid)
        self.say(kid, "movie", 2, "want")  # on their list: a mark, not a copy here
        self.assertEqual(await self.seen(kid), set())
        self.assertEqual(await self.seen(free), {"movie:1", "movie:2", "movie:3"})
        self.assertEqual(await self.seen(self.owner), {"movie:1", "movie:2", "movie:3"})
        client = self.as_(kid)
        self.assertEqual((await client.get("/api/v1/items/item-movie-1")).status_code, 404)
        self.assertIsNone(self.catalogue.asset(kid, "asset-movie-1"))
        self.assertEqual((await client.post("/api/v1/playback", json={"asset_id": "asset-movie-1"})).status_code, 404)
        self.assertEqual(self.recs.household(kid), {})
        self.assertEqual((await self.listed(kid))["movie:2"]["content"], "not_stored")
        # Allowed on the Family page: theirs.
        self.assertEqual(set(await self.allow(kid, "movie:1", "movie:2")), {"movie:1", "movie:2"})
        self.assertEqual(await self.seen(kid), {"movie:1", "movie:2"})
        self.assertEqual((await client.get("/api/v1/items/item-movie-1")).status_code, 200)
        self.assertIsNotNone(self.catalogue.asset(kid, "asset-movie-1"))
        self.assertNotEqual((await client.post("/api/v1/playback", json={"asset_id": "asset-movie-1"})).status_code,
                            404)  # theirs to play (this fixture's file isn't really there: 409)
        self.assertEqual(set(self.recs.household(kid)), {"movie:1", "movie:2"})
        self.assertEqual((await self.listed(kid))["movie:2"]["content"], "stored")
        # A stream checks again between pieces: taking it away stops it.
        asset = self.catalogue.asset(kid, "asset-movie-1")
        self.assertTrue(self.catalogue.can_watch(self.accounts.user(kid["id"]), asset))
        answer = await self.admin.put("/api/v1/admin/access", json={"key": "movie:1", "people": {kid["id"]: False}})
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json()["people"], [{"id": kid["id"], "name": "Robin", "allowed": False}])
        self.assertFalse(self.catalogue.can_watch(self.accounts.user(kid["id"]), asset))
        self.assertEqual(await self.seen(kid), {"movie:2"})
        # The switch off: everything their storage holds again; on: what was allowed.
        await self.limit(kid, False)
        self.assertEqual(await self.seen(kid), {"movie:1", "movie:2", "movie:3"})
        await self.limit(kid, True)
        self.assertEqual(await self.seen(kid), {"movie:2"})

    async def test_storage_still_binds_and_a_title_without_a_catalogue_id_can_be_allowed(self):
        await self.store("movie", 1, library="far-node")
        kid = await self.limit(self.person("kit", "viewer", "Kit", scope=["local"]))
        await self.allow(kid, "movie:1")
        self.assertEqual(await self.seen(kid), set())  # allowed, but on storage they can't reach
        await self.storage.add_library_item(LibraryItem(
            id="home-video", title="Beach day", media_type=MediaType.MOVIE, path="/fixture/beach.mp4",
            metadata={"library_id": "local"}))
        with self.accounts.connect() as db:
            db.execute("INSERT INTO assets VALUES (?,?,?,?,?,?)", ("asset-beach", "home-video", "local", "library",
                                                                  "beach.mp4", json.dumps({"facts": {"version": "v"}})))
        overview = (await self.admin.get("/api/v1/admin/family")).json()
        self.assertIn("item:home-video", {t["key"] for t in overview["titles"]})
        self.assertEqual((await self.as_(kid).get("/api/v1/items/home-video")).status_code, 404)
        await self.allow(kid, "item:home-video")
        self.assertEqual((await self.as_(kid).get("/api/v1/items/home-video")).status_code, 200)

    async def test_coming_titles_wait_for_an_allow_too(self):
        kid = await self.limit(self.kid)
        self.request(self.owner, "movie", 5)
        self.assertEqual((await self.as_(kid).get("/api/v1/shelf")).json()["coming"], [])
        self.assertEqual([c["key"] for c in (await self.as_(self.teen).get("/api/v1/shelf")).json()["coming"]],
                         ["movie:5"])
        await self.allow(kid, "movie:5")
        self.assertEqual([c["key"] for c in (await self.as_(kid).get("/api/v1/shelf")).json()["coming"]], ["movie:5"])

    # Asks ------------------------------------------------------------------------

    async def test_an_ask_for_a_hidden_title_is_answered_with_allow(self):
        await self.store("movie", 2)
        kid = await self.limit(self.kid)
        client = self.as_(kid)
        answer = await client.post("/api/v1/asks", json={"media_type": "movie", "tmdb_id": 2})
        self.assertEqual(answer.status_code, 200, answer.text)  # here, but not for them: they can ask
        asks = (await self.admin.get("/api/v1/asks")).json()["asks"]
        self.assertEqual([(a["key"], a["allow"]) for a in asks], [("movie:2", True)])
        overview = (await self.admin.get("/api/v1/admin/family")).json()
        self.assertEqual([p["name"] for p in overview["people"]], ["Robin"])
        self.assertEqual([a["key"] for a in overview["people"][0]["asks"]], ["movie:2"])
        self.assertIn("movie:2", {t["key"] for t in overview["titles"]})
        answer = await self.admin.put("/api/v1/admin/access", json={"key": "movie:2", "people": {kid["id"]: True}})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual((await self.admin.get("/api/v1/asks")).json()["asks"], [])
        self.assertEqual((await client.get("/api/v1/asks")).json()["asks"], [])
        self.assertEqual(await self.seen(kid), {"movie:2"})
        self.assertTrue(any(e["type"] == "asks_update" for e in self.events))

    async def test_an_ask_for_a_title_not_here_waits_for_an_administrators_request(self):
        kid = await self.limit(self.kid)
        client = self.as_(kid)
        await client.post("/api/v1/asks", json={"media_type": "movie", "tmdb_id": 40})
        asks = (await self.admin.get("/api/v1/asks")).json()["asks"]
        self.assertEqual([(a["key"], a["allow"]) for a in asks], [("movie:40", False)])  # Request, not Allow
        # Someone else who can request asks for it: it's coming, but not theirs yet.
        self.request(self.teen, "movie", 40, at=time.time() + 10)
        asks = (await self.admin.get("/api/v1/asks")).json()["asks"]
        self.assertEqual([(a["key"], a["allow"]) for a in asks], [("movie:40", True)])
        self.assertNotIn("movie:40", self.accounts.allowed_titles(kid["id"]))
        # An administrator's request after the ask: allowed to them, the ask done.
        await client.post("/api/v1/asks", json={"media_type": "movie", "tmdb_id": 41})
        self.request(self.owner, "movie", 41, at=time.time() + 20)
        keys = [a["key"] for a in (await self.admin.get("/api/v1/asks")).json()["asks"]]
        self.assertNotIn("movie:41", keys)
        self.assertEqual(self.accounts.allowed_titles(kid["id"])["movie:41"]["by"], self.owner["id"])
        await self.store("movie", 41)
        self.assertEqual(await self.seen(kid), {"movie:41"})

    # The administrator's side ----------------------------------------------------

    async def test_only_administrators_choose_and_only_for_people_who_are_limited(self):
        await self.store("movie", 1)
        kid = await self.limit(self.kid)
        for client in (self.as_(self.teen), self.as_(kid)):
            self.assertEqual((await client.get("/api/v1/admin/family")).status_code, 403)
            self.assertEqual((await client.put(f"/api/v1/admin/family/{kid['id']}",
                                               json={"add": ["movie:1"]})).status_code, 403)
            self.assertEqual((await client.get("/api/v1/admin/access", params={"key": "movie:1"})).status_code, 403)
        self.assertEqual((await self.admin.put(f"/api/v1/admin/family/{self.teen['id']}",
                                               json={"add": ["movie:1"]})).status_code, 404)
        self.assertEqual((await self.admin.put("/api/v1/admin/access", json={
            "key": "movie:1", "people": {self.teen["id"]: True}})).status_code, 404)
        self.assertEqual((await self.admin.get("/api/v1/admin/access", params={"key": "nonsense"})).status_code, 422)
        self.assertEqual((await self.admin.get("/api/v1/admin/access", params={"key": "movie:1"})).json(),
                         {"people": [{"id": kid["id"], "name": "Robin", "allowed": False}]})
        # Nonsense keys are ignored, not stored.
        self.assertEqual(await self.allow(kid, "movie:1", "bogus", "movie:x"), {"movie:1": unittest.mock.ANY})
        title = CATALOGUE[("movie", 1)][0]
        overview = (await self.admin.get("/api/v1/admin/family")).json()
        self.assertEqual([t["title"] for t in overview["titles"]], [title])
        self.assertEqual(list(overview["people"][0]["allowed"]), ["movie:1"])

    async def test_forgetting_someone_takes_their_allowed_titles(self):
        kid = await self.limit(self.kid)
        await self.allow(kid, "movie:1", "movie:2")
        self.accounts.forget_allowed(kid["id"])
        self.assertEqual(self.accounts.allowed_titles(kid["id"]), {})
        self.assertEqual(self.accounts.allowed(self.accounts.user(kid["id"])), frozenset())


if __name__ == "__main__":
    unittest.main()

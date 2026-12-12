"""Each person's own list, apart from the household's collection.

The collection is what the household has (stored, coming, not stored), seen
by storage access. Each person's list is what they watched, rated and saved,
and For you reads exactly that list. Requests are weak intent that fades;
someone who can only watch gets For you from what's here and asks for the
rest."""

import json
import time
import unittest

import httpx

from backend.agents import taste as T
from backend.agents.account_api import COOKIE
from backend.agents.asks import install_asks
from backend.agents.catalogue import Catalogue
from backend.agents.content import install_content
from backend.agents.models import Job, JobStatus
from backend.agents.recommendations import DAY, Feedback
from backend.models import LibraryItem, MediaType
import tests.test_recommendations as R
from tests.test_recommendations import CATALOGUE, NOW


class PersonalListTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await R.RecommendationTests.asyncSetUp(self)
        self.events = []

        async def broadcast(event):
            self.events.append(event)

        install_content(self.app, self.storage, self.accounts, None, Catalogue(self.storage, None), broadcast,
                        lambda: self.service)
        self.asks = install_asks(self.app, self.accounts, self.storage, lambda: self.service, self.recs, broadcast)
        self.kid = self.person("kid", "viewer", "Robin")
        self.teen = self.person("teen", "requester", "Sam")
        self.clients = []

    async def asyncTearDown(self):
        for client in self.clients:
            await client.aclose()
        await R.RecommendationTests.asyncTearDown(self)

    def person(self, username, role, name, scope=None):
        token = self.accounts.invite(role, scope)
        return self.accounts.create_user(username, "fixture-password-123", name, invitation=token)

    def as_(self, user):
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver",
            headers={"X-Sparrow-Request": "1"}, cookies={COOKIE: self.accounts.new_session(user["id"])})
        self.clients.append(client)
        return client

    async def store(self, kind, number, library="local"):
        """A copy of the title in the household's storage."""
        item_id = f"item-{kind}-{number}"
        if not self.storage.get_library_item(item_id):
            await self.storage.add_library_item(LibraryItem(
                id=item_id, title=CATALOGUE[(kind, number)][0], tmdb_id=number, media_type=MediaType(kind),
                path=f"/fixture/{number}.mp4", metadata={"library_id": library}))
        with self.accounts.connect() as db:
            db.execute("INSERT OR IGNORE INTO assets VALUES (?,?,?,?,?,?)",
                       (f"asset-{kind}-{number}", item_id, library, "library", f"{number}.mp4",
                        json.dumps({"facts": {"version": "v"}})))

    async def play(self, user, kind, number, share=1.0, at=NOW, library="local"):
        """This person watched ``share`` of it, at ``at``."""
        await self.store(kind, number, library)
        with self.accounts.connect() as db:
            db.execute("INSERT OR REPLACE INTO watch_state VALUES (?,?,?,?,?,?,?,0)",
                       (user["id"], f"asset-{kind}-{number}", 100 * share, 100, int(share >= 1), at, "s"))

    def request(self, user, kind, number, at=NOW, status=JobStatus.ACTIVE):
        job = Job(tmdb_id=number, media_type=kind, title=CATALOGUE[(kind, number)][0], user_id=user["id"],
                  status=status)
        job.created_at = job.updated_at = at
        self.service.store.save_job(job)
        return job

    def say(self, user, kind, number, verdict, reason=""):
        self.recs.feedback(user["id"], Feedback(media_type=kind, tmdb_id=number, verdict=verdict, reason=reason))

    async def listed(self, user) -> dict:
        answer = await self.as_(user).get("/api/v1/recommendations/list")
        self.assertEqual(answer.status_code, 200, answer.text)
        return {t["key"]: t for t in answer.json()["titles"]}

    # Your list --------------------------------------------------------------

    async def test_your_list_is_yours_and_the_collection_is_the_households(self):
        await self.play(self.owner, "movie", 1)
        await self.store("movie", 2)  # downloaded, nobody has watched it
        await self.play(self.kid, "movie", 30, share=0.5)
        mine, theirs = await self.listed(self.owner), await self.listed(self.kid)
        self.assertEqual(set(mine), {"movie:1"})
        self.assertEqual(set(theirs), {"movie:30"})
        self.assertEqual((theirs["movie:30"]["status"], theirs["movie:30"]["content"]), ("watching", "stored"))
        self.assertNotIn("movie:2", {**mine, **theirs})  # the household's, on nobody's list
        # And For you reads exactly the list.
        self.assertEqual({s.key for s in self.recs.signals(self.kid)}, set(theirs))

    async def test_each_title_has_a_status_and_a_rating(self):
        o = self.owner
        await self.play(o, "movie", 1)  # finished in Sparrow
        await self.play(o, "movie", 2, share=0.5)  # part way
        self.say(o, "movie", 3, "liked")  # watched elsewhere, loved
        self.say(o, "movie", 4, "want")
        self.say(o, "movie", 5, "want")
        await self.play(o, "movie", 5, at=time.time() + 60)  # then watched it: no longer to watch
        self.say(o, "movie", 6, "dismiss")
        self.say(o, "movie", 7, "dropped")
        await self.play(o, "movie", 9, share=0.1, at=NOW - 40 * DAY)  # stopped early, long ago
        self.request(o, "movie", 10, at=NOW - 2 * DAY)
        with self.accounts.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS subscriptions(id TEXT PRIMARY KEY, user_id TEXT, media_type TEXT,"
                       " tmdb_id INTEGER, node_id TEXT, data TEXT)")
            db.execute("INSERT INTO subscriptions(id, user_id, media_type, tmdb_id, node_id, data) VALUES (?,?,?,?,?,?)",
                       ("s1", o["id"], "tv", 20, "local", json.dumps({"enabled": True})))
        self.say(o, "movie", 11, "disliked", "slow")
        await self.play(o, "movie", 11)
        await self.play(o, "movie", 12, share=0.6)
        self.say(o, "movie", 12, "liked")  # loving it part way through
        mine = await self.listed(o)
        got = {k: (t["status"], t["rating"]) for k, t in mine.items()}
        self.assertEqual(got, {
            "movie:1": ("watched", None), "movie:2": ("watching", None), "movie:3": ("watched", "loved"),
            "movie:4": ("want", None), "movie:5": ("watched", None), "movie:6": ("not_for_me", None),
            "movie:7": ("dropped", None), "movie:9": ("dropped", None), "movie:10": ("want", None),
            "tv:20": ("want", None), "movie:11": ("watched", "disliked"), "movie:12": ("watching", "loved"),
        })
        self.assertTrue(mine["movie:10"]["requested"])
        self.assertTrue(mine["tv:20"]["following"])
        self.assertTrue(mine["movie:1"]["seen_here"])
        self.assertFalse(mine["movie:3"]["seen_here"])
        self.assertTrue(all(t["title"] for t in mine.values()))
        counts = (await self.as_(o).get("/api/v1/recommendations/list")).json()["counts"]
        self.assertEqual((counts["watched"], counts["watching"], counts["want"], counts["loved"]), (4, 2, 3, 2))
        # A To watch after finishing it is a rewatch.
        self.say(o, "movie", 1, "want")
        self.assertEqual((await self.listed(o))["movie:1"]["status"], "want")
        # Watching something they turned down changes their mind.
        await self.play(o, "movie", 6, share=0.5, at=time.time() + 3600)
        self.assertEqual((await self.listed(o))["movie:6"]["status"], "watching")

    async def test_taking_a_title_off_forgets_what_came_before(self):
        # Robin watched on Chris's account: it shouldn't shape Chris's picks.
        await self.play(self.owner, "movie", 1)
        await self.play(self.owner, "movie", 30, at=NOW - 3600)
        self.assertIn("movie:30", T.weights(self.recs.signals(self.owner)))
        answer = await self.as_(self.owner).post("/api/v1/recommendations/feedback", json={
            "media_type": "movie", "tmdb_id": 30, "verdict": "remove"})
        self.assertEqual(answer.status_code, 200)
        self.assertNotIn("movie:30", await self.listed(self.owner))
        self.assertNotIn("movie:30", T.weights(self.recs.signals(self.owner)))
        self.assertEqual(self.recs.verdict(self.owner["id"], "movie", 30)["verdict"], "")
        # Clearing a mark (a bookmark tapped off) doesn't bring it back.
        self.say(self.owner, "movie", 30, "clear")
        self.assertNotIn("movie:30", await self.listed(self.owner))
        # Watching it again later counts again.
        await self.play(self.owner, "movie", 30, at=time.time() + 7200)
        self.assertEqual((await self.listed(self.owner))["movie:30"]["status"], "watched")
        # A request taken off stops counting too.
        self.request(self.owner, "movie", 31, at=NOW - 60)
        self.say(self.owner, "movie", 31, "remove")
        self.assertNotIn("movie:31", {s.key for s in self.recs.signals(self.owner)})
        # A list brought over may put a removed title back.
        self.say(self.owner, "movie", 40, "remove")
        with self.accounts.connect() as db:
            db.execute("UPDATE recommendation_feedback SET at=? WHERE tmdb_id=40", (NOW - 60,))
        self.recs.catalog.fetch = R.fetch
        self.recs.soon = lambda *a: None
        await self.recs.import_list(self.owner["id"], "Gold Train (2012)", verdict="want")
        self.assertEqual((await self.listed(self.owner))["movie:40"]["status"], "want")

    # Requests ------------------------------------------------------------------

    async def test_a_request_is_weak_intent_for_a_month(self):
        self.request(self.owner, "movie", 1, at=NOW - 31 * DAY)
        self.request(self.owner, "movie", 2, at=NOW - 2 * DAY)
        kinds = {s.key: s.kind for s in self.recs.signals(self.owner)}
        self.assertNotIn("movie:1", kinds)  # a month on, never started: forgotten
        self.assertEqual(kinds["movie:2"], "requested")
        self.assertEqual(T.SIGNAL_WEIGHT["requested"], T.SIGNAL_WEIGHT["wanted"])
        self.assertNotIn("movie:1", await self.listed(self.owner))
        # Started: watching speaks for itself however old the request.
        await self.play(self.owner, "movie", 1, share=0.5)
        self.assertEqual((await self.listed(self.owner))["movie:1"]["status"], "watching")

    async def test_requesting_for_the_children_doesnt_make_a_parent_a_child(self):
        for n in (1, 2, 3, 4):
            await self.play(self.owner, "movie", n, at=NOW - n * DAY)
        for n in (30, 31):
            self.request(self.owner, "movie", n, at=NOW - DAY)
        signals = self.recs.signals(self.owner)
        known = await self.recs.catalog.titles(sorted({s.key for s in signals}))
        taste = T.build_taste(signals, known, NOW)
        self.assertEqual(taste.kids_share, 0.0)  # what they watch: crime
        await self.recs.generate(self.owner["id"], use_agent=False)
        view = (await self.client.get("/api/v1/recommendations")).json()
        page = view["titles"] + [c for s in view["shelves"] for c in s["titles"]]
        family = [c["title"] for c in page if {"Family", "Animation"} & set(CATALOGUE[(c["media_type"], c["tmdb_id"])][1])]
        self.assertEqual(family, [])
        # Watching them is another matter: then they're theirs.
        for n in (30, 31):
            await self.play(self.owner, "movie", n)
        signals = self.recs.signals(self.owner)
        self.assertGreaterEqual(T.build_taste(signals, known, NOW).kids_share, 0.3)

    # Watch-only people ----------------------------------------------------------

    async def test_watch_only_for_you_comes_from_whats_here(self):
        for kind, n in (("movie", 1), ("movie", 2), ("movie", 3), ("movie", 31), ("tv", 20), ("tv", 21)):
            await self.store(kind, n)
        await self.store("movie", 4, library="far-node")  # storage Robin can't see
        robin = self.person("robin2", "viewer", "Robin Two", scope=["local"])
        kid = self.as_(robin)
        self.assertEqual((await kid.get("/api/v1/recommendations/here")).json(), {"titles": [], "cold": True})
        await self.play(robin, "movie", 30)  # finished Little Robot
        self.say(robin, "movie", 30, "liked")
        await self.play(robin, "tv", 21, share=0.5)  # watching Forest Year: under Tonight already
        here = (await kid.get("/api/v1/recommendations/here")).json()
        keys = [t["key"] for t in here["titles"]]
        self.assertFalse(here["cold"])
        self.assertEqual(keys[0], "movie:31")  # Bunny Town: like what they love
        self.assertEqual(here["titles"][0]["reason"], "Like Little Robot")
        self.assertTrue(set(keys) <= {"movie:1", "movie:2", "movie:3", "movie:31", "tv:20"})
        self.assertNotIn("movie:30", keys)  # watched
        self.assertNotIn("tv:21", keys)  # watching
        self.assertNotIn("movie:4", keys)  # not where they can watch
        self.assertTrue(all(t["in_library"] for t in here["titles"]))
        # Saved to watch and here: first.
        self.say(robin, "movie", 2, "want")
        here = (await kid.get("/api/v1/recommendations/here")).json()
        self.assertEqual((here["titles"][0]["key"], here["titles"][0]["reason"]), ("movie:2", "On your list"))
        # No catalogue sets for them: nothing paid, nothing launched.
        view = (await kid.get("/api/v1/recommendations")).json()
        self.assertEqual(view["state"], "new")
        self.assertEqual((await kid.post("/api/v1/recommendations/refresh")).status_code, 403)
        launched = []

        async def generate(user_id, *args, **kwargs):
            launched.append(user_id)

        self.recs.generate = generate
        self.recs.awards.due = lambda: False
        await self.recs.tick()
        self.assertIn(self.owner["id"], launched)  # people who can request still get theirs
        self.assertNotIn(robin["id"], launched)

    def test_picks_from_whats_here_are_no_more_grown_up_than_they_watch(self):
        from dataclasses import replace
        from backend.agents.recommendations import rating_ceiling, suits_here

        rated = {f"movie:{n}": replace(R.title("movie", n), certification=c)
                 for n, c in ((30, "PG"), (31, "G"), (1, "PG"), (2, "TV-MA"), (3, "PG-13"), (4, ""))}
        rated["tv:20"] = replace(R.title("tv", 20), certification="TV-Y7")
        signals = [T.Signal("movie", 30, "finished", NOW), T.Signal("movie", 31, "finished", NOW),
                   T.Signal("tv", 20, "finished", NOW)]
        child = T.build_taste(signals, rated, NOW)
        ceiling = rating_ceiling(child, rated)
        self.assertEqual(ceiling, 1)
        ok = {k for k, t in rated.items() if suits_here(t, None, child, ceiling)}
        self.assertIn("movie:1", ok)  # PG
        self.assertNotIn("movie:2", ok)  # TV-MA
        self.assertNotIn("movie:3", ok)  # PG-13
        self.assertNotIn("movie:4", ok)  # unrated crime
        # Two rated titles aren't enough to go on; a grown-up's ratings bind nothing.
        self.assertIsNone(rating_ceiling(T.build_taste(signals[:2], rated, NOW), rated))
        grown = T.build_taste([T.Signal("movie", 2, "finished", NOW), *signals], rated, NOW)
        self.assertEqual(rating_ceiling(grown, rated), 3)
        self.assertTrue(suits_here(rated["movie:3"], None, grown, 3))

    async def test_asking_for_a_title(self):
        await self.store("movie", 1)
        kid, teen, owner = self.as_(self.kid), self.as_(self.teen), self.as_(self.owner)
        self.assertEqual((await kid.post("/api/v1/asks", json={"media_type": "movie", "tmdb_id": 1})).status_code, 409)
        self.assertEqual((await teen.post("/api/v1/asks", json={"media_type": "movie", "tmdb_id": 40})).status_code, 403)
        answer = await kid.post("/api/v1/asks", json={"media_type": "movie", "tmdb_id": 40})
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertTrue(self.events)
        entry = (await self.listed(self.kid))["movie:40"]
        self.assertEqual((entry["status"], entry["content"]), ("want", "asked"))
        for client in (owner, teen):
            asks = (await client.get("/api/v1/asks")).json()["asks"]
            self.assertEqual([(a["title"], a["by"], a["state"]) for a in asks], [("Gold Train", "Robin", "open")])
        # Not now: Robin sees it; the people who request don't any more.
        answer = await owner.post("/api/v1/asks/decline", json={"media_type": "movie", "tmdb_id": 40,
                                                                "user_id": self.kid["id"]})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual((await teen.get("/api/v1/asks")).json()["asks"], [])
        self.assertEqual([a["state"] for a in (await kid.get("/api/v1/asks")).json()["asks"]], ["declined"])
        self.assertEqual((await kid.post("/api/v1/asks/decline", json={
            "media_type": "movie", "tmdb_id": 40, "user_id": self.kid["id"]})).status_code, 403)
        # Asked again, then Sam requests it: the ask closes by itself.
        await kid.post("/api/v1/asks", json={"media_type": "movie", "tmdb_id": 40})
        self.request(self.teen, "movie", 40, at=time.time() + 10)
        self.assertEqual((await owner.get("/api/v1/asks")).json()["asks"], [])
        self.assertEqual((await self.listed(self.kid))["movie:40"]["content"], "coming")
        # The request is Sam's weak intent, not Robin's; Robin's is To watch.
        self.assertIn(("movie:40", "requested"), {(s.key, s.kind) for s in self.recs.signals(self.teen)})
        self.assertIn(("movie:40", "wanted"), {(s.key, s.kind) for s in self.recs.signals(self.kid)})
        # Cancelling an open ask.
        await kid.post("/api/v1/asks", json={"media_type": "movie", "tmdb_id": 41})
        self.assertEqual((await kid.post("/api/v1/asks/cancel", json={"media_type": "movie", "tmdb_id": 41})).status_code,
                         200)
        self.assertEqual((await owner.get("/api/v1/asks")).json()["asks"], [])

    # The household's collection --------------------------------------------------

    async def test_an_ask_is_about_what_the_asker_can_watch(self):
        # Kit's storage is the children's disk; a copy on the grown-ups' isn't theirs.
        kit = self.person("kit", "viewer", "Kit", ["kids"])
        await self.store("movie", 40, library="local")
        client = self.as_(kit)
        answer = await client.post("/api/v1/asks", json={"media_type": "movie", "tmdb_id": 40})
        self.assertEqual(answer.status_code, 200, answer.text)
        self.request(self.owner, "movie", 40, at=time.time() + 10)  # for the grown-ups' disk
        self.assertEqual([a["state"] for a in (await client.get("/api/v1/asks")).json()["asks"]], ["open"])
        job = self.request(self.owner, "movie", 40, at=time.time() + 20)
        job.library_id = "kids"
        self.service.store.save_job(job)
        self.assertEqual((await client.get("/api/v1/asks")).json()["asks"], [])

    async def test_the_shelf_shows_coming_and_not_stored(self):
        await self.store("movie", 1)
        self.request(self.teen, "movie", 2)
        self.request(self.teen, "movie", 1)  # more of something stored: not "coming"
        self.request(self.teen, "movie", 3, status=JobStatus.COMPLETE)
        with self.accounts.connect() as db:
            db.execute("INSERT INTO kept_titles VALUES (?,?,?,?,?)",
                       ("local", "movie", 5, json.dumps({"title": "Dock Street", "year": 2018}), NOW))
        owner = (await self.as_(self.owner).get("/api/v1/shelf")).json()
        kid = (await self.as_(self.kid).get("/api/v1/shelf")).json()
        self.assertEqual([c["key"] for c in owner["coming"]], ["movie:2"])
        self.assertEqual([c["key"] for c in kid["coming"]], ["movie:2"])
        self.assertEqual([c["title"] for c in owner["not_stored"]], ["Dock Street"])
        self.assertEqual(kid["not_stored"], [])  # can't request it: nothing to do with it


if __name__ == "__main__":
    unittest.main()

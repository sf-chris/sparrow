"""For you, fourth part: titles kept without downloading. Lists brought over
from Letterboxd, IMDb or pasted lines; To watch on a title page; their list;
and For you's setup when the catalogue or the model isn't connected yet."""

import asyncio
import time
import unittest
from unittest.mock import patch

from backend.agents import list_import as L
from backend.agents.recommendations import Feedback
from backend.models import SparrowConfig
import tests.test_recommendations as R
from tests.test_recommendations import NOW

LETTERBOXD_RATINGS = """Date,Name,Year,Letterboxd URI,Rating
2021-03-04,Harbour Heist,2010,https://boxd.it/a,5
2021-05-06,Night Precinct,2012,https://boxd.it/b,2.5
2022-01-02,Little Robot,2019,https://boxd.it/c,1
"""
LETTERBOXD_WATCHLIST = """Date,Name,Year,Letterboxd URI
2023-01-01,Gold Train,2012,https://boxd.it/d
"""
IMDB_RATINGS = """Const,Your Rating,Date Rated,Title,Original Title,URL,Title Type,IMDb Rating,Runtime (mins),Year
tt0000004,9,2020-02-02,The Long Con,The Long Con,https://imdb.com/t,Movie,7.4,110,2016
tt0000099,8,2020-02-03,Some Episode,Some Episode,https://imdb.com/e,TV Episode,7.0,40,2019
tt0000020,6,2020-02-04,Wild Coasts,Wild Coasts,https://imdb.com/w,TV Series,8.0,50,2016
"""


class ReadTests(unittest.TestCase):
    def test_letterboxd_ratings_become_loved_seen_and_didnt_like(self):
        rows = L.read(LETTERBOXD_RATINGS, "ratings.csv")
        self.assertEqual([(r.title, r.year, r.verdict) for r in rows],
                         [("Harbour Heist", 2010, "liked"), ("Night Precinct", 2012, "seen"),
                          ("Little Robot", 2019, "disliked")])
        self.assertEqual(rows[0].kind, "movie")
        self.assertGreater(rows[0].at, 0)  # when they rated it counts, not today
        self.assertEqual([r.verdict for r in L.read(LETTERBOXD_WATCHLIST, "watchlist.csv")], ["want"])

    def test_imdb_ratings_match_by_id_and_skip_episodes(self):
        rows = L.read(IMDB_RATINGS, "ratings.csv")
        self.assertEqual([(r.imdb, r.kind, r.verdict) for r in rows],
                         [("tt0000004", "movie", "liked"), ("tt0000020", "tv", "seen")])

    def test_pasted_lines_with_or_without_years(self):
        rows = L.read("Heat (1995)\nZodiac 2007\n- Blade Runner 2049\n1917\n\nThe Thing [1982]", verdict="want")
        self.assertEqual([(r.title, r.year) for r in rows],
                         [("Heat", 1995), ("Zodiac", 2007), ("Blade Runner 2049", 0), ("1917", 0), ("The Thing", 1982)])
        self.assertTrue(all(r.verdict == "want" for r in rows))


async def fetch(path, params):
    """The fixture catalogue, with IMDb ids for a few titles."""
    parts = path.strip("/").split("/")
    if parts[0] == "find":
        found = {"tt0000004": ("movie", 4), "tt0000020": ("tv", 20)}.get(parts[1])
        if not found:
            return {"movie_results": [], "tv_results": []}
        return {f"{found[0]}_results": [{"id": found[1]}]}
    return await R.fetch(path, params)


class ListTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = R.RecommendationTests.asyncSetUp
    asyncTearDown = R.RecommendationTests.asyncTearDown
    watch = R.RecommendationTests.watch

    async def settle(self):
        for _ in range(200):
            if (self.recs.row(self.owner["id"]).get("import") or {}).get("state") != "running":
                return
            await asyncio.sleep(0.02)

    async def test_a_list_brought_over_marks_their_taste_and_downloads_nothing(self):
        self.recs.catalog.fetch = fetch
        launched = []
        self.recs.soon = lambda user_id, why: launched.append(why)
        response = await self.client.post("/api/v1/recommendations/import",
                                          json={"text": LETTERBOXD_RATINGS, "filename": "ratings.csv"})
        self.assertEqual(response.status_code, 200)
        await self.settle()
        data = self.recs.row(self.owner["id"])["import"]
        self.assertEqual((data["state"], data["total"], data["matched"]), ("done", 3, 3))
        kinds = {(s.key, s.kind) for s in self.recs.signals(self.owner)}
        self.assertIn(("movie:1", "liked"), kinds)
        self.assertIn(("movie:2", "seen"), kinds)
        self.assertIn(("movie:30", "disliked"), kinds)
        self.assertEqual(self.service.store.get_jobs(), [])  # nothing requested, nothing downloads
        self.assertEqual(launched, ["their list"])  # one new set for all of it
        # IMDb by id; a watchlist is To watch.
        await self.client.post("/api/v1/recommendations/import", json={"text": IMDB_RATINGS, "filename": "imdb.csv"})
        await self.settle()
        await self.client.post("/api/v1/recommendations/import",
                               json={"text": LETTERBOXD_WATCHLIST, "filename": "watchlist.csv"})
        await self.settle()
        mine = (await self.client.get("/api/v1/recommendations/list")).json()
        marks = {t["key"]: t["verdict"] for t in mine["titles"]}
        self.assertEqual(marks["movie:4"], "liked")
        self.assertEqual(marks["tv:20"], "seen")
        self.assertEqual(marks["movie:40"], "want")
        self.assertEqual(marks["movie:30"], "disliked")  # what they didn't like is on their list too
        ratings = {t["key"]: (t["status"], t["rating"]) for t in mine["titles"]}
        self.assertEqual(ratings["movie:30"], ("watched", "disliked"))
        self.assertEqual(ratings["movie:1"], ("watched", "loved"))
        self.assertEqual(ratings["movie:40"], ("want", None))
        self.assertTrue(all(t["title"] for t in mine["titles"]))
        self.assertEqual(mine["counts"]["want"], 1)

    async def test_loved_and_to_watch_go_together(self):
        """What they thought and where they are with it are apart: Loved and
        To watch is a rewatch; taking one away leaves the other."""
        self.recs.catalog.fetch = fetch
        mark = lambda verdict, reason="": self.recs.feedback(  # noqa: E731
            self.owner["id"], Feedback(media_type="movie", tmdb_id=1, verdict=verdict, reason=reason))
        entry = lambda: next(t for t in self.recs.diary(self.owner)["titles"] if t["key"] == "movie:1")  # noqa: E731
        mark("liked")
        self.assertEqual((entry()["status"], entry()["rating"]), ("watched", "loved"))
        mark("want")
        self.assertEqual((entry()["status"], entry()["rating"]), ("want", "loved"))
        self.assertEqual(self.recs.verdict(self.owner["id"], "movie", 1), {"verdict": "want", "rating": "liked",
                                                                          "reason": ""})
        kinds = {s.kind for s in self.recs.signals(self.owner) if s.key == "movie:1"}
        self.assertEqual(kinds, {"liked", "wanted"})
        mark("clear")  # off To watch: still Loved, so watched
        self.assertEqual((entry()["status"], entry()["rating"]), ("watched", "loved"))
        mark("want")
        mark("unrate")  # the rating taken away: still To watch
        self.assertEqual((entry()["status"], entry()["rating"]), ("want", None))
        mark("disliked", "slow")
        self.assertEqual(self.recs.verdict(self.owner["id"], "movie", 1), {"verdict": "want", "rating": "disliked",
                                                                          "reason": "slow"})
        mark("dismiss", "dark")  # Not for me replaces a rating
        self.assertEqual(self.recs.verdict(self.owner["id"], "movie", 1), {"verdict": "dismiss", "rating": "",
                                                                          "reason": "dark"})
        mark("liked")  # and a rating replaces Not for me
        self.assertEqual((entry()["status"], entry()["rating"]), ("watched", "loved"))
        mark("remove")
        self.assertFalse(any(t["key"] == "movie:1" for t in self.recs.diary(self.owner)["titles"]))

    async def test_a_rating_replaces_an_older_mark_but_seen_doesnt(self):
        self.recs.catalog.fetch = fetch
        self.recs.soon = lambda *a: None
        self.recs.feedback(self.owner["id"], Feedback(media_type="movie", tmdb_id=1, verdict="dismiss"))
        self.recs.feedback(self.owner["id"], Feedback(media_type="movie", tmdb_id=2, verdict="liked"))
        await self.recs.import_list(self.owner["id"], LETTERBOXD_RATINGS, "ratings.csv")
        verdicts = {(s.key, s.kind) for s in self.recs.signals(self.owner)}
        self.assertIn(("movie:1", "liked"), verdicts)  # rated 5: replaces Not for me
        self.assertIn(("movie:2", "liked"), verdicts)  # rated 2.5 (seen) doesn't undo Liked it

    async def test_to_watch_from_a_title_page_counts_and_isnt_recommended(self):
        for n in (1, 2, 3):
            await self.watch("movie", n)
        await self.client.post("/api/v1/recommendations/feedback",
                               json={"media_type": "movie", "tmdb_id": 9, "verdict": "want"})
        self.assertIn(("movie:9", "wanted"), {(s.key, s.kind) for s in self.recs.signals(self.owner)})
        await self.recs.generate(self.owner["id"], use_agent=False)
        view = (await self.client.get("/api/v1/recommendations")).json()
        page = [p["key"] for p in view["titles"]] + [c["key"] for s in view["shelves"] for c in s["titles"]]
        self.assertNotIn("movie:9", page)
        mine = (await self.client.get("/api/v1/recommendations/list")).json()
        listed = {t["key"]: (t["verdict"], t["content"]) for t in mine["titles"]}
        self.assertEqual(listed["movie:9"], ("want", "not_stored"))
        # What they watched in Sparrow is on their list, stored.
        self.assertEqual(listed["movie:1"], (None, "stored"))
        # Downloaded later and started: still on their list, now stored and watching.
        await self.watch("movie", 9, finished=False, at=time.time() + 60)
        mine = (await self.client.get("/api/v1/recommendations/list")).json()
        entry = {t["key"]: t for t in mine["titles"]}["movie:9"]
        self.assertEqual((entry["verdict"], entry["content"], entry["status"]), ("want", "stored", "watching"))

    async def test_a_title_saved_from_find_is_named_on_their_list(self):
        # Lord of the Rings saved from Find showed as "Untitled": a searched
        # title was never fetched into the catalogue cache.
        await self.storage.save_config(SparrowConfig(tmdb_api_key="fixture-not-sent"))
        self.recs.catalog.fetch = fetch
        self.assertIsNone(self.recs.catalog.cached_title("movie:9"))
        await self.client.post("/api/v1/recommendations/feedback",
                               json={"media_type": "movie", "tmdb_id": 9, "verdict": "want"})
        mine = (await self.client.get("/api/v1/recommendations/list")).json()
        saved = next(t for t in mine["titles"] if t["key"] == "movie:9")
        self.assertEqual(saved["title"], R.CATALOGUE[("movie", 9)][0])
        self.assertTrue(saved["year"])
        # One saved before this: named when their list is next read.
        with self.recs.accounts.connect() as db:
            db.execute("INSERT INTO recommendation_feedback(user_id, media_type, tmdb_id, verdict, at, reason) "
                       "VALUES (?,?,?,?,?,?)", (self.owner["id"], "movie", 7, "want", NOW, ""))
        self.assertIsNone(self.recs.catalog.cached_title("movie:7"))
        mine = (await self.client.get("/api/v1/recommendations/list")).json()
        self.assertEqual(next(t for t in mine["titles"] if t["key"] == "movie:7")["title"],
                         R.CATALOGUE[("movie", 7)][0])

    async def test_setup_says_what_is_missing(self):
        config = self.storage.get_config()
        await self.storage.save_config(SparrowConfig())
        view = (await self.client.get("/api/v1/recommendations")).json()
        self.assertFalse(view["setup"]["catalogue"])
        self.assertTrue(view["setup"]["admin"])
        self.assertEqual(view["state"], "new")  # nothing is made without the catalogue
        refused = await self.client.post("/api/v1/recommendations/import", json={"text": "Heat (1995)"})
        self.assertEqual(refused.status_code, 503)
        await self.storage.save_config(config)
        with patch.object(self.recs, "model_ready", lambda: False):
            view = (await self.client.get("/api/v1/recommendations")).json()
        self.assertEqual(view["setup"], {"catalogue": True, "model": False, "admin": True})
        with patch.object(self.recs, "model_ready", lambda: True):
            self.assertTrue((await self.client.get("/api/v1/recommendations")).json()["setup"]["model"])


if __name__ == "__main__":
    unittest.main()

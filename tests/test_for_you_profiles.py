"""For you, second part: title profiles (the Cataloguer), awards, moods and
reasons, rows by description, theme pages, typed shelves, rows for two,
which rows land, and each person's page staying their own."""

import json
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backend.agents import ledger
from backend.agents import shelves as S
from backend.agents import taste as T
from backend.agents import themes as TH
from backend.agents import title_profiles as P
from backend.agents.models import SessionStatus
from backend.agents.recommendations import RowEvent
import tests.test_recommendations as R
from tests.test_recommendations import CATALOGUE, NOW, name, response, title

# Fixture dials by strand: crime is dark and tense, nature calm and
# comforting, children's animation light and funny; war and history films
# share crime's mood (the way past more of the same).
MOODS = {
    "Crime": [4, 3, 3, 4, 3, 2, 1, 2, 3, 2, 3, 2, 2],
    "Documentary": [1, 2, 2, 2, 1, 1, 2, 1, 3, 4, 1, 5, 4],
    "Animation": [1, 4, 1, 2, 1, 1, 5, 1, 3, 5, 1, 5, 3],
    "War": [4, 3, 3, 4, 3, 1, 1, 2, 4, 2, 2, 2, 3],
    "History": [4, 2, 4, 4, 2, 1, 1, 2, 4, 2, 2, 2, 3],
}
NEUTRAL = [3, 3, 3, 3, 3, 2, 2, 2, 3, 3, 2, 3, 3]


SHELVES = [{"id": "like:movie:1", "title": "Heists and hard cops"}, {"id": "row:2", "title": "Out west and at war"},
           {"id": "genre:Crime", "title": "Crime, oldest first"}, {"id": "row:1", "title": "Heists"}]


def fake_model(calls: list, leave_out: set = frozenset()):
    """A stand-in for the cheap model: profiles from the fixture's strands."""

    async def call(system, prompt, schema):
        calls.append(prompt)
        rows = []
        for line in prompt.splitlines()[1:]:
            key = line.split(" | ")[0]
            if key in leave_out:
                continue
            kind, number = key.split(":")
            label, genres, themes, *_ = CATALOGUE[(kind, int(number))]
            d = next((MOODS[g] for g in genres if g in MOODS), NEUTRAL)
            rows.append({"id": key, "d": d, "vibe": ["gritty" if d[0] >= 4 else "calm"], "subjects": themes[:2],
                         "setting": [], "best_for": "a night in", "feel": f"{label} feels like a fixture.",
                         "known": True, "flags": ["true_story"] if "corruption" in themes else []})
        return {"titles": rows}, {"input_tokens": 1200, "output_tokens": 600}

    return lambda key, model, effort: call


class ProfileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.profiles = P.Profiles(Path(self.temp.name) / "taste.sqlite3")
        self.titles = {f"{k}:{n}": title(k, n) for k, n in CATALOGUE}

    async def asyncTearDown(self):
        self.temp.cleanup()

    async def test_profiles_are_written_once_in_batches_within_the_allowance(self):
        calls, recorded = [], []
        cataloguer = P.Cataloguer(self.profiles, fake_model(calls)("", "", ""), "glm-5.3-flash", allowance=1.0,
                                  record=lambda *a: recorded.append(a))
        wrote = await cataloguer.ensure(self.titles)
        self.assertEqual(wrote, len(self.titles))
        self.assertEqual(len(calls), -(-len(self.titles) // P.BATCH))  # batches of twenty
        self.assertTrue(all(len(c.splitlines()) - 1 <= P.BATCH for c in calls))
        self.assertEqual(sum(r[3] for r in recorded), len(self.titles))  # the ledger hears of each batch
        day = self.profiles.day()
        self.assertEqual(day["titles"], len(self.titles))
        self.assertGreater(day["dollars"], 0)
        # Written once: asking again costs nothing.
        self.assertEqual(await cataloguer.ensure(self.titles), 0)
        self.assertEqual(len(calls), -(-len(self.titles) // P.BATCH))
        crime = self.profiles.written(["movie:1"])["movie:1"]
        self.assertEqual(crime.dials["dark"], 4.0)
        self.assertTrue(crime.known)
        self.assertFalse(crime.estimated)

    async def test_the_allowance_and_titles_the_model_keeps_missing(self):
        calls = []
        stingy = P.Cataloguer(self.profiles, fake_model(calls)("", "", ""), "glm-5.3-flash", allowance=0.0)
        self.assertEqual(await stingy.ensure(self.titles), 0)  # past the day's allowance: estimates serve
        self.assertEqual(calls, [])
        some = dict(list(self.titles.items())[:5])
        forgetful = P.Cataloguer(self.profiles, fake_model(calls, leave_out={"movie:1"})("", "", ""), "glm-5.3-flash")
        for _ in range(P.TRIES):
            await forgetful.ensure(some)
        self.assertNotIn("movie:1", self.profiles.wanting(some))  # left out three times: keeps its estimate
        self.assertEqual(self.profiles.get(some)["movie:1"].estimated, True)

    async def test_an_answer_cut_short_is_asked_again_in_halves(self):
        sizes = []

        async def call(system, prompt, schema):
            n = len(prompt.splitlines()) - 1
            sizes.append(n)
            if n > 10:
                raise ValueError("The answer stopped early (max_tokens).")
            return await fake_model([])("", "", "")(system, prompt, schema)

        cataloguer = P.Cataloguer(self.profiles, call, "glm-5.3-flash")
        batch = dict(list(self.titles.items())[:20])
        self.assertEqual(await cataloguer.ensure(batch), 20)
        self.assertEqual(sizes, [20, 10, 10])

    async def test_a_busy_provider_is_tried_once_more(self):
        tries = []

        async def call(system, prompt, schema):
            tries.append(1)
            if len(tries) == 1:
                raise ConnectionError("busy")
            return await fake_model([])("", "", "")(system, prompt, schema)

        cataloguer = P.Cataloguer(self.profiles, call, "glm-5.3-flash")
        cataloguer.pause = 0
        self.assertEqual(await cataloguer.ensure(dict(list(self.titles.items())[:3])), 3)
        self.assertEqual(len(tries), 2)

    def test_read_answer_keeps_only_what_was_asked_and_clamps(self):
        batch = {"movie:1": self.titles["movie:1"]}
        found = P.read_answer({"titles": [
            {"id": "movie:1", "d": [9, 0, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3, 3], "vibe": ["Gritty ", "gritty"],
             "subjects": ["Heists"], "feel": "x" * 300, "known": True, "flags": ["true_story", "nonsense"]},
            {"id": "movie:999", "d": [3] * 13, "vibe": [], "subjects": [], "feel": "", "known": False},
            {"id": "movie:1", "d": [1] * 13, "vibe": [], "subjects": [], "feel": "", "known": False},
        ]}, batch)
        self.assertEqual(list(found), ["movie:1"])
        p = found["movie:1"]
        self.assertEqual((p.dials["dark"], p.dials["pace"]), (5.0, 1.0))
        self.assertEqual(p.vibe, ["gritty"])
        self.assertEqual(p.flags, ["true_story"])
        self.assertLessEqual(len(p.feel), 120)

    def test_estimates_from_genres_without_a_model(self):
        horror = P.estimate(T.Title("movie", 1, "Fog", genres=["Horror"], certification="R"))
        comedy = P.estimate(T.Title("tv", 2, "Desk", genres=["Comedy"], keywords=["sitcom"]))
        kids = P.estimate(T.Title("movie", 3, "Pup", genres=["Animation", "Family"], certification="G"))
        self.assertGreaterEqual(horror.dials["scary"], 4)
        self.assertGreaterEqual(comedy.dials["funny"], 4.5)
        self.assertLess(kids.dials["dark"], 1.5)
        self.assertIn("made_for_kids", kids.flags)
        self.assertTrue(horror.estimated)

    async def test_awards_come_from_wikidata_weekly(self):
        pairs = "movie,tv,a,won\n" + "\n".join(
            [f"{n},,http://www.wikidata.org/entity/Q1,1" for n in range(1, 120)]
            + ["7,,http://www.wikidata.org/entity/Q2,0", "7,,http://www.wikidata.org/entity/Q3,1",
               ",20,http://www.wikidata.org/entity/Q4,1"])
        labels = ("a,label\nhttp://www.wikidata.org/entity/Q1,Academy Award for Best Picture\n"
                  "http://www.wikidata.org/entity/Q2,Golden Globe Award for Best Actor\n"
                  "http://www.wikidata.org/entity/Q3,Golden Raspberry Award for Worst Picture\n"
                  "http://www.wikidata.org/entity/Q4,Primetime Emmy Award for Outstanding Drama Series\n")
        asked = []

        async def fetch(query):
            asked.append(query)
            return pairs if "?won" in query else labels

        awards = P.Awards(self.profiles, fetch)
        self.assertTrue(awards.due())
        self.assertGreater(await awards.refresh(), 100)
        found = self.profiles.awards(["movie:7", "tv:20", "movie:500"])
        self.assertEqual(found["movie:7"], {"wins": ["Oscar"], "nominations": ["Golden Globe"]})  # no Razzies
        self.assertEqual(found["tv:20"]["wins"], ["Emmy"])
        self.assertNotIn("movie:500", found)
        self.assertFalse(awards.due())
        # Nothing about the household goes out: two fixed queries.
        self.assertEqual(len(asked), 2)
        # A broken answer keeps what's known.
        awards.fetch = AsyncMock(return_value="movie,tv,a,won\n")
        self.assertEqual(await awards.refresh(force=True), 0)
        self.assertIn("movie:7", self.profiles.awards(["movie:7"]))
        # Offline: tried again hours later, not every check.
        awards.fetch = AsyncMock(side_effect=OSError("offline"))
        self.assertEqual(await awards.refresh(force=True), 0)
        self.assertFalse(awards.due(time.time() + 3600))
        self.assertTrue(awards.due(time.time() + 8 * 86400))


class MoodTests(unittest.TestCase):
    def setUp(self):
        self.titles = {f"{k}:{n}": title(k, n) for k, n in CATALOGUE}
        self.profiles = {}
        for key, t in self.titles.items():
            d = next((MOODS[g] for g in t.genres if g in MOODS), NEUTRAL)
            self.profiles[key] = P.Profile(key, dict(zip(P.NAMES, map(float, d))), subjects=t.keywords[:2],
                                           flags=["true_story"] if "corruption" in t.keywords else [])

    def test_moods_come_from_what_they_like_and_reasons_set_limits(self):
        signals = [T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3, 5)]
        signals.append(T.Signal("movie", 9, "disliked", NOW, reason="dark"))
        taste = T.build_taste(signals, self.titles, NOW, profiles=self.profiles)
        self.assertAlmostEqual(taste.tone["dark"]["mean"], 4.0)
        self.assertIn("dark", P.tone_words(taste))
        self.assertEqual(taste.limits, {"dark": {"max": 3.5}})  # too dark at 4: a little below that
        darker = P.Profile("movie:99", {**self.profiles["movie:4"].dials, "dark": 5.0})
        self.assertEqual(T.over_limits(darker, taste), 1.5)
        s = T.score(self.titles["movie:4"], taste, profile=darker)
        self.assertFalse(S.suitable(s, taste))  # well past what they said
        # Tone counts in the score: same genres, a lighter mood fits less.
        light = P.Profile("movie:98", dict(zip(P.NAMES, map(float, MOODS["Animation"]))))
        self.assertGreater(T.tone_fit(self.profiles["movie:4"], taste), T.tone_fit(light, taste))

    def test_the_set_matches_the_languages_they_watch(self):
        taste = T.build_taste([T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3, 5)], self.titles, NOW,
                              profiles=self.profiles)
        taste.foreign_share = 0.8  # four in five of what they like isn't in English
        english = [T.score(t, taste, profile=self.profiles[k]) for k, t in self.titles.items() if k.startswith("movie")]
        foreign = []
        for n, s in enumerate(english[:15]):
            t = T.Title.from_dict({**s.title.to_dict(), "tmdb_id": 900 + n, "language": "fr", "directors": [f"Réal {n}"],
                                   "collection_id": 0})
            foreign.append(T.Scored(t, s.score - 0.2, s.fit, [], {}))  # each a little behind its English twin
        chosen = T.slate(english + foreign, 12, taste=taste)
        self.assertLessEqual(sum(s.title.language == "en" for s in chosen), 4)  # calibrated: about their share
        self.assertLessEqual(sum(s.title.language == "en" for s in chosen[:6]), 2)  # at every length

    def test_rows_by_description(self):
        with self.assertRaisesRegex(ValueError, "unknown genre"):
            TH.Query.read({"genres": ["Crimes"]})
        with self.assertRaisesRegex(ValueError, "unknown dial"):
            TH.Query.read({"dials": {"gloom": [4, 5]}})
        with self.assertRaisesRegex(ValueError, "describe the row"):
            TH.Query.read({"kind": "movie"})
        q = TH.Query.read({"genres": ["Crime"], "dials": {"dark": ">=4"}, "themes": ["heists"], "flags": ["true_story"]})
        self.assertEqual(q.dials, {"dark": [4.0, 5.0]})
        self.assertIn("about heists", q.words())
        taste = T.build_taste([T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3, 5)], self.titles, NOW,
                              profiles=self.profiles)
        pool = [T.score(t, taste, profile=self.profiles[k]) for k, t in self.titles.items()]
        found = TH.run(q, pool)
        self.assertTrue(found)
        for s in found:  # crime, dark, about a heist ("heist" matches "heists"), true story
            self.assertIn("Crime", s.title.genres)
            self.assertIn("heist", s.title.keywords)
            self.assertIn("corruption", s.title.keywords)
        self.assertEqual([s.key for s in found], [s.key for s in sorted(found, key=lambda s: -s.score)])
        self.assertEqual(TH.Query.read(q.to_dict()), q)  # stored and read back the same

    def test_micro_genres_cross_their_moods_with_their_genres_and_subjects(self):
        signals = [T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3, 5, 9, 10)]
        taste = T.build_taste(signals, self.titles, NOW, profiles=self.profiles)
        pool = [T.score(t, taste, profile=self.profiles[k]) for k, t in self.titles.items()
                if k not in {s.key for s in signals}]
        rows = TH.micro_rows([s for s in pool if S.suitable(s, taste)], taste, self.profiles, {}, "both")
        names = [r.title for r in rows]
        self.assertTrue(any(n.startswith("Dark ") for n in names), names)
        for row in rows:
            self.assertGreaterEqual(len(row.items), S.FEWEST)
            for s in row.items:
                self.assertTrue(TH.matches(s, row.query))


class PageTests(unittest.IsolatedAsyncioTestCase):
    """The whole run: profiles, rows and theme pages through the API."""

    asyncSetUp = R.RecommendationTests.asyncSetUp
    asyncTearDown = R.RecommendationTests.asyncTearDown
    watch = R.RecommendationTests.watch

    async def setup_viewer(self, user=None, numbers=(1, 2, 3, 5)):
        self.calls = []
        self.recs.model_call = fake_model(self.calls)
        for n in numbers:
            await self.watch("movie", n, user=user)

    async def test_a_set_with_profiles_moods_and_theme_pages(self):
        await self.setup_viewer()
        began = time.time()
        data = await self.recs.generate(self.owner["id"], use_agent=False)
        self.assertEqual(data["source"], "scored")
        self.assertTrue(self.calls)  # the Cataloguer wrote profiles before the set
        self.assertIn("dark", data["tone"])
        written = self.recs.profiles.written(["movie:1", "movie:4"])
        self.assertEqual(set(written), {"movie:1", "movie:4"})
        with ledger._db(self.service.store) as db:
            rows = db.execute("SELECT phase, cost FROM ledger_calls WHERE phase='cataloguer'").fetchall()
        self.assertTrue(rows)  # its cost is in the ledger
        view = (await self.client.get("/api/v1/recommendations")).json()
        page = [p["key"] for p in view["titles"]] + [c["key"] for s in view["shelves"] for c in s["titles"]]
        self.assertEqual(len(page), len(set(page)))
        themed = [s for s in view["shelves"] if s.get("theme")]
        self.assertTrue(themed, [s["id"] for s in view["shelves"]])
        # A theme page is read, not made, when it's opened: fast.
        start = time.perf_counter()
        theme = (await self.client.get(f"/api/v1/recommendations/theme/{themed[0]['theme']}")).json()
        self.assertLess(time.perf_counter() - start, 0.25)
        self.assertEqual(theme["rows"][0]["id"], "top")
        keys = [c["key"] for r in theme["rows"] for c in r["titles"]]
        self.assertEqual(len(keys), len(set(keys)))  # each title once on the page
        for row in theme["rows"]:
            self.assertGreaterEqual(len(row["titles"]), S.FEWEST)
        self.assertTrue(all("dials" in c and "score" in c for r in theme["rows"] for c in r["titles"]))
        watched = {"movie:1", "movie:2", "movie:3", "movie:5"}
        self.assertFalse(watched & set(keys))
        missing = await self.client.get("/api/v1/recommendations/theme/not-a-theme")
        self.assertEqual(missing.status_code, 404)
        self.assertLess(time.time() - began, 30)

    async def test_reasons_their_words_and_their_own_shelves(self):
        await self.setup_viewer()
        await self.recs.generate(self.owner["id"], use_agent=False)
        with patch.object(self.recs, "launch") as launch:
            said = await self.client.post("/api/v1/recommendations/feedback", json={
                "media_type": "movie", "tmdb_id": 4, "verdict": "disliked", "reason": "dark"})
            self.assertEqual(said.status_code, 200)
            note = await self.client.put("/api/v1/recommendations/taste", json={"note": "More heists, fewer cops."})
            self.assertEqual(note.json()["note"], "More heists, fewer cops.")
            added = await self.client.post("/api/v1/recommendations/prompts", json={"text": "heists with a twist"})
            prompt = added.json()["prompts"][0]
            self.assertFalse(prompt["ready"])
            self.assertTrue(launch.called)  # a new set, to make their shelf
        verdict = (await self.client.get("/api/v1/recommendations/verdict/movie/4")).json()
        self.assertEqual(verdict, {"verdict": "", "rating": "disliked", "reason": "dark"})
        work = await self.recs.prepare(self.owner, self.recs.row(self.owner["id"]))
        self.assertEqual(work["taste"].limits, {"dark": {"max": 3.5}})
        picks = [{"id": k, "title": name(k), "reason": "Crime, like what you watched"}
                 for k in ("movie:6", "movie:9", "movie:10", "movie:11", "movie:12", "movie:13")]
        calls = [
            response("taste", {}),
            response("candidates", {}),
            response("shelves", {}),
            response("row", {"query": {"genres": ["Crime"], "themes": ["heists"]}, "name": "Heists"}),
            response("row", {"query": {"genres": ["Western", "War", "History"]}, "name": "Out west and at war",
                             "broadens": True}),
            # Refused: their shelf isn't given a row, and no next interests.
            response("finish", {"persona": "You like heists.", "picks": picks, "interests": [], "shelves": SHELVES}),
            response("finish", {"persona": "You like heists.", "picks": picks, "shelves": SHELVES,
                                "interests": [{"name": "Westerns with a case", "query": {"genres": ["Western"]}},
                                              {"name": "War-time heists", "query": {"genres": ["War"], "themes": ["heist"]}}],
                                "their_shelves": [{"prompt_id": prompt["id"], "row": "row:1", "title": "Twisty heists"}]}),
        ]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        real = S.build

        def build(scored, taste, *args, **kwargs):
            crime = sorted((s for s in scored if "Crime" in s.title.genres and not s.follows), key=lambda s: s.title.year)
            return [s for s in real(scored, taste, *args, **kwargs) if s.id == "like:movie:1"] + [
                S.Shelf("genre:Crime", "More crime", "genre", "their genre", crime)]

        with patch("backend.agents.recommendations.S.build", build):
            data = await self.recs.generate(self.owner["id"])
        sessions = [x for x in self.service.store.get_sessions() if x.agent.value == "recommender"]
        self.assertEqual(data["source"], "agent", [(x.close_reason, x.wake_reason, [str(b.get("content"))[:300]
            for m in x.messages if isinstance(m.get("content"), list) for b in m["content"]
            if b.get("type") == "tool_result"]) for x in sessions])
        session = self.service.store.get_session(data["session_id"])
        self.assertEqual(session.status, SessionStatus.CLOSED)
        results = [b["content"] for m in session.messages if isinstance(m.get("content"), list)
                   for b in m["content"] if b.get("type") == "tool_result"]
        taste = json.loads(results[0])
        self.assertEqual(taste["in_their_own_words"], "More heists, fewer cops.")
        self.assertEqual(taste["shelves_they_asked_for"][0]["asked_for"], "heists with a twist")
        self.assertIn("too dark", taste["turned_down_because"][0])
        refusal = next(r for r in results if "Not saved" in r)
        self.assertIn("shelf they asked for", refusal)
        self.assertIn("next interests", refusal)
        stored = self.recs.row(self.owner["id"])
        self.assertEqual(stored["prompts"][0]["name"], "Twisty heists")
        self.assertEqual(stored["prompts"][0]["query"], {"genres": ["Crime"], "themes": ["heists"]})
        self.assertEqual([i["name"] for i in stored["interests"]], ["Westerns with a case", "War-time heists"])
        shelf = next(s for s in data["shelves"] if s["id"] == f"prompt:{prompt['id']}")
        self.assertEqual(shelf["title"], "Twisty heists")
        # The next set rebuilds their shelf from its query, without the agent.
        again = await self.recs.generate(self.owner["id"], use_agent=False)
        self.assertIn(f"prompt:{prompt['id']}", [s["id"] for s in again["shelves"]])
        self.assertTrue((await self.client.get("/api/v1/recommendations")).json()["prompts"][0]["ready"])
        removed = await self.client.delete(f"/api/v1/recommendations/prompts/{prompt['id']}")
        self.assertEqual(removed.json()["prompts"], [])

    async def test_the_agent_names_titles_it_knows_and_the_catalogue_checks_them(self):
        await self.setup_viewer()
        picks = [{"id": k, "title": name(k), "reason": "Crime, like what you watched"}
                 for k in ("movie:14", "movie:6", "movie:17", "movie:11", "movie:12")]
        picks.append({"id": "movie:44", "title": "Salt Road", "reason": "A heist out west"})
        calls = [
            response("taste", {}),
            response("recall", {"titles": [{"title": "Salt Road", "year": 2015, "kind": "film"},
                                           {"title": "A Film Nobody Made", "year": 2019, "kind": "film"},
                                           {"title": "Harbour Heist", "year": 2010, "kind": "film"}]}),
            response("recall", {"titles": [{"title": "Vault", "kind": "film"}]}),
            response("finish", {"persona": "You like heists.", "picks": picks, "interests": R.INTERESTS,
                                "shelves": []}),
        ]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        with patch("backend.agents.recommendations.S.build", lambda *a, **k: []):
            data = await self.recs.generate(self.owner["id"])
        self.assertEqual(data["source"], "agent")
        self.assertIn("movie:44", [p["key"] for p in data["picks"]])  # named, real, and theirs to see
        session = self.service.store.get_session(data["session_id"])
        results = [b["content"] for m in session.messages if isinstance(m.get("content"), list)
                   for b in m["content"] if b.get("type") == "tool_result"]
        recalled = json.loads(results[1])
        self.assertEqual([b["id"] for b in recalled["found"]], ["movie:44"])
        self.assertEqual(recalled["not_in_the_catalogue"], ["A Film Nobody Made"])
        self.assertEqual(recalled["already_watched_or_turned_down"], ["Harbour Heist"])
        self.assertIn("once for this set", results[2])

    async def test_rows_for_two_only_when_both_choose_each_other(self):
        other = self.accounts.create_user("bee", "fixture-password-123", "Bee Keeper",
                                          invitation=self.accounts.invite("viewer", []))
        await self.setup_viewer()
        await self.setup_viewer(user=other, numbers=(1, 9, 10, 11))
        with patch.object(self.recs, "launch"):
            await self.client.put("/api/v1/recommendations/settings",
                                  json={"cadence": "daily", "kinds": "both", "together": [other["id"], "nobody"]})
        people = (await self.client.get("/api/v1/recommendations/people")).json()["people"]
        self.assertEqual(people, [{"id": other["id"], "name": "Bee Keeper", "together": True, "mutual": False}])
        data = await self.recs.generate(self.owner["id"], use_agent=False)
        self.assertNotIn("blend", [s["kind"] for s in data["shelves"]])  # only one of them chose it
        self.recs.update(other["id"], settings={"cadence": "daily", "kinds": "both", "together": [self.owner["id"]]})
        data = await self.recs.generate(self.owner["id"], use_agent=False)
        blend = next(s for s in data["shelves"] if s["kind"] == "blend")
        self.assertEqual(blend["title"], "For you and Bee")
        theirs = {f"movie:{n}" for n in (1, 9, 10, 11)}
        self.assertFalse(theirs & {c["key"] for c in blend["titles"]})  # nothing either has watched

    async def test_which_rows_land_counts_once_per_set_and_per_person(self):
        other = self.accounts.create_user("cat", "fixture-password-123", "Cat",
                                          invitation=self.accounts.invite("viewer", []))
        await self.setup_viewer()
        data = await self.recs.generate(self.owner["id"], use_agent=False)
        shelf = data["shelves"][0]
        events = [{"shelf": shelf["id"], "kind": "ignored", "action": "seen"},
                  {"shelf": shelf["id"], "kind": "ignored", "action": "seen"},
                  {"shelf": shelf["id"], "kind": "ignored", "action": "open"},
                  {"shelf": "made-up", "kind": "like", "action": "seen"}]
        counted = await self.client.post("/api/v1/recommendations/events", json={"events": events})
        self.assertEqual(counted.json(), {"counted": 2})
        self.assertEqual(self.recs.row_stats(self.owner["id"]), {shelf["kind"]: {"seen": 1, "opened": 1}})
        self.assertEqual(self.recs.row_stats(other["id"]), {})
        again = await self.client.post("/api/v1/recommendations/events", json={"events": events})
        self.assertEqual(again.json(), {"counted": 0})  # the same set: already counted
        # Kinds that get opened rise, sampled so others keep a chance.
        rows = [S.Shelf("a", "A", "like", ""), S.Shelf("b", "B", "popular", ""), S.Shelf("c", "C", "micro", "")]
        stats = {"micro": {"seen": 20, "opened": 15}, "popular": {"seen": 20, "opened": 1}}
        firsts = [self.recs.by_interest(rows, stats, random.Random(n))[1].kind for n in range(40)]
        self.assertGreater(firsts.count("micro"), 35)
        self.assertEqual(self.recs.by_interest(rows, stats)[0].kind, "like")  # the closest row stays first

    async def test_each_person_has_their_own_page(self):
        other = self.accounts.create_user("dee", "fixture-password-123", "Dee",
                                          invitation=self.accounts.invite("viewer", []))
        await self.setup_viewer()
        await self.setup_viewer(user=other, numbers=(1, 2, 3, 5))
        await self.client.post("/api/v1/recommendations/feedback", json={
            "media_type": "movie", "tmdb_id": 4, "verdict": "disliked", "reason": "dark"})
        mine = await self.recs.generate(self.owner["id"], use_agent=False)
        theirs = await self.recs.generate(other["id"], use_agent=False)
        work = await self.recs.prepare(other, self.recs.row(other["id"]))
        self.assertEqual(work["taste"].limits, {})  # my "too dark" isn't theirs
        self.assertNotIn("movie:4", [p["key"] for p in mine["picks"]])
        mine_ready = set(self.recs.themes_ready(self.owner["id"]))
        self.assertTrue(mine_ready)
        self.assertTrue(set(self.recs.themes_ready(other["id"])))
        # Theme pages are stored per person.
        some = next(iter(mine_ready))
        self.assertIsNotNone(self.recs.theme(self.owner["id"], some))
        self.assertIsNone(self.recs.theme(other["id"], "no-such-theme"))

    async def test_the_moment_rows_and_a_quiet_household_costs_nothing(self):
        await self.setup_viewer()
        data = await self.recs.generate(self.owner["id"], use_agent=False)
        view = (await self.client.get("/api/v1/recommendations")).json()
        short = view["context"].get("short", [])
        self.assertGreaterEqual(len(short), S.FEWEST)
        page = {p["key"] for p in view["titles"]} | {c["key"] for s in view["shelves"] for c in s["titles"]}
        self.assertFalse(page & {c["key"] for c in short})  # not repeating the page
        for card in short:
            t = self.recs.catalog.cached_title(card["key"])
            self.assertLessEqual(t.runtime, 100)
        # Nobody looks at a set: no new one, however much happens.
        self.recs.update(self.owner["id"], visited_at=0)
        await self.watch("movie", 6)
        self.assertFalse(self.recs.due(self.owner, self.recs.row(self.owner["id"]), data["generated_at"] + 8 * 86400))


if __name__ == "__main__":
    unittest.main()

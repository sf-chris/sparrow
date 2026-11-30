"""For you, third part: reaching past more of the same, and what it costs.

New releases from every genre and Wildcards (the best loved of what someone
never watches) on every page, moving on daily without a model call; one
download not closing the page in; a new set only once enough has changed
or they ask; and the household's monthly allowance."""

import unittest
from datetime import date, timedelta
from unittest.mock import AsyncMock, patch

from backend.agents import ledger
from backend.agents import shelves as S
from backend.agents import taste as T
from backend.agents import title_profiles as P
from backend.agents.recommendations import DAY, Feedback
import tests.test_recommendations as R
from tests.test_for_you_profiles import fake_model
from tests.test_recommendations import NOW, title

TODAY = date.fromtimestamp(NOW)


def made(key, genres, released, votes=2000, rating=7.6, language="en", certification=""):
    """A title of the fixture's shape with the facts a test needs."""
    kind, number = key.split(":")
    return T.Title(kind, int(number), f"Title {number}", released[:4], genres, released=released, votes=votes,
                   rating=rating, language=language, certification=certification)


def genres_of(key):
    kind, number = key.split(":")
    return title(kind, int(number)).genres


def scored(t, taste, sources, score=0.5):
    s = T.score(t, taste, 0.0, [], NOW)
    s.score, s.sources = score, sources
    return s


class ReachTests(unittest.TestCase):
    def crime(self):
        titles = {f"{k}:{n}": title(k, n) for k, n in R.CATALOGUE}
        signals = [T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3, 5, 9, 10)]
        return T.build_taste(signals, titles, NOW), titles

    def test_wildcards_come_from_what_they_never_watch_and_change_each_set(self):
        taste, titles = self.crime()
        axes = S.wild_axes(taste, titles, TODAY, "viewer:1")
        genres = [a.genre for a in axes if a.genre]
        self.assertEqual(len(genres), 4)
        self.assertFalse({"Crime", "Thriller", "Drama"} & set(genres))  # not what they watch
        self.assertTrue(any(a.language for a in axes))  # a language they don't
        self.assertTrue(any(a.years and a.years[0] < 2000 for a in axes))  # and an older decade
        self.assertEqual(axes, S.wild_axes(taste, titles, TODAY, "viewer:1"))  # one set: the same
        others = {tuple(a.id for a in S.wild_axes(taste, titles, TODAY, f"viewer:{n}")) for n in range(2, 8)}
        self.assertGreater(len(others), 1)  # another day: others
        # Nothing they turned down, and nothing a family shouldn't get.
        taste.avoid = {"genres": {"Western": 0.6}}
        taste.kids_share = 0.5
        for n in range(20):
            got = {a.genre for a in S.wild_axes(taste, titles, TODAY, f"family:{n}")}
            self.assertFalse(got & {"Western", "Horror", "War"})

    def test_a_wildcard_row_is_loved_titles_outside_their_genres_taking_turns(self):
        taste, titles = self.crime()
        axes = [S.Axis("genre:Western", "westerns", genre="Western"), S.Axis("language:ko", "Korean", language="ko")]
        old = (TODAY - timedelta(days=3000)).isoformat()
        pool = [scored(made(f"movie:{900 + n}", ["Western"], old), taste, ["wild:genre:Western"]) for n in range(6)]
        pool += [scored(made(f"movie:{920 + n}", ["Comedy"], old, language="ko"), taste, ["wild:language:ko"])
                 for n in range(6)]
        pool += [scored(made("movie:950", ["Western"], old, rating=6.4), taste, ["wild:genre:Western"]),  # not loved
                 scored(made("movie:951", ["Crime"], old), taste, ["wild:language:ko"]),  # their own genre
                 scored(made("movie:952", ["Family", "Western"], old), taste, ["wild:genre:Western"]),  # children's
                 scored(made("movie:953", ["Western"], old), taste, ["similar"])]  # not a wildcard
        row = S.wild(pool, taste, "both", axes)
        keys = [s.key for s, _ in row]
        self.assertEqual(len(keys), 12)
        self.assertFalse({"movie:950", "movie:951", "movie:952", "movie:953"} & set(keys))
        self.assertEqual([a.id for _, a in row[:4]],
                         ["genre:Western", "language:ko", "genre:Western", "language:ko"])  # turns
        # A reason names where it's from; series keep sci-fi and fantasy together.
        self.assertEqual(S.wild_label(axes[0], row[0][0].title), "Westerns")
        fantasy = S.Axis("genre:Fantasy", "fantasy", genre="Fantasy")
        self.assertEqual(S.wild_label(fantasy, made("tv:5", ["Fantasy"], old)), "Sci-fi & fantasy")
        # One nearly everyone has seen goes to the back of its turn.
        famous = scored(made("movie:960", ["Western"], (TODAY - timedelta(days=9000)).isoformat(), votes=40000,
                             rating=8.6), taste, ["wild:genre:Western"])
        row = S.wild([famous, *pool], taste, "both", axes[:1])
        self.assertNotEqual(row[0][0].key, "movie:960")
        # An award winner leads its turn (fans inflate some series' ratings).
        won = {"movie:905": {"wins": ["Academy Award for Best Picture"], "nominations": []}}
        self.assertEqual(S.wild(pool, taste, "both", axes[:1], awards=won)[0][0].key, "movie:905")

    def test_a_short_wildcard_pool_is_filled_from_loved_titles_outside_their_genres(self):
        taste, _ = self.crime()
        old = (TODAY - timedelta(days=3000)).isoformat()
        axes = [S.Axis("genre:Western", "westerns", genre="Western")]
        found = [scored(made(f"movie:{900 + n}", ["Western"], old), taste, ["wild:genre:Western"]) for n in range(3)]
        others = [scored(made(f"movie:{930 + n}", [g], old), taste, ["tone"])
                  for n, g in enumerate(["Music", "Documentary", "Animation", "Music", "Documentary", "Animation",
                                         "History", "History"])]
        theirs = [scored(made("movie:950", ["Crime"], old), taste, ["tone"])]  # their own genre: never
        row = S.wild(found + others + theirs, taste, "both", axes)
        keys = [s.key for s, _ in row]
        self.assertGreaterEqual(len(keys), 10)
        self.assertNotIn("movie:950", keys)
        self.assertEqual(row[0][1].id, "genre:Western")  # the day's own axes first
        self.assertIn("Wildcard", "Wildcard · " + S.wild_label(row[3][1], row[3][0].title))

    def test_a_comedy_fans_change_of_pace_isnt_grim(self):
        taste, _ = self.crime()
        light = {n: {"mean": 3.0, "spread": 0.8, "weight": 0.3} for n in P.NAMES}
        light.update(dark={"mean": 1.6, "spread": 0.4, "weight": 1.2}, violence={"mean": 1.3, "spread": 0.3,
                                                                                   "weight": 1.2})
        taste.tone = light
        old = (TODAY - timedelta(days=3000)).isoformat()
        axes = [S.Axis("genre:Western", "westerns", genre="Western")]

        def western(number, dark, violence):
            s = scored(made(f"movie:{number}", ["Western"], old), taste, ["wild:genre:Western"])
            s.profile = P.Profile(s.key, {**{n: 3 for n in P.NAMES}, "dark": dark, "violence": violence,
                                          "funny": 3, "comfort": 3})
            return s

        grim, gentle = western(970, 4.5, 4.5), western(971, 2.0, 2.0)
        self.assertTrue(S.too_heavy(grim, taste))
        self.assertFalse(S.too_heavy(gentle, taste))
        self.assertEqual([s.key for s, _ in S.wild([grim, gentle], taste, "both", axes)], ["movie:971"])

    def test_new_releases_span_every_genre_within_the_hard_rules(self):
        taste, titles = self.crime()
        recent = (TODAY - timedelta(days=40)).isoformat()
        # Each with something of theirs: a genre they watch (crime, thrillers) beside its own.
        pool = [scored(made(f"movie:{800 + n}", ["Action", "Crime"], recent), taste, ["fresh"], 0.9 - n / 100)
                for n in range(8)]
        pool += [scored(made(f"movie:{820 + n}", [g, "Thriller"], recent), taste, ["fresh"], 0.5)
                 for n, g in enumerate(["Comedy", "Horror", "Romance", "Documentary", "Music", "Western", "War"])]
        pool += [scored(made("movie:840", ["Comedy", "Crime"], (TODAY - timedelta(days=400)).isoformat()), taste,
                        ["fresh"]),
                 scored(made("movie:841", ["Family", "Animation", "Crime"], recent), taste, ["fresh"]),
                 scored(made("movie:842", ["Comedy", "Crime"], recent, votes=20, rating=4.0), taste, ["fresh"]),
                 scored(made("movie:843", ["Comedy", "Crime"], recent), taste, ["popular"]),
                 scored(made("movie:844", ["Comedy", "Crime"], recent), taste, ["similar"]),
                 scored(made("movie:845", ["Romance"], recent), taste, ["fresh"])]  # nothing of theirs
        row = S.fresh(pool, taste, "both", TODAY)
        keys = [s.key for s in row]
        self.assertIn("movie:843", keys)  # this week's popular, when it's new
        self.assertFalse({"movie:840", "movie:841", "movie:842", "movie:844"} & set(keys))
        # One with nothing of theirs only fills a short row.
        self.assertIn("movie:845", keys)
        more = [scored(made(f"movie:{860 + n}", [g, "Crime"], recent), taste, ["fresh"], 0.4)
                for n, g in enumerate(["Comedy", "Horror", "Romance", "Documentary", "Music", "Western"] * 2)]
        self.assertNotIn("movie:845", [s.key for s in S.fresh(pool + more, taste, "both", TODAY)])
        first = [s.title.genres[0] for s in row[:10]]
        self.assertLessEqual(first.count("Action"), 3)  # not all action
        self.assertGreaterEqual(len(set(first)), 4)
        self.assertEqual(row[0].key, "movie:800")  # the best fit leads

    def test_a_day_shows_ten_of_a_pool_and_the_next_day_moves_on(self):
        cards = [{"key": f"movie:{n}"} for n in range(30)]
        monday = S.today_row(cards, 100, {"movie:0"}, 4)
        tuesday = S.today_row(cards, 101, {"movie:0"}, 4)
        self.assertEqual(len(monday), 10)
        self.assertNotIn("movie:0", [c["key"] for c in monday])
        self.assertNotEqual(monday, tuesday)
        self.assertEqual(monday, S.today_row(cards, 100, {"movie:0"}, 4))

    def test_one_download_doesnt_fill_the_set_with_its_genre(self):
        titles = {f"{k}:{n}": title(k, n) for k, n in R.CATALOGUE}
        taste = T.build_taste([T.Signal("tv", 20, "finished", NOW, 6)], titles, NOW)
        self.assertEqual(taste.confidence, "low")
        self.assertEqual(S.habits(taste, titles).need, set())
        pool = [T.score(t, taste, 0.3 if "Documentary" in t.genres else 0.0, [], NOW)
                for k, t in titles.items() if k != "tv:20" and "Family" not in t.genres]
        chosen = T.slate(pool, 8, taste=taste)
        docs = sum("Documentary" in s.title.genres for s in chosen)
        self.assertLessEqual(docs, 4)
        self.assertEqual(len(chosen), 8)
        # One series watched isn't a rule against films: about a quarter, from the start.
        self.assertGreaterEqual(sum(s.title.media_type == "movie" for s in chosen[:4]), 1)
        self.assertGreaterEqual(sum(s.title.media_type == "movie" for s in chosen), 2)
        # With enough to go on, their genre may fill it.
        sure = T.build_taste([T.Signal("tv", n, "finished", NOW, 6) for n in (20, 21, 22, 23)], titles, NOW)
        sure.confidence = "medium"
        self.assertEqual(len(T.slate(pool, 8, taste=sure)), 8)


class PageReachTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = R.RecommendationTests.asyncSetUp
    asyncTearDown = R.RecommendationTests.asyncTearDown
    watch = R.RecommendationTests.watch

    async def viewer(self):
        self.calls = []
        self.recs.model_call = fake_model(self.calls)
        for n in (1, 2, 3, 5):
            await self.watch("movie", n)

    async def test_every_page_has_wildcards_that_move_on_without_a_model(self):
        await self.viewer()
        await self.recs.generate(self.owner["id"], use_agent=False)
        data = self.recs.row(self.owner["id"])
        wild = data["rotating"]["wild"]
        self.assertGreaterEqual(len(wild), S.FEWEST)
        self.assertTrue(all(c["reason"].startswith("Wildcard · ") for c in wild))
        self.assertFalse({"Crime", "Thriller", "Drama"} & {genres_of(c["key"])[0] for c in wild})
        # The fixture's catalogue is small: room for a day's row beside Something different.
        data["rotating"]["wild"] += [{**wild[0], "key": f"movie:{990 + n}", "title": f"Extra {n}"} for n in range(8)]
        data["rotating"]["fresh"] = [{**wild[0], "key": f"movie:{970 + n}", "title": f"New {n}"} for n in range(8)]
        self.recs.save(self.owner["id"], data)
        view = (await self.client.get("/api/v1/recommendations")).json()
        rows = {s["id"]: s for s in view["shelves"]}
        order = [s["id"] for s in view["shelves"]]
        self.assertIn("wild", rows)
        self.assertEqual(order.index("fresh"), 2)  # third
        self.assertEqual(rows["fresh"]["title"], "New releases")
        self.assertEqual(rows["wild"]["title"], "Wildcards")
        page = [p["key"] for p in view["titles"]] + [c["key"] for s in view["shelves"] for c in s["titles"]]
        self.assertEqual(len(page), len(set(page)))  # each title once, Sparrow's rows included
        # Not for me on a wildcard takes it out of the pool.
        gone = next(c for c in rows["wild"]["titles"] if not c["title"].startswith("Extra"))
        kind, number = gone["key"].split(":")
        self.recs.feedback(self.owner["id"], Feedback(media_type=kind, tmdb_id=int(number), verdict="dismiss"))
        self.assertNotIn(gone["key"], [c["key"] for c in self.recs.row(self.owner["id"])["rotating"]["wild"]])
        # Three days on and looked at since: refound in code, no model call.
        data = self.recs.row(self.owner["id"])
        kept = data["rotating"]["wild"][0]["key"]
        data["rotating_at"] -= 4 * DAY
        data["visited_at"] = data["rotating_at"] + 60
        self.recs.save(self.owner["id"], data)
        self.assertFalse(self.recs.due(self.owner, data))
        self.assertTrue(self.recs.stale_rows(data))
        before = self.service.store.get_sessions()
        await self.recs.tick()
        after = self.recs.row(self.owner["id"])
        self.assertGreater(after["rotating_at"], data["rotating_at"] + 3 * DAY)
        self.assertEqual(after["generated_at"], data["generated_at"])  # the set itself unchanged
        self.assertEqual(len(self.service.store.get_sessions()), len(before))
        self.assertIn(kept, after["wild_seen"])  # last pool's wildcards go to the back
        # Nobody looked: nothing refound.
        after["rotating_at"] -= 4 * DAY
        after["visited_at"] = after["rotating_at"] - 60
        self.assertFalse(self.recs.stale_rows(after))

    async def test_the_monthly_allowance_turns_the_model_off_until_next_month(self):
        await self.viewer()
        self.assertEqual(self.recs.allowance(), 5.0)
        self.assertTrue(self.recs.within_allowance())
        ledger.record_call(self.service.store, session_id="s", phase="recommender", agent="recommender", cost=4.0)
        ledger.record_call(self.service.store, session_id="", phase="cataloguer", agent="cataloguer", cost=1.2)
        ledger.record_call(self.service.store, session_id="f", phase="scout_pick", agent="fetch", cost=9.0)
        self.assertAlmostEqual(self.recs.month_spend(), 5.2)  # For you's own spend only
        self.assertFalse(self.recs.within_allowance())
        self.assertIsNone(self.recs.cataloguer())  # estimates serve
        with patch.object(self.recs, "curate") as curate:
            data = await self.recs.generate(self.owner["id"])
        curate.assert_not_called()
        self.assertEqual(data["source"], "scored")
        self.assertTrue(data["limited"])
        self.assertFalse(self.calls)  # no profiles written past it
        view = (await self.client.get("/api/v1/recommendations")).json()
        self.assertTrue(view["limited"])
        # Raised in household limits: back on.
        settings = self.accounts.server_settings()
        self.accounts.set_defaults(settings["defaults"], {**settings["policy"], "for_you_dollars": 20})
        self.assertTrue(self.recs.within_allowance())
        settings = self.accounts.server_settings()
        self.accounts.set_defaults(settings["defaults"], {**settings["policy"], "for_you_dollars": 0})
        self.assertFalse(self.recs.within_allowance())  # 0: code only

    async def test_the_agent_is_put_right_in_code_rather_than_asked_again(self):
        """Each refusal costs another full call: what code can repair, it does."""
        await self.viewer()
        real = S.build

        def build(scored, taste, *args, **kwargs):
            shelves = [s for s in real(scored, taste, *args, **kwargs) if s.id in ("like:movie:1", "different")]
            crime = [s for s in scored if "Crime" in s.title.genres and not s.follows]
            return shelves + [
                S.Shelf("genre:Crime", "More crime", "genre", "their genre", sorted(crime, key=lambda s: s.title.year)),
                S.Shelf("genre:Thriller", "Thrillers", "genre", "their genre",
                        [s for s in crime if "Thriller" in s.title.genres]),
                S.Shelf("genre:Mystery", "Mysteries", "genre", "their genre",
                        [s for s in crime if "Mystery" in s.title.genres or "Drama" in s.title.genres])]

        long = ("Crime like what you watched, with the same hard-boiled detectives, corrupt cops; and a heist going "
                "wrong at the end")
        # Four they've probably seen or that follow one they watched (a classic everyone
        # knows, a sequel, the most voted in their genre): two give way.
        picks = [{"id": k, "title": R.name(k), "reason": long if k == "movie:14" else "Crime, like what you watched"}
                 for k in ("movie:14", "movie:7", "movie:8", "movie:9", "movie:4", "movie:11")]
        calls = [R.response("taste", {}), R.response("candidates", {}), R.response("shelves", {}),
                 R.response("finish", {"persona": "You like tense crime films.", "picks": picks,
                                       "interests": R.INTERESTS, "shelves": [
                                           {"id": "like:movie:1", "title": "Heists and hard cops"},
                                           {"id": "genre:Crime", "title": "Crime, oldest first"},
                                           {"id": "genre:Thriller", "title": "Crime thrillers"},
                                           {"id": "genre:Mystery", "title": "Crime mysteries"}]})]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        with patch("backend.agents.recommendations.S.build", build):
            data = await self.recs.generate(self.owner["id"])
        session = self.service.store.get_session(data["session_id"])
        errors = [b for m in session.messages if isinstance(m.get("content"), list) for b in m["content"]
                  if b.get("type") == "tool_result" and b.get("is_error")]
        self.assertEqual([str(b.get("content"))[:500] for b in errors], [])  # saved first time
        self.assertEqual(data["source"], "agent")
        keys = [p["key"] for p in data["picks"]]
        self.assertEqual(len(keys), 6)
        self.assertEqual(keys[:3], ["movie:14", "movie:7", "movie:8"])  # the first two such stay
        self.assertFalse({"movie:9", "movie:4"} & set(keys))  # the rest gave way to the scored set's next best
        reason = next(p["reason"] for p in data["picks"] if p["key"] == "movie:14")
        self.assertLessEqual(len(reason), 110)
        self.assertTrue(reason.startswith("Crime like what you watched"))
        self.assertIn("different", [r["kind"] for r in data["shelves"]])  # a shelf that broadens, added

    async def test_shelves_left_too_short_are_topped_up_from_the_codes_choice(self):
        await self.viewer()
        real = S.build

        def build(scored, taste, *args, **kwargs):
            shelves = [s for s in real(scored, taste, *args, **kwargs) if s.id in ("like:movie:1", "different")]
            crime = [s for s in scored if "Crime" in s.title.genres and not s.follows]
            return shelves + [
                S.Shelf("genre:Crime", "More crime", "genre", "their genre", sorted(crime, key=lambda s: s.title.year)),
                S.Shelf("genre:Thriller", "Thrillers", "genre", "their genre",
                        [s for s in crime if "Thriller" in s.title.genres])]

        everything = [f"movie:{n}" for n in range(1, 100)]
        calls = [R.response("taste", {}), R.response("candidates", {}), R.response("shelves", {}),
                 R.response("finish", {"persona": "You like crime.", "interests": R.INTERESTS, "picks": [
                     {"id": k, "title": R.name(k), "reason": "Crime, like what you watched"}
                     for k in ("movie:14", "movie:6", "movie:17", "movie:11", "movie:12", "movie:13")],
                     "shelves": [{"id": "like:movie:1", "title": "Heists", "leave_out": everything},
                                 {"id": "genre:Crime", "title": "Crime, oldest first", "leave_out": everything},
                                 {"id": "genre:Thriller", "title": "Thrillers", "leave_out": everything},
                                 {"id": "different", "title": "Out west and at war"}]})]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        with patch("backend.agents.recommendations.S.build", build):
            data = await self.recs.generate(self.owner["id"])
        sessions = [x for x in self.service.store.get_sessions() if x.agent.value == "recommender"]
        errors = [str(b.get("content"))[:600] for x in sessions for m in x.messages
                  if isinstance(m.get("content"), list) for b in m["content"]
                  if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error")]
        self.assertEqual(data["source"], "agent", msg=str(errors))  # saved first time, not refused
        kinds = [r["kind"] for r in data["shelves"]]
        self.assertIn("different", kinds)
        self.assertGreaterEqual(len(data["shelves"]), 3)

    async def test_every_page_has_a_row_named_for_their_own_taste(self):
        await self.viewer()
        real = S.build

        def build(scored, taste, *args, **kwargs):
            shelves = [s for s in real(scored, taste, *args, **kwargs) if s.id in ("like:movie:1", "different")]
            crime = [s for s in scored if "Crime" in s.title.genres and not s.follows]
            return shelves + [
                S.Shelf("popular", "Popular this week", "popular", "popular", crime[::2]),
                S.Shelf("here", "Ready to watch", "here", "here", crime[1::2]),
                S.Shelf("genre:Crime", "More crime", "genre", "their genre", sorted(crime, key=lambda s: s.title.year))]

        calls = [R.response("taste", {}), R.response("candidates", {}), R.response("shelves", {}),
                 R.response("finish", {"persona": "You like crime.", "interests": R.INTERESTS, "picks": [
                     {"id": k, "title": R.name(k), "reason": "Crime, like what you watched"}
                     for k in ("movie:14", "movie:6", "movie:17", "movie:11", "movie:12", "movie:13")],
                     "shelves": [{"id": "like:movie:1", "title": "Heists"}, {"id": "different", "title": "Out west"},
                                 {"id": "popular", "title": "Popular"}, {"id": "here", "title": "Here now"}]})]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        with patch("backend.agents.recommendations.S.build", build):
            data = await self.recs.generate(self.owner["id"])
        self.assertEqual(data["source"], "agent")
        self.assertEqual([r["kind"] for r in data["shelves"]][:2], ["like", "genre"])  # added second

    async def test_after_one_download_the_agent_cant_fill_the_set_with_its_genre(self):
        self.recs.model_call = fake_model([])
        await self.watch("movie", 1)
        crime = ("movie:14", "movie:6", "movie:17", "movie:11", "movie:9", "movie:12")
        picks = [{"id": k, "title": R.name(k), "reason": "Crime, like Harbour Heist"} for k in crime]
        calls = [R.response("taste", {}), R.response("candidates", {}),
                 R.response("finish", {"persona": "You watched a heist film.", "picks": picks})]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        with patch("backend.agents.recommendations.S.build", lambda *a, **k: []):  # picks only here
            data = await self.recs.generate(self.owner["id"])
        self.assertEqual(data["source"], "agent")
        keys = [p["key"] for p in data["picks"]]
        self.assertEqual(len(keys), 6)
        self.assertEqual(keys[:3], list(crime[:3]))  # the agent's first half stays
        self.assertLessEqual(sum("Crime" in genres_of(k) for k in keys), 3)

    async def agent_set(self, picks, details):
        """One scripted set with the catalogue's facts changed by ``details``."""
        real = R.details

        def changed(kind, number):
            return details(kind, number, real(kind, number))

        calls = [R.response("taste", {}), R.response("candidates", {}),
                 R.response("finish", {"persona": "You like crime.", "interests": R.INTERESTS, "picks": [
                     {"id": k, "title": R.name(k), "reason": "Crime, like what you watched"} for k in picks]})]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        with patch.object(R, "details", changed), patch("backend.agents.recommendations.S.build", lambda *a, **k: []):
            await self.viewer()
            data = await self.recs.generate(self.owner["id"])
        self.assertEqual(data["source"], "agent")
        self.assertEqual(len(data["picks"]), len(picks))
        return [p["key"] for p in data["picks"]], {f"{k}:{n}": changed(k, n) for k, n in R.CATALOGUE}

    async def test_someone_who_never_watches_adult_ratings_gets_two_at_most(self):
        adult = {14, 6, 17, 11, 9, 10}

        def rated(kind, number, data):
            cert = "R" if kind == "movie" and number in adult else "PG-13"
            return {**data, "release_dates": {"results": [{"iso_3166_1": "US",
                                                           "release_dates": [{"certification": cert}]}]}}

        keys, facts = await self.agent_set(["movie:14", "movie:6", "movie:17", "movie:11", "movie:12", "movie:13"],
                                           rated)
        self.assertEqual(keys[:2], ["movie:14", "movie:6"])  # the agent's first two stay
        self.assertLessEqual(sum(1 for k in keys if int(k.split(":")[1]) in adult and k.startswith("movie")), 2)

    async def test_someone_who_watches_in_other_languages_gets_english_as_often_as_they_choose(self):
        korean = {1, 2, 3, 5, 9, 10, 12, 13, 15, 16, 18, 19, 24, 25, 26}

        def language(kind, number, data):
            return {**data, "original_language": "ko" if kind == "movie" and number in korean else "en"}

        keys, facts = await self.agent_set(["movie:14", "movie:6", "movie:17", "movie:11", "movie:9", "movie:10"],
                                           language)
        english = [k for k in keys if facts[k]["original_language"] == "en"]
        self.assertLessEqual(len(english), 1)
        self.assertEqual(keys[0], "movie:14")

    async def test_rows_that_keep_coming_up_short_stop_wasting_steps(self):
        await self.viewer()
        empty = {"query": {"genres": ["Western"], "themes": ["submarines"]}, "name": "Nothing"}
        calls = [R.response("taste", {}), R.response("candidates", {}), R.response("shelves", {}),
                 *[R.response("row", empty) for _ in range(4)],
                 R.response("finish", {"persona": "You like crime.", "interests": R.INTERESTS, "picks": [
                     {"id": k, "title": R.name(k), "reason": "Crime, like what you watched"}
                     for k in ("movie:14", "movie:6", "movie:17", "movie:11", "movie:12", "movie:13")]})]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        with patch("backend.agents.recommendations.S.build", lambda *a, **k: []):
            data = await self.recs.generate(self.owner["id"])
        session = self.service.store.get_session(data["session_id"])
        errors = [str(b.get("content")) for m in session.messages if isinstance(m.get("content"), list)
                  for b in m["content"] if b.get("type") == "tool_result" and b.get("is_error")]
        self.assertEqual(len(errors), 4)
        self.assertIn("found too little", errors[-1])  # the fourth isn't even looked for

    async def test_only_when_they_ask(self):
        await self.viewer()
        response = await self.client.put("/api/v1/recommendations/settings",
                                         json={"cadence": "manual", "kinds": "both", "together": []})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["next_at"])
        data = self.recs.row(self.owner["id"])
        data.update(picks=[{"key": "movie:9"}], generated_at=NOW - 60 * DAY, visited_at=NOW)
        self.assertFalse(self.recs.due(self.owner, data))


if __name__ == "__main__":
    unittest.main()

"""For you, fifth part: Your taste, guided. Genres to see more of or keep
out, gore, frights and bleak endings kept out, and a lean on mood, pace or
effort from what someone usually watches; applied in code, so they hold
without the model too."""

import unittest

from backend.agents import taste as T
import tests.test_recommendations as R


def taste(**kw) -> T.Taste:
    base = dict(facets={"genres": {"Crime": 1.0, "Drama": 0.6, "Western": 0.2}}, avoid={"genres": {"Comedy": 0.4}},
                seeds=[], kinds={"movie": 1.0}, fame=3.5, fame_spread=0.5, recent_share=0.2, kids_share=0.0,
                signal_count=5, tone={"dark": {"mean": 3.8, "spread": 1.2, "weight": 0.4}},
                limits={"violence": {"max": 2.5}}, usual={"tone": {"dark": 3.8}, "genres": ["Crime", "Drama"]})
    base.update(kw)
    return T.Taste(**base)


class StatedTests(unittest.TestCase):
    def test_more_of_a_genre_puts_it_near_the_top(self):
        t = T.apply_stated(taste(), {"more": ["Comedy", "Sci-fi"]})
        genres = t.facets["genres"]
        self.assertGreaterEqual(genres["Comedy"], 0.9)
        self.assertGreaterEqual(genres["Science Fiction"], 0.9)
        self.assertGreaterEqual(genres["Sci-Fi & Fantasy"], 0.9)  # series name it differently
        self.assertEqual(list(genres)[:2], ["Crime", "Comedy"])  # searched best first
        self.assertNotIn("Comedy", t.avoid["genres"])  # asked for: no longer avoided

    def test_kept_out_genres_never_come_up(self):
        t = T.apply_stated(taste(), {"out": ["Western", "Sci-fi"]})
        self.assertEqual(t.never, ["Science Fiction", "Western"])
        self.assertNotIn("Western", t.facets["genres"])
        self.assertTrue(T.kept_out(T.Title("movie", 1, "Dust", genres=["Western", "Drama"]), t))
        self.assertFalse(T.kept_out(T.Title("movie", 2, "Dock", genres=["Crime"]), t))
        # The series genre shared by sci-fi and fantasy goes only when both do.
        self.assertFalse(T.kept_out(T.Title("tv", 3, "Moons", genres=["Sci-Fi & Fantasy"]), t))
        both = T.apply_stated(taste(), {"out": ["Sci-fi", "Fantasy"]})
        self.assertTrue(T.kept_out(T.Title("tv", 3, "Moons", genres=["Sci-Fi & Fantasy"]), both))

    def test_gore_frights_and_bleak_endings_are_limits_on_the_dials(self):
        t = T.apply_stated(taste(), {"out": ["gore", "scary", "bleak"]})
        self.assertEqual(t.limits["violence"], {"max": 2.5})  # their own stricter limit stays
        self.assertEqual(t.limits["scary"], {"max": 2.5})
        self.assertEqual(t.limits["ending"], {"min": 2.5})
        self.assertEqual(t.never, [])

    def test_a_lean_moves_from_their_usual(self):
        t = T.apply_stated(taste(), {"lean": {"dark": -1, "pace": 1, "challenge": 5}})
        self.assertEqual(t.tone["dark"]["mean"], 2.8)
        self.assertLessEqual(t.tone["dark"]["spread"], 0.8)  # held to it
        self.assertGreaterEqual(t.tone["dark"]["weight"], 1.0)
        self.assertEqual(t.tone["pace"]["mean"], 4.0)  # no habit shown yet: from the middle
        self.assertNotIn("challenge", t.tone)  # only one step either way
        self.assertEqual(t.usual["tone"]["dark"], 3.8)  # their usual is still theirs
        top = T.apply_stated(taste(tone={"dark": {"mean": 4.6, "spread": 0.5, "weight": 1.2}}), {"lean": {"dark": 1}})
        self.assertEqual(top.tone["dark"]["mean"], 5.0)

    def test_in_a_line_for_the_recommender(self):
        self.assertEqual(T.stated_words({"more": ["Comedy"], "out": ["gore", "Western"], "lean": {"dark": -1}}),
                         "more Comedy; keep out gore, Western; lighter than usual")
        self.assertEqual(T.stated_words({}), "")


class YourTasteTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = R.RecommendationTests.asyncSetUp
    asyncTearDown = R.RecommendationTests.asyncTearDown
    watch = R.RecommendationTests.watch

    async def test_saved_once_with_one_new_set(self):
        launched = []
        self.recs.soon = lambda user_id, why: launched.append(why)
        body = {"note": "Fewer cop shows.", "more": ["Comedy", "Nonsense", "Western"],
                "out": ["Western", "gore", "gore"], "lean": {"dark": -1, "pace": 2, "mood": 1}}
        view = (await self.client.put("/api/v1/recommendations/taste", json=body)).json()
        # Unknown names and steps are dropped; kept out wins over more of.
        self.assertEqual(view["stated"], {"more": ["Comedy"], "out": ["Western", "gore"], "lean": {"dark": -1}})
        self.assertEqual(view["note"], "Fewer cop shows.")
        self.assertIn("Sci-fi", view["genres"])
        self.assertEqual(launched, ["their taste"])
        await self.client.put("/api/v1/recommendations/taste", json=body)
        self.assertEqual(launched, ["their taste"])  # nothing changed: no new set
        # Words alone leave the choices; choices alone leave the words.
        view = (await self.client.put("/api/v1/recommendations/taste", json={"note": "More heists."})).json()
        self.assertEqual(view["stated"]["more"], ["Comedy"])
        view = (await self.client.put("/api/v1/recommendations/taste", json={"lean": {}})).json()
        self.assertEqual(view["note"], "More heists.")
        self.assertEqual(view["stated"], {"more": ["Comedy"], "out": ["Western", "gore"]})

    async def test_shelves_come_and_go_in_the_same_save(self):
        launched = []
        self.recs.soon = lambda user_id, why: launched.append(why)
        for text in ("Rainy Sunday", "Short ones", "Heists", "Old noir", "Docs"):
            self.recs.add_prompt(self.owner["id"], text)
        first = self.recs.row(self.owner["id"])["prompts"][0]["id"]
        # Five is the most: taking one away makes room for the new one.
        view = (await self.client.put("/api/v1/recommendations/taste",
                                      json={"remove": [first], "add": ["Something for two"]})).json()
        self.assertEqual([p["text"] for p in view["prompts"]],
                         ["Short ones", "Heists", "Old noir", "Docs", "Something for two"])
        self.assertEqual(launched, ["their taste"])

    async def test_kept_out_is_kept_out_of_the_whole_page(self):
        self.recs.soon = lambda *a: None
        for n in (1, 2, 3, 4, 5):
            await self.watch("movie", n)
        await self.client.put("/api/v1/recommendations/taste", json={"out": ["Western", "War"], "more": ["Mystery"]})
        await self.recs.generate(self.owner["id"], use_agent=False)
        view = (await self.client.get("/api/v1/recommendations")).json()
        cards = view["titles"] + [c for s in view["shelves"] for c in s["titles"]]
        cards += [c for cs in view["context"].values() for c in cs]
        self.assertTrue(cards)
        westerns = {f"{kind}:{number}" for (kind, number), (_, genres, *_rest) in R.CATALOGUE.items()
                    if {"Western", "War"} & set(genres)}
        self.assertTrue(westerns)
        self.assertFalse(westerns & {c["key"] for c in cards})
        pools = self.recs.row(self.owner["id"]).get("rotating", {})
        self.assertFalse(westerns & {c["key"] for pool in pools.values() for c in pool})
        # Their usual is kept beside it: where Mood and Effort start.
        usual = self.recs.row(self.owner["id"])["usual"]
        self.assertIn("Crime", usual["genres"])
        self.assertEqual(view["usual"], usual)


if __name__ == "__main__":
    unittest.main()

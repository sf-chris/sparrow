"""For you, fifth part: Your taste, guided. Genres to see more of or keep
out, gore, frights and bleak endings kept out, and moods in the words people
choose by; applied in code, so they hold without the model too. And Your
taste talked through with the Taste guide: titles to choose from, then
changes to save."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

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

    def test_a_mood_leans_from_their_usual(self):
        t = T.apply_stated(taste(), {"moods": ["Light-hearted", "Fast-paced", "Dark", "Nonsense"]})
        self.assertEqual(t.tone["dark"]["mean"], 2.8)  # lighter than their usual; Dark pulls against it
        self.assertLessEqual(t.tone["dark"]["spread"], 0.8)  # held to it
        self.assertGreaterEqual(t.tone["dark"]["weight"], 1.0)
        self.assertEqual(t.tone["pace"]["mean"], 4.0)  # no habit shown yet: from the middle
        self.assertEqual(t.usual["tone"]["dark"], 3.8)  # their usual is still theirs
        top = T.apply_stated(taste(tone={"dark": {"mean": 4.6, "spread": 0.5, "weight": 1.2}}), {"moods": ["Dark"]})
        self.assertEqual(top.tone["dark"]["mean"], 5.0)
        # Frights kept out win over Scary.
        self.assertEqual(T.chosen_moods(["Scary", "Funny"], ["scary"]), ["Funny"])

    def test_the_moods_they_keep_to(self):
        tone = {"dark": {"mean": 4.2, "spread": 0.6, "weight": 1}, "funny": {"mean": 1.6, "spread": 0.5, "weight": 1},
                "pace": {"mean": 3.3, "spread": 0.4, "weight": 1}, "tension": {"mean": 4.5, "spread": 1.6, "weight": 1}}
        self.assertEqual(T.usual_moods(tone), ["Dark"])  # serious isn't a mood to choose; they range on tension

    def test_in_a_line_for_the_recommender(self):
        self.assertEqual(T.stated_words({"more": ["Comedy"], "out": ["gore", "Western"], "moods": ["Light-hearted"]}),
                         "more Comedy; keep out gore, Western; in the mood for light-hearted")
        self.assertEqual(T.stated_words({}), "")


class YourTasteTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = R.RecommendationTests.asyncSetUp
    asyncTearDown = R.RecommendationTests.asyncTearDown
    watch = R.RecommendationTests.watch

    async def test_saved_once_with_one_new_set(self):
        launched = []
        self.recs.soon = lambda user_id, why: launched.append(why)
        body = {"note": "Fewer cop shows.", "more": ["Comedy", "Nonsense", "Western"],
                "out": ["Western", "gore", "gore"], "moods": ["Light-hearted", "Dark", "Calm"]}
        view = (await self.client.put("/api/v1/recommendations/taste", json=body)).json()
        # Unknown names and steps are dropped; kept out wins over more of.
        self.assertEqual(view["stated"], {"more": ["Comedy"], "out": ["Western", "gore"], "moods": ["Light-hearted"]})
        self.assertIn("Feel-good", view["moods"])
        self.assertEqual(view["note"], "Fewer cop shows.")
        self.assertIn("Sci-fi", view["genres"])
        self.assertEqual(launched, ["their taste"])
        await self.client.put("/api/v1/recommendations/taste", json=body)
        self.assertEqual(launched, ["their taste"])  # nothing changed: no new set
        # Words alone leave the choices; choices alone leave the words.
        view = (await self.client.put("/api/v1/recommendations/taste", json={"note": "More heists."})).json()
        self.assertEqual(view["stated"]["more"], ["Comedy"])
        view = (await self.client.put("/api/v1/recommendations/taste", json={"moods": []})).json()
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
        # Their usual is kept beside it.
        usual = self.recs.row(self.owner["id"])["usual"]
        self.assertIn("Crime", usual["genres"])
        self.assertEqual(view["usual"], usual)


class Text:
    type = "text"

    def __init__(self, text):
        self.text = text

    def to_dict(self):
        return {"type": "text", "text": self.text}


class SaveTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = R.RecommendationTests.asyncSetUp
    asyncTearDown = R.RecommendationTests.asyncTearDown
    watch = R.RecommendationTests.watch

    async def test_a_pick_saved_stays_on_the_page_and_on_their_list(self):
        self.recs.soon = lambda *a: None
        for n in (1, 2, 3):
            await self.watch("movie", n)
        await self.recs.generate(self.owner["id"], use_agent=False)
        pick = (await self.client.get("/api/v1/recommendations")).json()["titles"][0]
        title = {"media_type": pick["media_type"], "tmdb_id": pick["tmdb_id"]}
        await self.client.post("/api/v1/recommendations/feedback", json={**title, "verdict": "want"})
        view = (await self.client.get("/api/v1/recommendations")).json()
        self.assertIn(pick["key"], [p["key"] for p in view["titles"]])  # unlike Seen it or Not for me
        listed = (await self.client.get("/api/v1/recommendations/list")).json()["titles"]
        self.assertIn({"key": pick["key"], "verdict": "want"}, [{"key": t["key"], "verdict": t["verdict"]} for t in listed])
        # Tapped again: off the list.
        await self.client.post("/api/v1/recommendations/feedback", json={**title, "verdict": "clear"})
        listed = (await self.client.get("/api/v1/recommendations/list")).json()["titles"]
        self.assertNotIn(pick["key"], [t["key"] for t in listed])


class GuideTests(unittest.IsolatedAsyncioTestCase):
    """Your taste, talked through: the agent's replies are scripted."""
    asyncSetUp = R.RecommendationTests.asyncSetUp
    watch = R.RecommendationTests.watch

    async def asyncTearDown(self):
        await asyncio.gather(*list(self.recs.guide.tasks), return_exceptions=True)
        await R.RecommendationTests.asyncTearDown(self)

    def script(self, *steps):
        self.service.runtime._call_api = AsyncMock(side_effect=[*steps, AssertionError("unscripted model call")])

    async def say(self, **body):
        answer = await self.client.post("/api/v1/recommendations/guide", json=body)
        self.assertEqual(answer.status_code, 200, answer.text)
        self.assertEqual(answer.json()["state"], "running")
        await asyncio.gather(*list(self.recs.guide.tasks))
        return (await self.client.get("/api/v1/recommendations/guide")).json()

    async def test_titles_to_choose_from_then_the_changes_kept_are_saved(self):
        launched = []
        self.recs.soon = lambda user_id, why: launched.append(why)
        await self.watch("movie", 1)
        self.script(R.response("taste", {}),
                    R.response("find", {"named": [{"title": "Pier Nine", "kind": "film"},
                                                  {"title": "Blue Line", "year": 2011, "kind": "film"},
                                                  {"title": "Harbour Heist", "kind": "film"},
                                                  {"title": "Not A Real Film", "kind": "film"}]}),
                    R.response("ask", {"message": "Which of these appeal?",
                                       "titles": ["movie:9", "movie:10", "movie:1"]}))
        guide = await self.say(text="I want to get into Hong Kong films")
        you, asked = guide["turns"]
        self.assertEqual(you, {"who": "you", "text": "I want to get into Hong Kong films"})
        self.assertEqual(asked["text"], "Which of these appeal?")
        self.assertEqual([c["title"] for c in asked["titles"]], ["Pier Nine", "Blue Line", "Harbour Heist"])
        self.assertTrue(all(c["poster_url"] for c in asked["titles"]))
        self.assertEqual(guide["state"], "waiting")
        # What the agent read: what they did with a title it found.
        found = self.service.store.get_session(self.recs.guide.row(self.owner["id"])["session_id"]).messages
        self.assertIn("they_did", str(found))
        self.assertFalse(launched)  # nothing changes from talking

        self.script(R.response("propose", {
            "message": "Here’s what I’d change.", "shelves": ["Hong Kong action, 80s and 90s"],
            "moods": ["Gripping"], "keep_out": ["gore"], "more": ["Action"], "save": ["movie:9"]}))
        guide = await self.say(picked=["movie:9", "movie:404"])
        self.assertEqual([c["title"] for c in guide["turns"][2]["titles"]], ["Pier Nine"])  # only what was shown
        items = guide["turns"][-1]["proposal"]["items"]
        self.assertEqual([i["id"] for i in items],
                         ["shelf:0", "more:Action", "out:gore", "mood:Gripping", "save:movie:9"])
        self.assertEqual(items[2]["label"], "Gore")

        # Gore left out.
        saved = (await self.client.post("/api/v1/recommendations/guide/save",
                                        json={"keep": ["shelf:0", "more:Action", "mood:Gripping", "save:movie:9"]})).json()
        self.assertEqual(saved["picks"]["stated"], {"more": ["Action"], "moods": ["Gripping"]})
        self.assertEqual([p["text"] for p in saved["picks"]["prompts"]], ["Hong Kong action, 80s and 90s"])
        self.assertEqual(self.recs.verdict(self.owner["id"], "movie", 9)["verdict"], "want")
        self.assertEqual(saved["guide"]["turns"][-1]["text"], "Saved. Your next picks will follow.")
        self.assertEqual(launched, ["their taste"])
        again = await self.client.post("/api/v1/recommendations/guide/save", json={"keep": ["shelf:0"]})
        self.assertEqual(again.status_code, 409)

    async def test_it_shows_only_what_it_found_and_says_plain_words_as_they_are(self):
        self.script(R.response("taste", {}),
                    R.response("ask", {"message": "Which?", "titles": ["movie:9", "movie:10"]}),
                    R.response("ask", {"message": "Films or series?", "choices": ["Films", "Series", "Either"]}))
        guide = await self.say(text="Something new")
        self.assertEqual(guide["turns"][-1]["choices"], ["Films", "Series", "Either"])
        messages = str(self.service.store.get_session(self.recs.guide.row(self.owner["id"])["session_id"]).messages)
        self.assertIn("Show only titles find returned", messages)
        self.script(SimpleNamespace(content=[Text("Tell me more about what you liked.")]))
        guide = await self.say(text="Films")
        self.assertEqual(guide["turns"][-1], {"who": "sparrow", "text": "Tell me more about what you liked."})
        self.assertEqual(guide["state"], "waiting")
        # Start over: a new conversation.
        session_id = self.recs.guide.row(self.owner["id"])["session_id"]
        fresh = (await self.client.delete("/api/v1/recommendations/guide")).json()
        self.assertEqual(fresh["turns"], [])
        self.assertEqual(self.service.store.get_session(session_id).status.value, "closed")

    async def test_without_a_model_it_is_set_by_hand(self):
        config = self.storage.get_config()
        config.glm_api_key = ""
        await self.storage.save_config(config)
        guide = (await self.client.get("/api/v1/recommendations/guide")).json()
        self.assertFalse(guide["ready"])
        self.assertIn("Z.ai", guide["why"])
        answer = await self.client.post("/api/v1/recommendations/guide", json={"text": "More comedy"})
        self.assertEqual(answer.status_code, 503)


if __name__ == "__main__":
    unittest.main()

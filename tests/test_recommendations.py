import asyncio
import json
import os
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from backend.agents import shelves as S
from backend.agents import taste as T
from backend.agents.account_api import COOKIE, install_accounts
from backend.agents.catalogue import Catalogue
from backend.agents.models import AgentKind, Job, SessionStatus
from backend.agents.recommendations import (
    DAY, Catalog, Feedback, Recommendations, WEEK, install_recommendations, key_of,
)
from backend.agents.service import AgentService
from backend.models import LibraryItem, MediaType, SparrowConfig
from backend.storage import Storage

NOW = time.time()

# A small fictional catalogue in three strands: crime films, nature series and
# children's animation, plus a famous crime classic and a crime-film sequel.
CATALOGUE = {
    ("movie", 1): ("Harbour Heist", ["Crime", "Thriller"], ["heist", "detective"], "Ada Kern", 2010, 3000),
    ("movie", 2): ("Night Precinct", ["Crime", "Drama"], ["detective", "police"], "Ada Kern", 2012, 2500),
    ("movie", 3): ("Cold Trail", ["Crime", "Mystery"], ["serial killer", "detective"], "Bo Lund", 2015, 2000),
    ("movie", 4): ("The Long Con", ["Crime", "Thriller"], ["heist", "police"], "Cy Mora", 2016, 1800),
    ("movie", 5): ("Dock Street", ["Crime", "Drama"], ["police", "detective"], "Dee Hart", 2018, 1600),
    ("movie", 6): ("Vault", ["Crime", "Thriller"], ["heist"], "Eli Park", 2019, 1500),
    ("movie", 7): ("Cornerstone", ["Crime", "Drama"], ["police", "detective"], "Old Master", 1990, 30000),
    ("movie", 8): ("Harbour Heist II", ["Crime", "Thriller"], ["heist", "sequel"], "Ada Kern", 2014, 1200),
    ("tv", 20): ("Wild Coasts", ["Documentary"], ["nature", "ocean"], "Fen Moss", 2016, 800),
    ("tv", 21): ("Forest Year", ["Documentary"], ["nature", "forest"], "Fen Moss", 2018, 600),
    ("tv", 22): ("Deep Blue Lives", ["Documentary"], ["nature", "ocean"], "Gil Ray", 2020, 500),
    ("tv", 23): ("Mountain Kingdoms", ["Documentary"], ["nature", "mountain"], "Gil Ray", 2021, 400),
    ("movie", 30): ("Little Robot", ["Animation", "Family"], ["robot", "friendship"], "Hal Bee", 2019, 4000),
    ("movie", 31): ("Bunny Town", ["Animation", "Family"], ["animals"], "Hal Bee", 2020, 3000),
    # More crime, for rows of it.
    ("movie", 9): ("Pier Nine", ["Crime", "Thriller"], ["heist", "corruption"], "Jo Vance", 2008, 2200),
    ("movie", 10): ("Blue Line", ["Crime", "Drama"], ["police", "corruption"], "Kit Rowe", 2011, 1900),
    ("movie", 11): ("Ledger", ["Crime", "Mystery"], ["detective", "corruption"], "Lu Marsh", 2013, 1400),
    ("movie", 12): ("Last Call", ["Crime", "Thriller"], ["heist", "detective"], "Mo Grant", 2017, 1300),
    ("movie", 13): ("Cut and Run", ["Crime", "Thriller"], ["heist", "police"], "Ned Shaw", 2020, 1100),
    ("movie", 14): ("Undertow", ["Crime", "Drama"], ["detective", "police"], "Ola Finch", 2021, 900),
    ("movie", 15): ("Glass Alibi", ["Crime", "Mystery"], ["detective", "heist"], "Pia Stone", 2009, 1700),
    ("movie", 16): ("Third Shift", ["Crime", "Drama"], ["police", "heist"], "Quin Dale", 2014, 1250),
    ("movie", 17): ("Wire Room", ["Crime", "Thriller"], ["police", "detective"], "Rae Moon", 2007, 1600),
    ("movie", 18): ("Ash Harbour", ["Crime", "Drama"], ["heist", "corruption"], "Sid Pike", 2006, 1400),
    ("movie", 19): ("Lowtide", ["Crime", "Mystery"], ["detective"], "Tia Ford", 2016, 1150),
    ("movie", 24): ("Red Ledger", ["Crime", "Thriller"], ["corruption", "heist"], "Ugo Hale", 2013, 1350),
    ("movie", 25): ("North Precinct", ["Crime", "Drama"], ["police"], "Val Shore", 2019, 1050),
    ("movie", 26): ("Fence", ["Crime", "Thriller"], ["heist", "police"], "Wim Lake", 2011, 1450),
    ("movie", 50): ("Night Tide", ["Crime", "Thriller"], ["detective", "heist"], "Ana Voss", 2012, 1500),
    ("movie", 51): ("The Fixer", ["Crime", "Drama"], ["corruption", "police"], "Ben Ward", 2015, 1350),
    ("movie", 52): ("Burnt Docks", ["Crime", "Thriller"], ["heist", "police"], "Cal Ives", 2018, 1250),
    ("movie", 53): ("Long Shadow", ["Crime", "Mystery"], ["detective", "corruption"], "Dot Penn", 2009, 1600),
    ("movie", 54): ("Wharf Rats", ["Crime", "Drama"], ["heist", "detective"], "Ed Mays", 2016, 1150),
    ("movie", 55): ("Iron Bay", ["Crime", "Thriller"], ["police", "detective"], "Fay Kirk", 2020, 1050),
    ("movie", 56): ("Coldwater", ["Crime", "Mystery"], ["detective", "police"], "Gus Hart", 2014, 1450),
    ("movie", 57): ("Black Ledger", ["Crime", "Thriller"], ["corruption", "heist"], "Hal Dunn", 2010, 1550),
    ("movie", 58): ("Quay Street", ["Crime", "Drama"], ["police", "heist"], "Iva Roth", 2017, 1300),
    ("movie", 59): ("The Informant", ["Crime", "Drama"], ["detective", "corruption"], "Jem Cox", 2013, 1400),
    # Their themes in other genres: something different.
    ("movie", 40): ("Gold Train", ["War", "Drama"], ["heist", "corruption"], "Ray Holt", 2012, 1500),
    ("movie", 41): ("Dust Marshal", ["Western"], ["detective", "police"], "Sal Reyes", 2010, 1300),
    ("movie", 42): ("Signal Lost", ["Science Fiction"], ["detective", "corruption"], "Tam Ito", 2016, 1800),
    ("movie", 43): ("Paper Kings", ["History", "Drama"], ["corruption", "police"], "Uma Bell", 2018, 1200),
    ("movie", 44): ("Salt Road", ["Western", "Drama"], ["heist"], "Vic Lowe", 2015, 1000),
    ("movie", 45): ("Iron Choir", ["War"], ["police", "heist"], "Wes Kane", 2019, 1100),
    ("movie", 46): ("Copper Sky", ["Western", "Drama"], ["heist", "corruption"], "Xan Roe", 2013, 1250),
    ("movie", 47): ("Orbit Inquest", ["Science Fiction", "Mystery"], ["detective"], "Yul Ames", 2017, 1400),
    ("movie", 48): ("The Censor", ["History", "Drama"], ["corruption"], "Zoe Lark", 2014, 1300),
    ("movie", 49): ("Bridge at Dawn", ["War", "Drama"], ["heist"], "Abe Cole", 2011, 1350),
    ("movie", 60): ("Long Rider", ["Western", "Drama"], ["detective", "corruption"], "Kai Lund", 2016, 1250),
    ("movie", 61): ("Field Hospital", ["War", "Drama"], ["police", "corruption"], "Lea Bard", 2012, 1300),
    ("movie", 62): ("The Assayer", ["History", "Drama"], ["heist", "detective"], "Max Orr", 2018, 1200),
    ("movie", 63): ("Frontier Court", ["Western", "History"], ["corruption", "police"], "Nia Holm", 2014, 1150),
}
# A deeper shelf of crime, as a real catalogue has.
for _i, _name in enumerate(["Saltmarsh", "Gravel Road", "Copper Wire", "Night Ferry", "Stone Quay", "Mill Lane",
                            "Ember Street", "Tin Roof", "Grey Harbour", "Brick Lane Job", "Ninth Ward", "Rust Belt",
                            "Low Bridge", "Canal Street", "Back Alley", "Steel Pier", "Fog Line", "Cold Storage",
                            "Iron Gate", "Slate Yard", "Mud Flats", "Glass Tower", "Rope Walk", "Chalk Line"]):
    CATALOGUE[("movie", 70 + _i)] = (_name, ["Crime", ["Thriller", "Drama", "Mystery"][_i % 3]],
                                     [["heist", "police"], ["detective", "corruption"], ["police", "detective"],
                                      ["heist", "corruption"]][_i % 4], f"Maker {_i}", 2005 + _i % 15, 1000 + 37 * _i)
COLLECTION = {("movie", 1): 500, ("movie", 8): 500}


def details(kind, number):
    name, genres, themes, maker, year, votes = CATALOGUE[(kind, number)]
    crew = [{"id": 100 + hash(maker) % 50, "name": maker, "job": "Director"}]
    data = {
        "id": number, "title": name, "name": name, "genres": [{"name": g} for g in genres],
        "keywords": {"keywords" if kind == "movie" else "results": [
            {"id": 1000 + abs(hash(t)) % 999, "name": t} for t in themes]},
        "original_language": "en", "vote_average": 7.4, "vote_count": votes, "popularity": 20.0,
        "release_date": f"{year}-05-01", "first_air_date": f"{year}-05-01", "overview": f"{name}. A fixture.",
        "poster_path": f"/p{number}.jpg",
        # Films of 90, 110 or 130 minutes; series of 25-minute episodes over two seasons.
        "runtime": 90 + (number % 3) * 20, "episode_run_time": [25], "number_of_seasons": 2,
    }
    if kind == "movie":
        data["credits"] = {"cast": [{"id": 7, "name": "Ivy Lane", "order": 0}], "crew": crew}
    else:
        data["aggregate_credits"] = {"cast": [{"id": 8, "name": "Narrator One", "order": 0}]}
        data["created_by"] = crew
    if (kind, number) in COLLECTION:
        data["belongs_to_collection"] = {"id": COLLECTION[(kind, number)], "name": "Harbour Heist Collection"}
    return data


def listing(keys):
    out = []
    for kind, number in keys:
        d = details(kind, number)
        out.append({**d, "media_type": kind, "genre_ids": [], "keywords": None})
    return {"results": out, "cast": [], "crew": []}


async def fetch(path, params):
    parts = path.strip("/").split("/")
    if parts[0] == "search" and parts[1] in ("movie", "tv"):
        wanted = params["query"].lower()
        return listing([k for k, v in CATALOGUE.items() if k[0] == parts[1] and v[0].lower() == wanted])
    if parts == ["search", "keyword"]:
        return {"results": [{"id": 1000 + abs(hash(params["query"])) % 999, "name": params["query"]}]}
    if len(parts) == 2 and parts[1] == "top_rated":
        return listing([k for k in CATALOGUE if k[0] == parts[0]])
    if parts[0] == "discover" and "without_genres" in params:
        # Their themes outside their genres.
        return listing([k for k, v in CATALOGUE.items() if k[0] == parts[1] and not {"Crime", "Documentary"} & set(v[1])])
    if parts[0] in ("discover", "trending", "person"):
        kind = parts[1] if parts[0] != "person" else "movie"
        keys = [k for k in CATALOGUE if k[0] == kind]
        # Each search its own slice, as the real catalogue's are.
        shift = sum(map(ord, json.dumps(params, sort_keys=True))) % len(keys)
        return listing(keys[shift:] + keys[:shift])
    if len(parts) == 3 and parts[2] == "recommendations":
        kind, number = parts[0], int(parts[1])
        strand = CATALOGUE[(kind, number)][1][0]
        same = [k for k, v in CATALOGUE.items() if v[1][0] == strand and k != (kind, number)]
        same = same[number % len(same):] + same[:number % len(same)]  # each its own list
        # Fans of a crime film also watch a few westerns and war films.
        others = [40, 41, 43, 44, 46, 49, 60, 61, 62, 63]
        others = others[number % 10:] + others[:number % 10]
        across = [("movie", n) for n in others[:6]] if strand == "Crime" else []
        return listing(across + same)
    return details(parts[0], int(parts[1]))


INTERESTS = [{"name": "Westerns with a case to crack", "why": "Their detectives, out west",
              "query": {"genres": ["Western"], "themes": ["detective"]}},
             {"name": "War stories of heists", "query": {"genres": ["War"], "themes": ["heist"]}}]


def name(key):
    kind, number = key.split(":")
    return CATALOGUE[(kind, int(number))][0]


def title(kind, number) -> T.Title:
    t = T.title_from_tmdb(kind, details(kind, number))
    return t


class Block:
    type = "tool_use"

    def __init__(self, name, args):
        self.name, self.input, self.id = name, args, uuid.uuid4().hex

    def to_dict(self):
        return {"type": self.type, "id": self.id, "name": self.name, "input": self.input}


def response(name, args):
    return SimpleNamespace(content=[Block(name, args)])


class TasteTests(unittest.TestCase):
    def titles(self):
        return {f"{k}:{n}": title(k, n) for k, n in CATALOGUE}

    def test_finishing_counts_more_than_sampling_and_newer_more_than_older(self):
        w = T.weights([
            T.Signal("movie", 1, "finished", NOW), T.Signal("movie", 2, "sampled", NOW),
            T.Signal("movie", 3, "finished", NOW - 400 * DAY), T.Signal("movie", 4, "disliked", NOW),
        ], NOW)
        self.assertGreater(w["movie:1"], w["movie:3"])
        self.assertGreater(w["movie:3"], w["movie:2"])
        self.assertLess(w["movie:4"], 0)

    def test_saying_what_they_thought_outweighs_watching(self):
        w = T.weights([
            T.Signal("movie", 1, "finished", NOW), T.Signal("movie", 1, "liked", NOW),
            T.Signal("movie", 2, "finished", NOW), T.Signal("movie", 2, "disliked", NOW),
            T.Signal("movie", 3, "abandoned", NOW), T.Signal("movie", 3, "liked", NOW),
            T.Signal("movie", 4, "finished", NOW), T.Signal("movie", 5, "dismissed", NOW),
        ], NOW)
        self.assertGreater(w["movie:1"], w["movie:4"])  # liked it: more than just finishing
        self.assertLess(w["movie:2"], 0)  # watched it all, didn't like it
        self.assertGreater(w["movie:3"], 0)  # stopped early but liked it
        self.assertLess(w["movie:2"], w["movie:5"])  # didn't like it: more than not for me
        self.assertLess(w["movie:5"], 0)

    def test_shelves_reach_past_the_usual_and_show_each_title_once(self):
        titles = self.titles()
        signals = [T.Signal("movie", n, "finished", NOW - n) for n in (1, 2, 3, 5)]
        taste = T.build_taste(signals, titles, NOW)
        scored = []
        for key, t in titles.items():
            if key in {s.key for s in signals}:
                continue
            s = T.score(t, taste, 0.4, ["movie:1", "movie:2"] if t.media_type == "movie" else [], NOW)
            s.sources = ["different"] if not {"Crime", "Documentary"} & set(t.genres) else ["similar"]
            scored.append(s)
        T.mark_famous(scored, taste, now=NOW)
        shelves = S.build(scored, taste, titles, signals)
        kinds = {shelf.kind for shelf in shelves}
        self.assertIn("like", kinds)
        different = next(shelf for shelf in shelves if shelf.kind == "different")
        self.assertTrue(different.broad)
        self.assertFalse({"Crime"} & {g for s in different.items for g in s.title.genres})
        # No children's titles on a grown-up's shelves, nor the follow-up to one they watched.
        on_shelves = {s.key for shelf in shelves for s in shelf.items}
        self.assertFalse({"movie:30", "movie:31", "movie:8"} & on_shelves)
        chosen = S.choose(shelves)
        self.assertTrue(any(shelf.broad for shelf in chosen))
        rows = S.arrange([(shelf, shelf.title, set()) for shelf in chosen], {"movie:4"})
        keys = [s.key for _, _, items in rows for s in items]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertNotIn("movie:4", keys)

    def test_shelves_keep_to_the_formats_and_ratings_they_watch(self):
        titles = self.titles()
        nature = T.build_taste([T.Signal("tv", n, "finished", NOW, 6) for n in (20, 21)], titles, NOW)
        # Two documentaries aren't a habit yet: one download mustn't close the page in.
        self.assertEqual(S.habits(nature, titles).need, set())
        crime = T.build_taste([T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3)], titles, NOW)
        self.assertEqual(S.habits(crime, titles).never, set())
        patcher = patch.object(S, "HABIT_TITLES", 2)
        patcher.start()
        self.addCleanup(patcher.stop)
        ways = S.habits(nature, titles)
        self.assertEqual(ways.need, {"Documentary"})  # documentaries only: so are their shelves
        self.assertIn("Documentary", S.habits(crime, titles).never)
        doc = T.score(titles["tv:22"], crime, 0.2, [], NOW)
        self.assertFalse(S.suitable(doc, crime, S.habits(crime, titles)))
        self.assertTrue(S.suitable(T.score(titles["tv:22"], nature, 0.2, [], NOW), nature, ways))
        # Adult-rated titles stay off the shelves of someone who never watches them.
        gentle = {k: T.Title.from_dict({**t.to_dict(), "certification": "PG-13"}) for k, t in titles.items()}
        rated = {**gentle, "movie:9": T.Title.from_dict({**gentle["movie:9"].to_dict(), "certification": "R"})}
        taste = T.build_taste([T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3)], rated, NOW)
        self.assertTrue(S.habits(taste, rated).mature)  # three rated films say little
        taste = T.build_taste([T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3, 4)], rated, NOW)
        ways = S.habits(taste, rated)
        self.assertFalse(ways.mature)
        self.assertFalse(S.suitable(T.score(rated["movie:9"], taste, 0.2, [], NOW), taste, ways))
        self.assertTrue(S.suitable(T.score(rated["movie:10"], taste, 0.2, [], NOW), taste, ways))

    def test_shelves_keep_to_the_register_and_calibre_they_watch(self):
        titles = self.titles()
        cable = {k: T.Title.from_dict({**t.to_dict(), "networks": ["HBO"]}) for k, t in titles.items()}
        procedural = T.Title.from_dict({**cable["tv:22"].to_dict(), "networks": ["CBS"], "genres": ["Crime", "Drama"]})
        sitcom = T.Title.from_dict({**cable["tv:22"].to_dict(), "networks": ["NBC"], "genres": ["Comedy"]})
        cable["tv:22"] = procedural
        taste = T.build_taste([T.Signal("tv", n, "finished", NOW, 6) for n in (20, 21, 23)], cable, NOW)
        ways = S.habits(taste, cable)
        self.assertFalse(ways.broadcast)  # all cable: no broadcast-network procedurals on their shelves
        self.assertFalse(S.suitable(T.score(procedural, taste, 0.2, [], NOW), taste, ways))
        self.assertTrue(S.suitable(T.score(sitcom, taste, 0.2, [], NOW), taste, S.Habits(broadcast=False)))  # a sitcom: another register
        # Well below what they usually watch: off the shelves; films are held
        # to a higher bar than series, whose ratings sit nearer the middle.
        taste.rating = 8.4
        weak_film = T.Title.from_dict({**titles["movie:9"].to_dict(), "rating": 7.0, "votes": 3000})
        weak_series = T.Title.from_dict({**titles["tv:23"].to_dict(), "rating": 7.2, "votes": 3000})
        self.assertFalse(S.suitable(T.score(weak_film, taste, 0.2, [], NOW), taste, S.Habits()))
        self.assertTrue(S.suitable(T.score(weak_series, taste, 0.2, [], NOW), taste, S.Habits()))

    def test_watch_kind_reads_progress(self):
        self.assertEqual(T.watch_kind(95, 100, False, NOW, NOW), "finished")
        self.assertEqual(T.watch_kind(50, 100, False, NOW, NOW), "watching")
        self.assertEqual(T.watch_kind(10, 100, False, NOW, NOW), "sampled")
        self.assertEqual(T.watch_kind(10, 100, False, NOW - 30 * DAY, NOW), "abandoned")
        self.assertEqual(T.watch_kind(1, 100, False, NOW, NOW), "")

    def test_taste_finds_strands_people_and_what_they_avoid(self):
        titles = self.titles()
        signals = [T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3, 4, 5)]
        signals += [T.Signal("tv", n, "finished", NOW, 6) for n in (20, 21)]
        signals.append(T.Signal("movie", 30, "disliked", NOW))
        signals.append(T.Signal("movie", 6, "disliked", NOW))  # a crime film they turned down
        taste = T.build_taste(signals, titles, NOW)
        self.assertEqual(next(iter(taste.facets["genres"])), "Crime")
        self.assertIn("Ada Kern", taste.facets["people"])
        self.assertIn("Animation", taste.avoid["genres"])
        self.assertNotIn("Crime", taste.avoid.get("genres", {}))
        self.assertGreaterEqual(len(taste.strands), 2)
        self.assertEqual(taste.confidence, "medium")
        about = T.describe(taste, titles)
        self.assertIn("Harbour Heist", about["favourites"])

    def test_little_to_go_on_says_less(self):
        titles = self.titles()
        taste = T.build_taste([T.Signal("movie", 1, "finished", NOW), T.Signal("tv", 20, "watching", NOW)], titles, NOW)
        self.assertEqual(taste.confidence, "low")
        self.assertEqual(T.describe(taste, titles)["people"], [])

    def test_animated_titles_are_known_by_their_makers_not_voices(self):
        self.assertEqual(title("movie", 30).people, ["Hal Bee"])
        self.assertIn("Ivy Lane", title("movie", 1).people)

    def test_slate_keeps_one_per_film_series_and_follows_their_mix_and_strands(self):
        titles = self.titles()
        signals = [T.Signal("movie", n, "finished", NOW) for n in (2, 3)]
        signals += [T.Signal("tv", n, "finished", NOW, 6) for n in (20, 21)]
        taste = T.build_taste(signals, titles, NOW)
        scored = []
        for key, t in titles.items():
            if key in {s.key for s in signals}:
                continue
            seed = "movie:2" if t.media_type == "movie" else "tv:20"
            scored.append(T.score(t, taste, 0.5, [seed], NOW))
        chosen = T.slate(scored, 6, taste=taste)
        keys = [s.key for s in chosen]
        self.assertFalse({"movie:1", "movie:8"} <= set(keys))  # one per film series
        self.assertTrue(any(k.startswith("tv:") for k in keys))  # the nature strand has a place
        self.assertTrue(any(k.startswith("movie:") for k in keys))

    def test_famous_titles_and_follow_ups_are_flagged(self):
        titles = self.titles()
        taste = T.build_taste([T.Signal("movie", n, "finished", NOW) for n in (1, 2, 3, 5)], titles, NOW)
        scored = [T.score(t, taste, 0.2, [], NOW) for k, t in titles.items() if k in ("movie:7", "movie:8", "movie:6")]
        T.mark_famous(scored, taste, now=NOW)
        flags = {s.key: (s.famous, s.follows) for s in scored}
        self.assertTrue(flags["movie:7"][0])
        self.assertEqual(flags["movie:8"][1], "Harbour Heist Collection")
        self.assertFalse(flags["movie:6"][0])


class RecommendationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(self.temp.name)
        await self.storage.load_all()
        await self.storage.save_config(SparrowConfig(glm_api_key="fixture-not-sent", tmdb_api_key="fixture-not-sent"))
        self.service = AgentService(self.storage, self.temp.name, AsyncMock())
        self.service.emit = AsyncMock()
        self.service.runtime._track_spend = lambda *_: None
        # No real model call from a test: each one that wants the agent scripts it.
        self.service.runtime._call_api = AsyncMock(side_effect=AssertionError("unscripted model call"))
        # Another suite may have loaded a real key into the environment.
        self.env = patch.dict(os.environ, {"ZAI_API_KEY": ""})
        self.env.start()
        self.app = FastAPI()
        self.accounts = install_accounts(self.app, self.storage, lambda: self.service)
        self.owner = self.accounts.create_user("owner", "fixture-password-123", "Owner", bootstrap=True)
        Catalogue(self.storage, None)  # its tables: assets and watch state
        catalog = Catalog(Path(self.temp.name) / "taste.sqlite3", lambda: "fixture", get=fetch)
        self.recs = install_recommendations(self.app, self.accounts, self.storage, lambda: self.service, catalog)
        self.recs.model_call = lambda *_: None  # no model call from a test: profiles are estimated
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver",
            headers={"X-Sparrow-Request": "1"}, cookies={COOKIE: self.accounts.new_session(self.owner["id"])})

    async def asyncTearDown(self):
        await asyncio.gather(*list(self.recs.tasks), return_exceptions=True)
        await self.client.aclose()
        self.env.stop()
        self.temp.cleanup()

    async def watch(self, kind, number, finished=True, user=None, at=NOW):
        """A library copy of the title, watched by this person."""
        item_id = f"item-{kind}-{number}"
        if not self.storage.get_library_item(item_id):
            await self.storage.add_library_item(LibraryItem(
                id=item_id, title=CATALOGUE[(kind, number)][0], tmdb_id=number, media_type=MediaType(kind),
                path=f"/fixture/{number}.mp4"))
        asset = f"asset-{kind}-{number}"
        with self.accounts.connect() as db:
            db.execute("INSERT OR IGNORE INTO assets VALUES (?,?,?,?,?,?)",
                       (asset, item_id, "local", "library", f"{number}.mp4", json.dumps({"facts": {"version": "v"}})))
            db.execute("INSERT OR REPLACE INTO watch_state VALUES (?,?,?,?,?,?,?,0)",
                       ((user or self.owner)["id"], asset, 100 if finished else 10, 100, int(finished), at, "s"))

    async def test_signals_come_from_watching_requests_follows_and_feedback(self):
        await self.watch("movie", 1)
        await self.watch("movie", 2, finished=False)
        self.service.store.save_job(Job(tmdb_id=3, media_type="movie", title="Cold Trail", user_id=self.owner["id"]))
        self.recs.feedback(self.owner["id"], Feedback(media_type="movie", tmdb_id=30, verdict="dismiss"))
        kinds = {(s.key, s.kind) for s in self.recs.signals(self.owner)}
        self.assertEqual(kinds, {("movie:1", "finished"), ("movie:2", "sampled"), ("movie:3", "requested"),
                                 ("movie:30", "dismissed")})

    async def test_fingerprint_changes_when_something_is_finished_not_as_it_plays(self):
        await self.watch("movie", 2, finished=False)
        before = self.recs.fingerprint(self.recs.signals(self.owner))
        with self.accounts.connect() as db:
            db.execute("UPDATE watch_state SET position=12, updated=?", (NOW + 60,))
        self.assertEqual(before, self.recs.fingerprint(self.recs.signals(self.owner)))
        await self.watch("movie", 2, finished=True)
        self.assertNotEqual(before, self.recs.fingerprint(self.recs.signals(self.owner)))

    async def test_schedule_waits_for_enough_new_and_their_period(self):
        await self.watch("movie", 1)
        data = self.recs.row(self.owner["id"])
        self.assertEqual(data["settings"]["cadence"], "weekly")
        self.assertTrue(self.recs.due(self.owner, data))  # nothing shown yet
        data.update(picks=[{"key": "movie:2"}], generated_at=NOW,
                    fingerprint=self.recs.fingerprint(self.recs.signals(self.owner)))
        data["settings"]["cadence"] = "daily"
        self.assertFalse(self.recs.due(self.owner, data, NOW + WEEK))  # nobody has looked at it: no cost
        data["visited_at"] = NOW + 60
        self.assertFalse(self.recs.due(self.owner, data, NOW + 2 * DAY))  # daily, but nothing new
        self.assertFalse(self.recs.due(self.owner, data, NOW + 2 * WEEK))  # nothing changed in two weeks
        self.assertTrue(self.recs.due(self.owner, data, NOW + 4 * WEEK))  # four weeks on, regardless
        await self.watch("movie", 3, at=NOW + 3600)
        self.assertFalse(self.recs.due(self.owner, data, NOW + DAY))  # one watch rarely changes a set
        self.assertTrue(self.recs.due(self.owner, data, NOW + 2 * WEEK))  # two weeks on, it counts
        await self.watch("movie", 5, at=NOW + 7200)
        self.recs.feedback(self.owner["id"], Feedback(media_type="movie", tmdb_id=30, verdict="dismiss"))
        self.assertEqual(self.recs.news(self.owner, data), 3)
        self.assertFalse(self.recs.due(self.owner, data, NOW + DAY / 2))  # not before their day
        self.assertTrue(self.recs.due(self.owner, data, NOW + DAY))  # three new things and a day
        data["settings"]["cadence"] = "3days"
        self.assertFalse(self.recs.due(self.owner, data, NOW + 2 * DAY))
        self.assertTrue(self.recs.due(self.owner, data, NOW + 3 * DAY))
        data["settings"]["cadence"] = "weekly"
        self.assertFalse(self.recs.due(self.owner, data, NOW + 3 * DAY))
        self.assertTrue(self.recs.due(self.owner, data, NOW + WEEK))
        for cadence in ("manual", "off"):  # only when they ask; never
            data["settings"]["cadence"] = cadence
            self.assertFalse(self.recs.due(self.owner, data, NOW + 30 * DAY))

    async def test_a_first_watch_replaces_the_popular_set_straight_away(self):
        await self.recs.generate(self.owner["id"], use_agent=False)
        data = self.recs.row(self.owner["id"])
        self.assertTrue(data["cold"])
        self.assertTrue(data["picks"])
        # Shelves of the best rated, to say what they thought of.
        self.assertEqual([shelf["title"] for shelf in data["shelves"]][:1], ["Best rated films"])
        await self.watch("movie", 1)
        self.assertTrue(self.recs.due(self.owner, data, NOW + 60))

    async def test_scored_set_without_a_model_leaves_out_what_they_know(self):
        await self.storage.save_config(SparrowConfig(tmdb_api_key="fixture-not-sent"))
        for n in (1, 2, 3):
            await self.watch("movie", n)
        await self.watch("tv", 20)
        self.recs.feedback(self.owner["id"], Feedback(media_type="movie", tmdb_id=4, verdict="dismiss"))
        data = await self.recs.generate(self.owner["id"])
        keys = [p["key"] for p in data["picks"]]
        self.assertEqual(data["source"], "scored")
        self.assertTrue(keys)
        self.assertFalse({"movie:1", "movie:2", "movie:3", "tv:20", "movie:4"} & set(keys))
        self.assertTrue(all(p["reason"] for p in data["picks"]))
        self.assertTrue(data["persona"])
        # Shelves under the picks, one reaching past the usual, each title once on the page.
        self.assertTrue(data["shelves"])
        self.assertIn("different", [shelf["kind"] for shelf in data["shelves"]])
        page = keys + [c["key"] for shelf in data["shelves"] for c in shelf["titles"]]
        self.assertEqual(len(page), len(set(page)))
        self.assertFalse({"movie:1", "movie:2", "movie:3", "tv:20", "movie:4"} & set(page))

    async def test_household_titles_are_offered_as_already_here(self):
        await self.storage.save_config(SparrowConfig(tmdb_api_key="fixture-not-sent"))
        for n in (1, 2, 3):
            await self.watch("movie", n)
        other = self.accounts.create_user("viewer", "fixture-password-456", "Viewer",
                                          invitation=self.accounts.invite("viewer", []))
        await self.watch("movie", 5, user=other)  # someone else's: in the library, unwatched by the owner
        data = await self.recs.generate(self.owner["id"])
        here = [p for p in data["picks"] if p["in_library"]]
        self.assertEqual([p["key"] for p in here], ["movie:5"])

    async def test_agent_picks_from_candidates_with_reasons_and_guardrails(self):
        for n in (1, 2, 3, 5):
            await self.watch("movie", n)
        await self.watch("tv", 20)
        await self.watch("tv", 21)
        calls = [
            response("taste", {}),
            response("candidates", {}),
            # Refused: a title it never saw, and one already watched.
            response("finish", {"persona": "You like crime.", "picks": [
                {"id": "movie:999", "title": "Invented", "reason": "Invented"},
                {"id": "movie:1", "title": "Harbour Heist", "reason": "Watched"},
                *[{"id": k, "title": name(k), "reason": "Fits"} for k in ("movie:4", "movie:6", "tv:22", "movie:7", "movie:8")]]}),
            # A slipped id: Little Robot's title with Bunny Town's id.
            response("finish", {"persona": "You go for crime films and nature series.", "interests": INTERESTS, "picks": [
                *[{"id": k, "title": name(k), "reason": f"Like what you watched ({k})"}
                  for k in ("movie:14", "movie:6", "tv:23", "movie:7", "movie:8")],
                {"id": "movie:31", "title": "Little Robot", "reason": "A warm robot story"}]}),
        ]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        with patch("backend.agents.recommendations.S.build", lambda *a, **k: []):  # picks only here
            data = await self.recs.generate(self.owner["id"])
        sessions = [x for x in self.service.store.get_sessions() if x.agent.value == "recommender"]
        self.assertEqual(data["source"], "agent", [str(b.get("content"))[:400] for x in sessions for m in x.messages
                                                   if isinstance(m.get("content"), list) for b in m["content"]
                                                   if b.get("type") == "tool_result" and b.get("is_error")])
        # The slipped id was put right from its title.
        self.assertEqual([p["key"] for p in data["picks"]], ["movie:14", "movie:6", "tv:23", "movie:7", "movie:8", "movie:30"])
        self.assertEqual(data["persona"], "You go for crime films and nature series.")
        session = self.service.store.get_session(data["session_id"])
        self.assertEqual(session.status, SessionStatus.CLOSED)
        self.assertEqual(session.agent, AgentKind.RECOMMENDER)
        refusal = next(b["content"] for m in session.messages if isinstance(m.get("content"), list)
                       for b in m["content"] if b.get("type") == "tool_result" and b.get("is_error"))
        self.assertIn("isn't one of the candidates", refusal)
        self.assertIn("already watched", refusal)
        self.assertNotIn("probably seen", refusal)  # over that limit, picks are swapped in code (test_for_you_reach)
        self.assertTrue(self.recs.row(self.owner["id"])["reserves"])

    async def test_agent_chooses_and_names_shelves_within_guardrails(self):
        for n in (1, 2, 3, 5):
            await self.watch("movie", n)
        real = S.build

        def build(scored, taste, *args, **kwargs):
            shelves = [s for s in real(scored, taste, *args, **kwargs) if s.id in ("like:movie:1", "different")]
            crime = sorted((s for s in scored if "Crime" in s.title.genres and not s.follows), key=lambda s: s.title.year)
            return shelves + [S.Shelf("genre:Crime", "More crime", "genre", "their genre", crime)]

        picks = [{"id": k, "title": name(k), "reason": "Crime, like what you watched"}
                 for k in ("movie:14", "movie:6", "movie:17", "movie:11", "movie:40", "movie:41")]
        calls = [
            response("taste", {}),
            response("candidates", {}),
            response("shelves", {}),
            # Refused: a name citing a title they haven't watched and a shelf
            # listed twice (the short one is dropped and the rest topped up).
            response("finish", {"persona": "You like crime.", "picks": picks, "shelves": [
                {"id": "like:movie:1", "title": "Heists and hard cops",
                 "leave_out": [f"movie:{n}" for n in range(4, 30)]},
                {"id": "like:movie:1", "title": "Heists again"},
                {"id": "genre:Crime", "title": "If you liked Gold Train"}]}),
            response("finish", {"persona": "You like tense crime films.", "picks": picks, "interests": INTERESTS, "shelves": [
                {"id": "like:movie:1", "title": "Heists and hard cops", "leave_out": ["movie:7"]},
                {"id": "different", "title": "Their themes, other genres"},
                {"id": "genre:Crime", "title": "Crime, oldest first"}]}),
        ]
        self.service.runtime._call_api = AsyncMock(side_effect=calls)
        with patch("backend.agents.recommendations.S.build", build):
            data = await self.recs.generate(self.owner["id"])
        sessions = [x for x in self.service.store.get_sessions() if x.agent.value == "recommender"]
        self.assertEqual(data["source"], "agent", [str(b.get("content"))[:400] for x in sessions for m in x.messages
                                                   if isinstance(m.get("content"), list) for b in m["content"]
                                                   if b.get("type") == "tool_result" and b.get("is_error")])
        names = [shelf["title"] for shelf in data["shelves"]]
        self.assertEqual(names[:2], ["Heists and hard cops", "Their themes, other genres"])
        heists = data["shelves"][0]["titles"]
        self.assertNotIn("movie:7", [c["key"] for c in heists])  # left out
        page = [p["key"] for p in data["picks"]] + [c["key"] for shelf in data["shelves"] for c in shelf["titles"]]
        self.assertEqual(len(page), len(set(page)))  # each title once; a shelf left too short is dropped
        session = self.service.store.get_session(data["session_id"])
        refusal = next(b["content"] for m in session.messages if isinstance(m.get("content"), list)
                       for b in m["content"] if b.get("type") == "tool_result" and b.get("is_error"))
        self.assertIn("haven't watched", refusal)
        self.assertIn("listed twice", refusal)
        self.assertNotIn("would keep fewer", refusal)  # too few left: topped up from the code's own choice

    async def test_liked_or_not_from_anywhere_shapes_the_page(self):
        await self.storage.save_config(SparrowConfig(tmdb_api_key="fixture-not-sent"))
        for n in (1, 2, 3, 5):
            await self.watch("movie", n)
        await self.recs.generate(self.owner["id"])
        view = (await self.client.get("/api/v1/recommendations")).json()
        # What they watched lately, waiting for a thumbs up or down.
        self.assertEqual({r["key"] for r in view["rate"]}, {"movie:1", "movie:2", "movie:3", "movie:5"})
        liked = await self.client.post("/api/v1/recommendations/feedback", json={
            "media_type": "movie", "tmdb_id": 1, "verdict": "liked"})
        self.assertNotIn("movie:1", [r["key"] for r in liked.json()["rate"]])
        verdict = await self.client.get("/api/v1/recommendations/verdict/movie/1")
        self.assertEqual(verdict.json(), {"verdict": "", "rating": "liked", "reason": ""})
        # Seen it from a shelf takes it off the shelf.
        shelf = view["shelves"][0]["titles"][0]
        after = (await self.client.post("/api/v1/recommendations/feedback", json={
            "media_type": shelf["media_type"], "tmdb_id": shelf["tmdb_id"], "verdict": "disliked"})).json()
        self.assertNotIn(shelf["key"], [c["key"] for s in after["shelves"] for c in s["titles"]])
        cleared = await self.client.post("/api/v1/recommendations/feedback", json={
            "media_type": "movie", "tmdb_id": 1, "verdict": "unrate"})
        self.assertIn("movie:1", [r["key"] for r in cleared.json()["rate"]])
        kinds = {(s.key, s.kind) for s in self.recs.signals(self.owner)}
        self.assertIn((shelf["key"], "disliked"), kinds)

    async def test_agent_that_does_not_finish_leaves_the_scored_set(self):
        for n in (1, 2, 3):
            await self.watch("movie", n)
        self.service.runtime._call_api = AsyncMock(side_effect=[response("taste", {}), SimpleNamespace(content=[])])
        data = await self.recs.generate(self.owner["id"])
        self.assertEqual(data["source"], "scored")
        self.assertTrue(data["picks"])
        sessions = [s for s in self.service.store.get_sessions() if s.agent == AgentKind.RECOMMENDER]
        self.assertTrue(all(s.status == SessionStatus.CLOSED for s in sessions))

    async def test_page_api_settings_feedback_and_refresh(self):
        await self.storage.save_config(SparrowConfig(tmdb_api_key="fixture-not-sent"))
        for n in (1, 2, 3):
            await self.watch("movie", n)
        first = await self.client.get("/api/v1/recommendations")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertIn(first.json()["state"], ("running", "ready"))
        await asyncio.gather(*list(self.recs.tasks))
        view = (await self.client.get("/api/v1/recommendations")).json()
        self.assertEqual(view["state"], "ready")
        shown = view["titles"]
        reserves = self.recs.row(self.owner["id"])["reserves"]
        gone = shown[0]
        view = (await self.client.post("/api/v1/recommendations/feedback", json={
            "media_type": gone["media_type"], "tmdb_id": gone["tmdb_id"], "verdict": "dismiss"})).json()
        self.assertNotIn(gone["key"], [p["key"] for p in view["titles"]])
        # A reserve takes its place when there is one.
        self.assertEqual(len(view["titles"]), len(shown) if reserves else len(shown) - 1)
        refused = await self.client.post("/api/v1/recommendations/refresh")
        self.assertEqual(refused.status_code, 429)
        off = await self.client.put("/api/v1/recommendations/settings", json={"cadence": "off", "kinds": "both"})
        self.assertEqual(off.json()["settings"]["cadence"], "off")
        bad = await self.client.put("/api/v1/recommendations/settings", json={"cadence": "hourly", "kinds": "both"})
        self.assertEqual(bad.status_code, 422)

    async def test_popular_picks_become_theirs_when_they_look_after_a_watch(self):
        await self.storage.save_config(SparrowConfig(tmdb_api_key="fixture-not-sent"))
        await self.client.get("/api/v1/recommendations")  # nothing watched yet: popular picks
        await asyncio.gather(*list(self.recs.tasks))
        self.assertTrue(self.recs.row(self.owner["id"])["cold"])
        await self.watch("movie", 1)
        looked = (await self.client.get("/api/v1/recommendations")).json()
        self.assertEqual(looked["state"], "running")  # theirs straight away, not at the next check
        await asyncio.gather(*list(self.recs.tasks))
        data = self.recs.row(self.owner["id"])
        self.assertFalse(data["cold"])
        again = (await self.client.get("/api/v1/recommendations")).json()
        self.assertEqual(again["state"], "ready")  # a personal set waits for its schedule
        self.assertEqual(self.recs.row(self.owner["id"])["generated_at"], data["generated_at"])

    async def test_a_restart_closes_a_set_that_was_being_chosen(self):
        from backend.agents.models import AgentSession

        session = AgentSession(agent=AgentKind.RECOMMENDER, user_id=self.owner["id"], model="glm-5.3")
        session.status = SessionStatus.HIBERNATING
        self.service.store.save_session(session)
        self.recs.update(self.owner["id"], state="running", started_at=NOW)
        with patch("backend.agents.service.asyncio.sleep", AsyncMock()):
            await self.service._boot_recovery()
        self.recs.start()
        await self.recs.stop()
        self.assertEqual(self.service.store.get_session(session.id).status, SessionStatus.CLOSED)
        self.assertEqual(self.recs.row(self.owner["id"])["state"], "ready")

    async def test_one_persons_picks_are_not_anothers(self):
        other = self.accounts.create_user("viewer", "fixture-password-456", "Viewer",
                                          invitation=self.accounts.invite("viewer", []))
        self.recs.update(self.owner["id"], picks=[{"key": "movie:9", "media_type": "movie", "tmdb_id": 9}],
                         generated_at=NOW, persona="Owner's taste")
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver",
            headers={"X-Sparrow-Request": "1"}, cookies={COOKIE: self.accounts.new_session(other["id"])})
        view = (await client.get("/api/v1/recommendations")).json()
        await client.aclose()
        self.assertNotEqual(view["persona"], "Owner's taste")
        self.assertNotIn("movie:9", [p.get("key") for p in view["titles"]])


if __name__ == "__main__":
    unittest.main()

"""Find beyond titles: people, studios, genres, years, languages and
subjects read from what was typed, each a section ranked on the title
index's scale; ranking for a person within a section; and the title facts
that feed it, fetched and kept by themselves."""

import asyncio
import json
import tempfile
import time
import unittest
from pathlib import Path

from backend.agents import taste as T
from backend.agents import title_concepts as C
from backend.agents.title_facts import TitleFacts, parse
from backend.agents.title_index import TitleSearch

# A slice of the real catalogue and its facts: what the benchmark's queries
# show (tests/evals/find_bench.py --fixture writes it).
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "find_concepts.json").read_text(encoding="utf-8"))


def build(directory) -> TitleSearch:
    search = TitleSearch(directory, lambda: "")
    search.store([tuple(r) for r in FIXTURE["titles"]])
    with search.facts._connect() as db:
        db.executemany(
            "INSERT INTO facts VALUES(:media_type,:tmdb_id,:genres,:language,:countries,:companies,:networks,"
            ":collection,:keywords,:cast_ids,:crew,:runtime,0)", FIXTURE["facts"])
        db.executemany("INSERT INTO people VALUES(?,?,?,?)", [(int(k), *v) for k, v in FIXTURE["people"].items()])
        for table in ("companies", "networks", "collections", "keywords"):
            db.executemany(f"INSERT INTO {table} VALUES(?,?)", [(int(k), v) for k, v in FIXTURE[table].items()])
    search.rebuild()
    return search


TEMP = tempfile.TemporaryDirectory()
SEARCH = build(TEMP.name)


def blocks(query, user=None):
    answer = SEARCH.search(query, user)
    found = [(s["name"], [t["title"] for t in s["titles"]]) for s in answer["sections"]]
    if answer["titles"]:
        found.insert(answer["titles_at"], ("Titles", [t["title"] for t in answer["titles"]]))
    return found, answer


def key(kind, title, year):
    index = SEARCH.index
    for i in range(index.size):
        if index.names[i] == title and int(index.years[i]) == year and index.kinds[i] == (kind == "tv"):
            return kind, index.ids[i]
    raise KeyError(title)


class ReadingTests(unittest.TestCase):
    def test_a_studio_comes_before_titles_that_only_name_it(self):
        found, answer = blocks("studio ghibli")
        self.assertEqual(found[0][0], "Studio Ghibli")
        self.assertIn("My Neighbor Totoro", found[0][1][:6])
        self.assertEqual(found[1][0], "Titles")
        self.assertIn("25th Anniversary Studio Ghibli Concert", found[1][1])
        self.assertEqual(answer["sections"][0]["label"], "Studio")
        self.assertFalse(answer["more"])  # a section explains the words: no live catalogue call

    def test_a_person_by_name_surname_typo_and_while_typing(self):
        for query in ("tom hanks", "hanks", "tom hankss", "tom han"):
            found, answer = blocks(query)
            self.assertEqual(found[0][0], "Tom Hanks", query)
            self.assertEqual(found[0][1][0], "Forrest Gump", query)
        _, answer = blocks("tom hanks")
        self.assertEqual(answer["sections"][0]["label"], "Actor")
        # Typo matches in titles go when a section names exactly what was typed.
        titles = dict(blocks("tom hanks")[0]).get("Titles", [])
        self.assertNotIn("Thanks for Sharing", titles)

    def test_a_surname_alone_is_a_whole_word(self):
        self.assertEqual(blocks("nolan")[0][0][0], "Christopher Nolan")
        found, _ = blocks("elf")  # not Danny Elfman
        self.assertEqual(found[0][0], "Titles")
        self.assertEqual(found[0][1][0], "Elf")

    def test_an_exact_year_then_the_rest_of_its_decade(self):
        found, answer = blocks("1980 sci fi")
        self.assertEqual([name for name, _ in found[:2]], ["Sci-fi from 1980", "More 80s sci-fi"])
        self.assertEqual(found[0][1][0], "The Empire Strikes Back")
        years = {t["year"] for t in answer["sections"][0]["titles"]}
        self.assertEqual(years, {"1980"})
        later = [int(t["year"]) for t in answer["sections"][1]["titles"]]
        self.assertTrue(all(1981 <= y <= 1989 for y in later), later)
        self.assertEqual(blocks("80s sci fi")[0][0][0], "80s sci-fi")

    def test_genres_kinds_languages_and_quality(self):
        found, answer = blocks("war movies")
        self.assertEqual(found[0][0], "War films")
        self.assertTrue(all(t["media_type"] == "movie" for t in answer["sections"][0]["titles"]))
        self.assertIn("Saving Private Ryan", found[0][1][:3])
        self.assertEqual(blocks("korean thriller")[0][0], ("Korean thrillers", blocks("korean thriller")[0][0][1]))
        self.assertEqual(blocks("korean thriller")[0][0][1][0], "Parasite")
        self.assertEqual(blocks("best war films")[0][0][1][0], "Schindler's List")
        self.assertEqual(blocks("anime")[0][0][0], "Anime")

    def test_two_people_together(self):
        found, _ = blocks("meg ryan tom hanks")
        self.assertEqual(found[0][0], "Meg Ryan · Tom Hanks")
        self.assertEqual(set(found[0][1][:2]), {"You've Got Mail", "Sleepless in Seattle"})

    def test_a_title_named_exactly_stays_first(self):
        for query, title in (("1917", "1917"), ("alien", "Alien"), ("the office", "The Office"), ("heat", "Heat")):
            found, answer = blocks(query)
            self.assertEqual(found[0], ("Titles", found[0][1]), query)
            self.assertEqual(found[0][1][0], title, query)
            self.assertEqual(answer["titles_at"], 0)

    def test_a_section_that_repeats_the_titles_is_left_out(self):
        names = [name for name, _ in blocks("alien")[0]]
        self.assertNotIn("Alien · Film series", names)  # the Alien films are the titles found

    def test_a_brand_gathers_its_studios_and_channels(self):
        found, answer = blocks("disney")
        self.assertEqual(found[0][0], "Disney")
        kinds = {t["media_type"] for t in answer["sections"][0]["titles"]}
        self.assertEqual(kinds, {"movie", "tv"})  # Walt Disney Pictures and Disney+

    def test_nothing_named_leaves_titles_alone(self):
        found, answer = blocks("dune")
        self.assertEqual([name for name, _ in found], ["Titles"])
        self.assertEqual(answer["sections"], [])


class SectionPageTests(unittest.TestCase):
    def test_a_section_opens_in_full_and_sorts(self):
        _, answer = blocks("war movies")
        key_ = answer["sections"][0]["key"]
        page = SEARCH.section(key_)
        self.assertEqual(page["name"], "War films")
        self.assertGreater(len(page["titles"]), len(answer["sections"][0]["titles"]))
        newest = [int(t["year"]) for t in SEARCH.section(key_, "newest")["titles"]]
        self.assertEqual(newest, sorted(newest, reverse=True))
        rated = SEARCH.section(key_, "rating")["titles"]
        self.assertGreaterEqual(rated[0]["rating"], rated[-1]["rating"])
        self.assertFalse(page["personal"])  # no one to rank for

    def test_keys_read_back_and_unknown_ones_are_refused(self):
        _, answer = blocks("1980 sci fi")
        for s in answer["sections"]:
            self.assertEqual(SEARCH.concepts.key_of(SEARCH.concepts.parse_key(s["key"])), s["key"])
        self.assertIsNone(SEARCH.section("p999999999"))
        self.assertIsNone(SEARCH.section("nonsense"))


class PersonalTests(unittest.TestCase):
    def person(self, *titles, kind="finished"):
        now = time.time()
        signals = [T.Signal(k, i, kind, now - 86400 * (n + 1)) for n, (k, i) in enumerate(titles)]
        return C.build_personal(SEARCH.concepts, SEARCH.facts, signals)

    def with_person(self, personal, query):
        SEARCH.personal = lambda user: personal
        try:
            return blocks(query, {"id": "someone"})
        finally:
            SEARCH.personal = None

    def test_a_family_household_sees_its_kind_of_film_first(self):
        family = self.person(key("movie", "frozen", 2013), key("movie", "moana", 2016),
                             key("movie", "toy story", 1995), key("movie", "coco", 2017),
                             key("movie", "zootopia", 2016), key("movie", "encanto", 2021))
        self.assertGreater(family.weight, 0)
        self.assertGreaterEqual(family.family, 0.5)
        before = blocks("studio ghibli")[0][0][1]
        after = self.with_person(family, "studio ghibli")[0][0][1]
        self.assertEqual(set(before[:5]) | set(after[:5]), set(before[:5]) | set(after[:5]))
        self.assertLess(after.index("My Neighbor Totoro"), before.index("My Neighbor Totoro"))
        if "Grave of the Fireflies" in after:
            self.assertGreater(after.index("Grave of the Fireflies"), before.index("Grave of the Fireflies"))
        # Same section, same titles: only the order is theirs.
        self.assertEqual(self.with_person(family, "studio ghibli")[0][0][0], "Studio Ghibli")

    def test_ranking_for_someone_never_moves_what_was_typed(self):
        dark = self.person(key("movie", "se7en", 1995), key("movie", "prisoners", 2013),
                           key("movie", "zodiac", 2007), key("movie", "oldboy", 2003))
        for query, title in (("1917", "1917"), ("heat", "Heat"), ("alien", "Alien")):
            found, _ = self.with_person(dark, query)
            self.assertEqual(found[0][0], "Titles", query)
            self.assertEqual(found[0][1][0], title, query)

    def test_what_they_are_watching_settles_which_title(self):
        watching = self.person(key("movie", "dune", 1984), kind="watching")
        self.assertGreater(watching.history[SEARCH.index.number(*key("movie", "dune", 1984))], 0)
        found, _ = self.with_person(watching, "dune")
        self.assertIn("Dune", found[0][1][:2])

    def test_turned_down_stays_down(self):
        disliked = self.person(key("movie", "toy story", 1995), kind="disliked")
        i = SEARCH.index.number(*key("movie", "toy story", 1995))
        self.assertEqual(disliked.history[i], -1.0)
        self.assertLess(SEARCH.concepts.personal_fit(i, disliked, section=True), 0)

    def test_for_yous_record_is_read_once_a_few_minutes(self):
        toy_story = key("movie", "toy story", 1995)

        class Recommendations:
            calls = 0

            def signals(self, user):
                Recommendations.calls += 1
                return [T.Signal(*toy_story, "finished", time.time() - 86400)]

            def row(self, user_id):
                return {"stated": None}

            def household(self, user):
                return {}

        source = C.PersonalSource(SEARCH, Recommendations())
        first = source({"id": "someone"})
        self.assertIs(source({"id": "someone"}), first)
        self.assertEqual(Recommendations.calls, 1)
        self.assertIn(SEARCH.index.number(*toy_story), first.seen)
        self.assertIsNone(source({}))

    def test_a_failing_taste_leaves_the_plain_order(self):
        def broken(user):
            raise RuntimeError("no taste today")

        SEARCH.personal = broken
        try:
            self.assertEqual(blocks("tom hanks", {"id": "someone"})[0], blocks("tom hanks")[0])
            key_ = SEARCH.search("tom hanks")["sections"][0]["key"]
            page = SEARCH.section(key_, "", {"id": "someone"})
            self.assertFalse(page["personal"])
            self.assertEqual(page["titles"], SEARCH.section(key_, "popular")["titles"])
        finally:
            SEARCH.personal = None

    def test_no_history_means_no_personal_order(self):
        nobody = self.person()
        self.assertEqual(nobody.weight, 0)
        self.assertEqual(self.with_person(nobody, "tom hanks")[0], blocks("tom hanks")[0])


class NamingTests(unittest.TestCase):
    def test_years_and_decades(self):
        self.assertEqual(C.decade_of("80s"), 1980)
        self.assertEqual(C.decade_of("1990s"), 1990)
        self.assertEqual(C.decade_of("eighties"), 1980)
        self.assertEqual(C.decade_of("00s"), 2000)
        self.assertIsNone(C.decade_of("80"))
        self.assertEqual(C.era_name(1980, 1989), "80s")
        self.assertEqual(C.era_name(1990, 1993), "early 90s")
        self.assertEqual(C.era_name(2000, 2009), "2000s")

    def test_plurals_fold(self):
        self.assertIn("comedy", C._fold("comedies"))
        self.assertIn("zombie", C._fold("zombies"))
        self.assertEqual(C._fold("boss"), ["boss"])


class FactsTests(unittest.TestCase):
    MOVIE = {
        "id": 8392, "title": "My Neighbor Totoro", "original_language": "ja", "origin_country": ["JP"],
        "genres": [{"id": 14, "name": "Fantasy"}, {"id": 16, "name": "Animation"}],
        "production_companies": [{"id": 10342, "name": "Studio Ghibli"}],
        "belongs_to_collection": None,
        "keywords": {"keywords": [{"id": 456, "name": "Mother"}]},
        "credits": {
            "cast": [{"id": 1, "name": "Noriko Hidaka", "order": 0, "popularity": 2.9, "known_for_department": "Acting"}],
            "crew": [{"id": 2, "name": "Hayao Miyazaki", "job": "Director", "popularity": 3.5},
                     {"id": 3, "name": "Joe Hisaishi", "job": "Original Music Composer", "popularity": 1.8},
                     {"id": 4, "name": "Someone", "job": "Gaffer", "popularity": 0.1}],
        },
        "runtime": 86,
    }
    SERIES = {
        "id": 1396, "name": "Breaking Bad", "original_language": "en", "origin_country": ["US"],
        "genres": [{"id": 18, "name": "Drama"}], "networks": [{"id": 174, "name": "AMC"}],
        "created_by": [{"id": 66633, "name": "Vince Gilligan"}],
        "keywords": {"results": [{"id": 1, "name": "Drug Dealer"}]},
        "aggregate_credits": {
            "cast": [{"id": 17419, "name": "Bryan Cranston", "order": 0, "total_episode_count": 62},
                     {"id": 9, "name": "Guest", "order": 1, "total_episode_count": 1},
                     {"id": 84497, "name": "Aaron Paul", "order": 2, "total_episode_count": 62}],
            "crew": [{"id": 5, "name": "Episode Director", "jobs": [{"job": "Director"}]},
                     {"id": 6, "name": "Dave Porter", "jobs": [{"job": "Original Music Composer"}]}],
        },
        "episode_run_time": [47],
    }

    def test_a_film_keeps_its_makers_and_a_series_its_creators(self):
        film = parse("movie", self.MOVIE)
        self.assertEqual(film["companies"], [[10342, "Studio Ghibli"]])
        self.assertEqual(film["keywords"], [[456, "mother"]])
        self.assertEqual(film["crew"], [[2, "d"], [3, "m"]])
        self.assertEqual(film["runtime"], 86)
        series = parse("tv", self.SERIES)
        self.assertEqual([c[0] for c in series["cast"]][:2], [17419, 84497])  # most episodes first
        self.assertEqual(series["crew"], [[66633, "c"], [6, "m"]])  # not the episode directors
        self.assertEqual(series["networks"], [[174, "AMC"]])
        self.assertIsNone(parse("movie", {"id": 1, "adult": True}))

    def test_fill_fetches_what_is_missing_and_marks_what_is_gone(self):
        with tempfile.TemporaryDirectory() as d:
            facts = TitleFacts(Path(d) / "facts.sqlite3")
            asked = []

            async def get(path, params):
                asked.append(path)
                if path == "/movie/8392":
                    return self.MOVIE
                if path == "/tv/1396":
                    return self.SERIES
                raise LookupError(path)

            done = asyncio.run(facts.fill(get, [("movie", 8392), ("tv", 1396), ("movie", 404)]))
            self.assertEqual(done, 3)
            self.assertEqual(facts.count(), 2)
            self.assertEqual(facts.names("companies"), {10342: "Studio Ghibli"})
            self.assertEqual(facts.people()[66633][0], "Vince Gilligan")
            asked.clear()
            self.assertEqual(asyncio.run(facts.fill(get, [("movie", 8392), ("movie", 404)])), 0)
            self.assertEqual(asked, [])  # nothing fetched twice, the missing one included

    def test_titles_the_catalogue_changed_are_fetched_again(self):
        with tempfile.TemporaryDirectory() as d:
            facts = TitleFacts(Path(d) / "facts.sqlite3")
            facts.store([("movie", 8392, parse("movie", self.MOVIE))])
            facts.set_meta("changes", "2000-01-01")

            async def get(path, params):
                if path == "/movie/changes":
                    return {"results": [{"id": 8392}, {"id": 77}], "total_pages": 1}
                return {"results": [], "total_pages": 1}

            stale = asyncio.run(facts.changed(get, {("movie", 8392)}))
            self.assertEqual(stale, 1)
            self.assertEqual(facts.count(), 0)



class LibrarySearchTests(unittest.TestCase):
    """The Library's search: Find's matching, kept to someone's own titles."""

    MINE = [("movie", 1891), ("movie", 1892), ("movie", 13)]  # Empire, Jedi, Forrest Gump

    def found(self, query):
        answer = SEARCH.within(query, self.MINE)
        return answer["keys"], answer["why"]

    def test_a_film_series_by_name_however_it_is_spaced(self):
        for query in ("starwars", "star wars", "star war", "Star Wars "):
            keys, why = self.found(query)
            self.assertEqual(set(keys), {"movie:1891", "movie:1892"}, query)
            self.assertEqual(why["movie:1891"], "Star Wars", query)

    def test_a_title_with_typos_and_no_reason_given(self):
        keys, why = self.found("emprie strikes")
        self.assertEqual(keys, ["movie:1891"])
        self.assertEqual(why, {})

    def test_people_find_their_titles_here(self):
        keys, why = self.found("hanks")
        self.assertEqual(keys, ["movie:13"])
        self.assertEqual(why["movie:13"], "Tom Hanks")

    def test_only_their_own_titles(self):
        self.assertEqual(self.found("toy story")[0], [])
        self.assertEqual(self.found("zzqx vrrb")[0], [])
        self.assertEqual(SEARCH.within("star wars", []), {"keys": [], "why": {}})


class SeriesTests(unittest.TestCase):
    """Titles found by name bring the rest of their film series when the words
    typed are in the series' name, or are its initials."""

    def titles(self, query):
        return [t["title"] for t in SEARCH.search(query)["titles"]]

    def test_a_series_word_brings_the_rest_of_the_series(self):
        found = self.titles("indiana")
        self.assertIn("Raiders of the Lost Ark", found)
        # Below the titles the word named.
        self.assertLess(found.index("Indiana Jones and the Last Crusade"), found.index("Raiders of the Lost Ark"))

    def test_words_from_one_title_bring_only_it(self):
        found = self.titles("temple of doom")
        self.assertIn("Indiana Jones and the Temple of Doom", found)
        self.assertNotIn("Raiders of the Lost Ark", found)
        self.assertNotIn("Indiana Jones and the Last Crusade", found)

    def test_initials_bring_the_series_too(self):
        found = self.titles("bttf")
        self.assertEqual(found[:2], ["Back to the Future", "Back to the Future Part II"])

    def test_the_library_finds_the_rest_of_a_series_and_says_why(self):
        answer = SEARCH.within("indiana", [("movie", 85), ("movie", 87), ("movie", 13)])
        self.assertEqual(set(answer["keys"]), {"movie:85", "movie:87"})
        self.assertEqual(answer["why"], {"movie:85": "Indiana Jones"})

    def test_the_library_finds_titles_by_their_initials(self):
        answer = SEARCH.within("bttf", [("movie", 105), ("movie", 13)])
        self.assertEqual(answer, {"keys": ["movie:105"], "why": {}})
        self.assertEqual(SEARCH.within("bttf", [("movie", 13)])["keys"], [])


if __name__ == "__main__":
    unittest.main()

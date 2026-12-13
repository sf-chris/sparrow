"""More on Tonight: each press adds rows made in code from someone's taste,
what the last set found and Find's index of the catalogue; different each
press, never what they've watched or turned down, inside what they keep
out, and only what's here for someone who can only watch."""

import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI

from backend.agents import more_rows as M
from backend.agents.account_api import COOKIE, install_accounts
from backend.agents.catalogue import Catalogue
from backend.agents.recommendations import Catalog, Feedback, install_recommendations
from backend.agents.service import AgentService
from backend.agents.title_index import TitleSearch
from backend.models import LibraryItem, MediaType, SparrowConfig
from backend.storage import Storage
from tests.test_recommendations import CATALOGUE, NOW, fetch

# The slice of the real catalogue Find's tests use (titles and their facts).
FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "find_concepts.json").read_text(encoding="utf-8"))
FACTS = {(f["media_type"], f["tmdb_id"]): f for f in FIXTURE["facts"]}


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


SEARCH_DIR = tempfile.TemporaryDirectory()
SEARCH = build(SEARCH_DIR.name)


def key(kind, title, year) -> str:
    index = SEARCH.index
    for i in range(index.size):
        if index.names[i] == title and int(index.years[i]) == year and index.kinds[i] == (kind == "tv"):
            return f"{kind}:{index.ids[i]}"
    raise KeyError(title)


DARK = [("movie", "se7en", 1995), ("movie", "prisoners", 2013), ("movie", "zodiac", 2007),
        ("movie", "oldboy", 2003), ("movie", "the silence of the lambs", 1991), ("movie", "heat", 1995)]
FAMILY = [("movie", "frozen", 2013), ("movie", "moana", 2016), ("movie", "toy story", 1995),
          ("movie", "coco", 2017), ("movie", "zootopia", 2016), ("movie", "encanto", 2021)]


def genres_of(k: str) -> set:
    kind, number = k.split(":")
    return set(json.loads(FACTS[(kind, int(number))]["genres"]))


class MoreTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = Storage(self.temp.name)
        await self.storage.load_all()
        await self.storage.save_config(SparrowConfig(tmdb_api_key="fixture-not-sent"))
        self.service = AgentService(self.storage, self.temp.name, AsyncMock())
        self.service.emit = AsyncMock()
        self.service.runtime._call_api = AsyncMock(side_effect=AssertionError("no model call in More"))
        self.env = patch.dict(os.environ, {"ZAI_API_KEY": ""})
        self.env.start()
        self.app = FastAPI()
        self.accounts = install_accounts(self.app, self.storage, lambda: self.service)
        self.owner = self.accounts.create_user("owner", "fixture-password-123", "Owner", bootstrap=True)
        Catalogue(self.storage, None)  # its tables: assets and watch state
        catalog = Catalog(Path(self.temp.name) / "taste.sqlite3", lambda: "fixture", get=fetch)
        self.recs = install_recommendations(self.app, self.accounts, self.storage, lambda: self.service, catalog)
        self.recs.model_call = lambda *_: None
        self.recs.title_search = SEARCH

    async def asyncTearDown(self):
        await asyncio.gather(*list(self.recs.tasks), return_exceptions=True)
        self.env.stop()
        self.temp.cleanup()

    def mark(self, titles, verdict="liked", user=None):
        for t in titles:
            kind, number = key(*t).split(":")
            self.recs.feedback((user or self.owner)["id"], Feedback(media_type=kind, tmdb_id=int(number),
                                                                    verdict=verdict))

    def presses(self, user, count):
        """Press More ``count`` times, sending back what was shown, as the page does."""
        rows, seen, out = [], [], []
        for _ in range(count):
            answer = self.recs.more_rows(user, rows, seen)
            out.append(answer)
            rows += [r["id"] for r in answer["rows"]]
            seen += [c["key"] for r in answer["rows"] for c in r["titles"]]
        return out

    async def here(self, kind, number, title):
        """A copy of the title in the household's library."""
        item_id = f"item-{kind}-{number}"
        await self.storage.add_library_item(LibraryItem(id=item_id, title=title, tmdb_id=number,
                                                        media_type=MediaType(kind), path=f"/fixture/{number}.mp4"))
        with self.accounts.connect() as db:
            db.execute("INSERT OR IGNORE INTO assets VALUES (?,?,?,?,?,?)",
                       (f"asset-{kind}-{number}", item_id, "local", "library", f"{number}.mp4",
                        json.dumps({"facts": {"version": "v"}})))

    async def test_each_press_brings_rows_it_has_not_shown(self):
        self.mark(DARK)
        answers = self.presses(self.owner, 3)
        ids, names, keys = set(), set(), set()
        for answer in answers:
            self.assertFalse(answer["done"])
            self.assertEqual(len(answer["rows"]), M.ROWS)
            bringing = 0
            for row in answer["rows"]:
                self.assertTrue(row["id"].startswith("more:"))
                self.assertNotIn(row["id"], ids)  # never the same row twice
                self.assertNotIn(row["title"].casefold(), names)
                self.assertGreaterEqual(len(row["titles"]), M.FEWEST)
                fresh = [c for c in row["titles"] if c["key"] not in keys]
                bringing += len(fresh) >= M.NEW_AT_LEAST  # repackaged, but mostly something new
                self.assertTrue(all(c["poster_url"] is None or c["poster_url"].startswith("http")
                                    for c in row["titles"]))
                ids.add(row["id"])
                names.add(row["title"].casefold())
                keys |= {c["key"] for c in row["titles"]}
            self.assertGreaterEqual(bringing, 3)
        # Different kinds of row, not one kind over and over.
        kinds = {row["kind"] for answer in answers for row in answer["rows"]}
        self.assertGreaterEqual(len(kinds), 3)
        self.assertTrue(any(row["title"].startswith(("More like", "More from", "With "))
                            for answer in answers for row in answer["rows"]))
        # Answered in code: no model and no catalogue call.
        self.service.runtime._call_api.assert_not_called()

    async def test_nothing_they_watched_or_turned_down(self):
        self.mark(DARK)
        first = self.presses(self.owner, 1)[0]
        dropped = first["rows"][0]["titles"][0]
        kind, number = dropped["key"].split(":")
        self.recs.feedback(self.owner["id"], Feedback(media_type=kind, tmdb_id=int(number), verdict="dismiss"))
        theirs = {key(*t) for t in DARK} | {dropped["key"]}
        for answer in self.presses(self.owner, 4):
            shown = {c["key"] for r in answer["rows"] for c in r["titles"]}
            self.assertFalse(shown & theirs)

    async def test_genres_they_keep_out_stay_out(self):
        self.mark(DARK)
        self.recs.set_stated(self.owner["id"], [], ["Thriller"], [])
        answers = self.presses(self.owner, 4)
        shown = [c["key"] for a in answers for r in a["rows"] for c in r["titles"]]
        self.assertTrue(shown)
        self.assertFalse([k for k in shown if 53 in genres_of(k)])  # 53: thrillers

    async def test_a_familys_rows_are_made_for_families(self):
        self.mark(FAMILY)
        answers = self.presses(self.owner, 3)
        shown = [c["key"] for a in answers for r in a["rows"] for c in r["titles"]]
        self.assertTrue(shown)
        # Without an age rating to go on, only titles made for families.
        self.assertFalse([k for k in shown if not genres_of(k) & {10751, 10762}])

    async def test_someone_new_still_gets_rows_and_it_keeps_going(self):
        answers = self.presses(self.owner, 8)
        for answer in answers:
            self.assertFalse(answer["done"], answer)
            self.assertTrue(answer["rows"])

    async def test_the_kinds_they_chose(self):
        self.mark(DARK)
        data = self.recs.row(self.owner["id"])
        data["settings"]["kinds"] = "movie"
        self.recs.save(self.owner["id"], data)
        answers = self.presses(self.owner, 2)
        shown = [c["key"] for a in answers for r in a["rows"] for c in r["titles"]]
        self.assertTrue(shown)
        self.assertTrue(all(k.startswith("movie:") for k in shown))

    async def test_someone_who_can_only_watch_gets_rows_from_whats_here(self):
        viewer = self.accounts.create_user("kid", "fixture-password-456", "Kid",
                                           invitation=self.accounts.invite("viewer"))
        self.assertEqual(self.recs.reach(viewer), "here")
        # Nothing to go on yet: nothing more, said plainly.
        nothing = self.recs.more_rows(viewer, [], [])
        self.assertTrue(nothing["done"])
        self.assertEqual(nothing["message"], M.NOTHING_HERE)
        self.mark(DARK, user=viewer)
        here = []
        for t in FIXTURE["titles"]:
            kind, number = t[0], t[1]
            if (kind, number) in FACTS and genres_of(f"{kind}:{number}") & {80, 53, 18} and len(here) < 40:
                await self.here(kind, number, t[2])
                here.append(f"{kind}:{number}")
        answers = self.presses(viewer, 12)
        shown = [c["key"] for a in answers for r in a["rows"] for c in r["titles"]]
        self.assertTrue(shown)
        self.assertTrue(set(shown) <= set(here))  # only what's here
        self.assertTrue(all(c["in_library"] for a in answers for r in a["rows"] for c in r["titles"]))
        self.assertTrue(answers[-1]["done"])  # a small library runs out, and says so
        self.assertEqual(answers[-1]["message"], M.NOTHING_HERE)

    async def test_the_last_sets_unshown_rows_and_pools_come_back(self):
        # The fictional catalogue of For you's tests, without Find's index.
        self.recs.title_search = SimpleNamespace(concepts=None, index=None, facts=None, personal=None)
        for number in (1, 2, 3):
            item_id = f"item-movie-{number}"
            await self.storage.add_library_item(LibraryItem(id=item_id, title=CATALOGUE[("movie", number)][0],
                                                            tmdb_id=number, media_type=MediaType("movie"),
                                                            path=f"/fixture/{number}.mp4"))
            with self.accounts.connect() as db:
                db.execute("INSERT OR IGNORE INTO assets VALUES (?,?,?,?,?,?)",
                           (f"asset-{number}", item_id, "local", "library", f"{number}.mp4",
                            json.dumps({"facts": {"version": "v"}})))
                db.execute("INSERT OR REPLACE INTO watch_state VALUES (?,?,?,?,?,?,?,0)",
                           (self.owner["id"], f"asset-{number}", 100, 100, 1, NOW, "s"))
        data = await self.recs.generate(self.owner["id"], use_agent=False)
        self.assertTrue(data["spare"])  # rows the set built and didn't show, kept
        shown_ids = {r["id"] for r in data["shelves"]}
        self.assertFalse(shown_ids & {s["id"] for s in data["spare"]})
        # This little catalogue's page already shows half of it; with only the
        # top picks on the page, the kept rows have new titles to bring.
        page = {c["key"] for c in data["picks"]}
        self.recs.page_taken = lambda user, data=None: ({"New for you"}, page)
        answers = self.presses(self.owner, 3)
        rows = [r for a in answers for r in a["rows"]]
        self.assertTrue(rows)
        self.assertTrue(all(r["id"].split(":")[1] in ("spare", "fresh", "wild", "reserves") for r in rows))
        shown = set(page)
        for row in rows:
            keys = [c["key"] for c in row["titles"]]
            self.assertFalse({"movie:1", "movie:2", "movie:3"} & set(keys))  # watched
            # What's on the page already (or in an earlier More row) goes to the back.
            fresh = [k for k in keys if k not in shown]
            self.assertEqual(keys[:len(fresh)], fresh)
            shown |= set(keys)
        self.assertGreaterEqual(len(set(shown) - page), M.NEW_AT_LEAST)

    async def test_with_everything_shown_it_repackages_rather_than_stop(self):
        # This little catalogue's page shows half of it already: More still
        # brings rows, new kinds of row made from what's been shown.
        self.recs.title_search = SimpleNamespace(concepts=None, index=None, facts=None, personal=None)
        for number in (1, 2, 3):
            item_id = f"item-movie-{number}"
            await self.storage.add_library_item(LibraryItem(id=item_id, title=CATALOGUE[("movie", number)][0],
                                                            tmdb_id=number, media_type=MediaType("movie"),
                                                            path=f"/fixture/{number}.mp4"))
            with self.accounts.connect() as db:
                db.execute("INSERT OR IGNORE INTO assets VALUES (?,?,?,?,?,?)",
                           (f"asset-{number}", item_id, "local", "library", f"{number}.mp4",
                            json.dumps({"facts": {"version": "v"}})))
                db.execute("INSERT OR REPLACE INTO watch_state VALUES (?,?,?,?,?,?,?,0)",
                           (self.owner["id"], f"asset-{number}", 100, 100, 1, NOW, "s"))
        data = await self.recs.generate(self.owner["id"], use_agent=False)
        page_names, _ = self.recs.page_taken(self.owner)
        answers = self.presses(self.owner, 4)
        rows = [r for a in answers for r in a["rows"]]
        self.assertTrue(rows)
        self.assertEqual(len({r["id"] for r in rows}), len(rows))  # each row once
        self.assertFalse({r["title"] for r in rows} & page_names)  # no name already on the page
        self.assertTrue(answers[-1]["done"])  # every kind of row used: it says so
        self.assertEqual(answers[-1]["message"], M.NOTHING)

    async def test_the_route(self):
        self.mark(DARK)
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://testserver",
            headers={"X-Sparrow-Request": "1"}, cookies={COOKIE: self.accounts.new_session(self.owner["id"])})
        try:
            answer = (await client.post("/api/v1/recommendations/more", json={"rows": [], "seen": []})).json()
            self.assertTrue(answer["rows"])
            again = (await client.post("/api/v1/recommendations/more", json={
                "rows": [r["id"] for r in answer["rows"]],
                "seen": [c["key"] for r in answer["rows"] for c in r["titles"]]})).json()
            self.assertFalse({r["id"] for r in again["rows"]} & {r["id"] for r in answer["rows"]})
            bad = await client.post("/api/v1/recommendations/more", json={"rows": [], "page": 2})
            self.assertEqual(bad.status_code, 422)
            # Opening a More row counts toward how often that kind of row gets opened.
            row = answer["rows"][0]
            counted = (await client.post("/api/v1/recommendations/events", json={"events": [
                {"shelf": row["id"], "kind": row["kind"], "action": "open"}]})).json()
            self.assertEqual(counted["counted"], 1)
        finally:
            await client.aclose()

    async def test_off_means_off(self):
        self.mark(DARK)
        data = self.recs.row(self.owner["id"])
        data["settings"]["cadence"] = "off"
        self.recs.save(self.owner["id"], data)
        answer = self.recs.more_rows(self.owner, [], [])
        self.assertEqual(answer["rows"], [])
        self.assertEqual(answer["message"], M.OFF)


if __name__ == "__main__":
    unittest.main()

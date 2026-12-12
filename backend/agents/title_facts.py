"""What Find knows about each title beyond its name: genres, language, where
it's from, its studios and channels, its film series, its catalogue keywords,
and the people who made it and star in it.

Fetched once per title from the catalogue (one details call with credits and
keywords), kept in ``title_facts.sqlite3`` beside the title index, and fetched
again when the catalogue says the title changed. A title the index learns
about gets its facts within minutes; the first fill of the whole index (about
140,000 calls) takes an hour or so and Find answers titles meanwhile.

Facts are stored as catalogue ids; names live once in their own tables.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Awaitable, Callable, Iterable, Optional

log = logging.getLogger(__name__)

CAST = 12  # top-billed cast kept per title
BATCH = 400  # titles fetched before a write
CHANGES_DAYS = 14  # the catalogue's changes list reaches back this far
# Crew kept, by role: d directs, c created the series, w wrote it, n wrote the
# book it's from, m wrote its music.
CREW_ROLES = {
    "Director": "d", "Screenplay": "w", "Writer": "w", "Novel": "n", "Author": "n",
    "Original Music Composer": "m",
}

Getter = Callable[[str, dict], Awaitable[dict]]


def parse(kind: str, data: dict) -> Optional[dict]:
    """A catalogue details answer (with credits and keywords appended) as
    stored facts, or None for one that isn't a film or series."""
    if not data.get("id") or data.get("adult"):
        return None
    keywords = data.get("keywords") or {}
    keywords = keywords.get("keywords") or keywords.get("results") or []
    credits = data.get("aggregate_credits") or data.get("credits") or {}
    cast = credits.get("cast") or []
    if kind == "tv":
        # A series' whole-run cast: who is in most of it first.
        cast = sorted(cast, key=lambda c: (-(c.get("total_episode_count") or 0), c.get("order", 999)))
    else:
        cast = sorted(cast, key=lambda c: c.get("order", 999))
    people: dict[int, tuple] = {}
    billed = []
    for n, c in enumerate(cast[:CAST]):
        if c.get("id") and c.get("name"):
            billed.append([int(c["id"]), n])
            people[int(c["id"])] = (c["name"], float(c.get("popularity") or 0), c.get("known_for_department") or "")
    crew = []
    for c in data.get("created_by") or []:
        if c.get("id") and c.get("name"):
            crew.append([int(c["id"]), "c"])
            people.setdefault(int(c["id"]), (c["name"], float(c.get("popularity") or 0), "Creator"))
    for c in credits.get("crew") or []:
        if kind == "tv" and not any((j.get("job") if isinstance(j, dict) else j) == "Original Music Composer"
                                    for j in (c.get("jobs") or [{"job": c.get("job")}])):
            continue  # a series' episode directors and writers aren't its makers
        jobs = [c["job"]] if c.get("job") else [j.get("job") for j in c.get("jobs") or []]
        for job in jobs:
            role = CREW_ROLES.get(job or "")
            if role and c.get("id") and c.get("name") and [int(c["id"]), role] not in crew:
                crew.append([int(c["id"]), role])
                people.setdefault(int(c["id"]), (c["name"], float(c.get("popularity") or 0),
                                                 c.get("known_for_department") or ""))
    countries = list(data.get("origin_country") or []) or [
        c.get("iso_3166_1") for c in data.get("production_countries") or [] if c.get("iso_3166_1")]
    collection = data.get("belongs_to_collection") or {}
    return {
        "genres": [int(g["id"]) for g in data.get("genres") or [] if g.get("id")],
        "language": data.get("original_language") or "",
        "countries": countries[:4],
        "companies": [[int(c["id"]), c.get("name") or ""] for c in (data.get("production_companies") or [])[:6]
                      if c.get("id")],
        "networks": [[int(c["id"]), c.get("name") or ""] for c in (data.get("networks") or [])[:4] if c.get("id")],
        "collection": [int(collection["id"]), collection.get("name") or ""] if collection.get("id") else None,
        "keywords": [[int(k["id"]), (k.get("name") or "").lower()] for k in keywords[:30] if k.get("id")],
        "cast": billed,
        "crew": crew[:12],
        "people": people,
        "runtime": int(data.get("runtime") or (data.get("episode_run_time") or [0])[0] or 0),
        "certification": "",
    }


class TitleFacts:
    """The stored facts, and the fill that keeps them complete."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(
                """CREATE TABLE IF NOT EXISTS facts (
                    media_type TEXT NOT NULL, tmdb_id INTEGER NOT NULL,
                    genres TEXT NOT NULL, language TEXT NOT NULL, countries TEXT NOT NULL,
                    companies TEXT NOT NULL, networks TEXT NOT NULL, collection INTEGER NOT NULL,
                    keywords TEXT NOT NULL, cast_ids TEXT NOT NULL, crew TEXT NOT NULL,
                    runtime INTEGER NOT NULL, fetched REAL NOT NULL,
                    PRIMARY KEY (media_type, tmdb_id));
                CREATE TABLE IF NOT EXISTS people (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, popularity REAL NOT NULL, department TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS companies (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS networks (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS collections (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS keywords (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS gone (
                    media_type TEXT NOT NULL, tmdb_id INTEGER NOT NULL, at REAL NOT NULL,
                    PRIMARY KEY (media_type, tmdb_id));
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);"""
            )

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def meta(self, key: str, default: str = "") -> str:
        with self._connect() as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key: str, value: str):
        with self._connect() as db:
            db.execute("INSERT INTO meta VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def store(self, found: Iterable[tuple[str, int, Optional[dict]]], at: Optional[float] = None):
        """Facts for some titles; None marks one the catalogue no longer has."""
        at = time.time() if at is None else at
        rows, gone, people, names = [], [], {}, {"companies": {}, "networks": {}, "collections": {}, "keywords": {}}
        for kind, tmdb_id, facts in found:
            if facts is None:
                gone.append((kind, tmdb_id, at))
                continue
            people.update(facts["people"])
            names["companies"].update(dict(facts["companies"]))
            names["networks"].update(dict(facts["networks"]))
            names["keywords"].update(dict(facts["keywords"]))
            if facts["collection"]:
                names["collections"][facts["collection"][0]] = facts["collection"][1]
            rows.append((
                kind, tmdb_id, json.dumps(facts["genres"]), facts["language"], json.dumps(facts["countries"]),
                json.dumps([c for c, _ in facts["companies"]]), json.dumps([c for c, _ in facts["networks"]]),
                facts["collection"][0] if facts["collection"] else 0,
                json.dumps([k for k, _ in facts["keywords"]]), json.dumps(facts["cast"]),
                json.dumps(facts["crew"]), facts["runtime"], at,
            ))
        with self._connect() as db:
            db.executemany("INSERT OR REPLACE INTO facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
            db.executemany("INSERT OR REPLACE INTO gone VALUES(?,?,?)", gone)
            db.executemany("INSERT OR REPLACE INTO people VALUES(?,?,?,?)",
                           [(pid, *person) for pid, person in people.items()])
            for table, values in names.items():
                db.executemany(f"INSERT OR REPLACE INTO {table} VALUES(?,?)", list(values.items()))

    def have(self) -> set[tuple[str, int]]:
        with self._connect() as db:
            return {(r[0], r[1]) for r in db.execute(
                "SELECT media_type, tmdb_id FROM facts UNION SELECT media_type, tmdb_id FROM gone")}

    def count(self) -> int:
        with self._connect() as db:
            return db.execute("SELECT COUNT(*) FROM facts").fetchone()[0]

    def forget(self, keys: Iterable[tuple[str, int]]):
        """Fetch these again: the catalogue says they changed."""
        keys = list(keys)
        with self._connect() as db:
            db.executemany("DELETE FROM facts WHERE media_type=? AND tmdb_id=?", keys)
            db.executemany("DELETE FROM gone WHERE media_type=? AND tmdb_id=?", keys)

    def rows(self) -> Iterable[sqlite3.Row]:
        db = self._connect()
        try:
            yield from db.execute("SELECT * FROM facts")
        finally:
            db.close()

    def some(self, keys: list[tuple[str, int]]) -> dict[tuple[str, int], sqlite3.Row]:
        """The stored facts of a few titles."""
        out = {}
        with self._connect() as db:
            for start in range(0, len(keys), 400):
                part = keys[start:start + 400]
                for r in db.execute("SELECT * FROM facts WHERE " + " OR ".join(
                        ["(media_type=? AND tmdb_id=?)"] * len(part)), [v for k in part for v in k]):
                    out[(r["media_type"], r["tmdb_id"])] = r
        return out

    def lookup(self, table: str, ids: Iterable[int]) -> dict[int, str]:
        """Names for some ids (people, keywords, companies…)."""
        ids = list(dict.fromkeys(int(i) for i in ids))
        out = {}
        with self._connect() as db:
            for start in range(0, len(ids), 500):
                part = ids[start:start + 500]
                out.update({r[0]: r[1] for r in db.execute(
                    f"SELECT id, name FROM {table} WHERE id IN ({','.join('?' * len(part))})", part)})
        return out

    def names(self, table: str) -> dict[int, str]:
        with self._connect() as db:
            return {r[0]: r[1] for r in db.execute(f"SELECT id, name FROM {table}")}

    def people(self, ids: Optional[set] = None) -> dict[int, tuple[str, float, str]]:
        """Everyone's name, popularity and department, or only these ids'."""
        with self._connect() as db:
            rows = db.execute("SELECT id, name, popularity, department FROM people")
            return {r[0]: (r[1], r[2], r[3]) for r in rows if ids is None or r[0] in ids}

    # Fetching --------------------------------------------------------------

    async def fetch(self, get: Getter, kind: str, tmdb_id: int) -> Optional[dict]:
        extra = "aggregate_credits,keywords" if kind == "tv" else "credits,keywords"
        try:
            data = await get(f"/{kind}/{tmdb_id}", {"append_to_response": extra, "language": "en-US"})
        except LookupError:
            return None  # the catalogue no longer has it
        return parse(kind, data)

    async def fill(self, get: Getter, wanted: list[tuple[str, int]], stop: Optional[Callable[[], bool]] = None,
                   on_batch: Optional[Callable[[int], None]] = None) -> int:
        """Fetch facts for every wanted title not yet stored, best known first
        (the order given). Returns how many were fetched."""
        have = await asyncio.to_thread(self.have)
        todo = [k for k in wanted if k not in have]
        done = 0
        for start in range(0, len(todo), BATCH):
            if stop and stop():
                break
            chunk = todo[start:start + BATCH]
            results = await asyncio.gather(*[self.fetch(get, kind, tmdb_id) for kind, tmdb_id in chunk],
                                           return_exceptions=True)
            found = [(kind, tmdb_id, r) for (kind, tmdb_id), r in zip(chunk, results)
                     if not isinstance(r, BaseException)]
            failed = len(chunk) - len(found)
            if failed > len(chunk) // 2:
                error = next(r for r in results if isinstance(r, BaseException))
                await asyncio.to_thread(self.store, found)
                raise error
            await asyncio.to_thread(self.store, found)
            done += len(found)
            if on_batch:
                on_batch(done)
        return done

    async def changed(self, get: Getter, known: set[tuple[str, int]]) -> int:
        """Forget the facts of titles the catalogue changed since the last
        look (at most two weeks back), so the next fill fetches them again."""
        today = date.today()
        last = self.meta("changes")
        start = max(date.fromisoformat(last) if last else today - timedelta(days=1),
                    today - timedelta(days=CHANGES_DAYS - 1))
        if start >= today:
            return 0
        stale = []
        for kind in ("movie", "tv"):
            page, pages = 1, 1
            while page <= min(pages, 100):
                data = await get(f"/{kind}/changes", {"start_date": start.isoformat(),
                                                      "end_date": today.isoformat(), "page": page})
                pages = int(data.get("total_pages") or 1)
                stale += [(kind, int(r["id"])) for r in data.get("results") or []
                          if r.get("id") and (kind, int(r["id"])) in known]
                page += 1
        await asyncio.to_thread(self.forget, stale)
        self.set_meta("changes", today.isoformat())
        return len(stale)

"""More on Tonight: rows made on demand, in code, for someone who keeps
looking for something to watch.

Each press adds a few rows (``ROWS``) with no model call and no catalogue
call. They come from four lanes that take turns, led by a different lane
each press so presses feel different:

1. their taste, read through Find's index of the catalogue: more like a
   favourite, a director or actor they like, the rest of a film series they
   started, a subject in a genre they watch, a studio behind what they like;
2. what the last set found but didn't show: its unchosen rows, and the rest
   of the New releases, Wildcards and picks pools;
3. their genres by decade, and a language they watch;
4. wider: the best, the classics and the newest of their genres, the best
   of genres they never watch, then every genre by decade, so it seldom
   runs out.

A row whose name is already on the page waits for another press, and no
row comes twice. Rows that bring a few titles not shown yet come first,
with titles already on the page at the back; when those run short, new
kinds of row made from what's been shown fill the press (repackaged), so
there's always somewhere new to look until every kind of row is used.

Everything For you keeps to holds here too: nothing they've watched,
marked or turned down, no genre they keep out, inside their limits and
habits (adult ratings, formats, a family's titles) and the kinds they
chose. Someone who can only watch gets rows from what's here, as their For
you is.
"""

from __future__ import annotations

import hashlib
import json
import random
import time
import weakref
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Optional

import numpy as np

from . import shelves as S
from . import taste as T
from . import title_concepts as C
from .title_index import words

ROWS = 4  # rows a press adds
SHOW = S.SHOW  # titles a row shows
FEWEST = 5  # fewer and it isn't a row
NEW_AT_LEAST = 3  # titles a row brings that aren't on the page yet
LOOKS = 24  # rows tried per press before saying there's no more
POOL = 60  # titles a row is chosen from
KEEP = 120  # seconds a person's reading is kept between presses
SPARE = 10  # unchosen rows a set keeps for More
SPARE_TITLES = 14
DONE = {"finished", "watching", "requested", "followed", "disliked", "dismissed", "seen", "liked", "abandoned",
        "wanted", "dropped"}
DECADES = (2020, 2010, 2000, 1990, 1980, 1970, 1960)
# Where to start for someone with no taste yet: the genres most people watch.
COMMON = ("drama", "comedy", "thriller", "action", "scifi", "crime", "animation", "adventure", "mystery",
          "romance", "fantasy", "horror", "documentary", "family", "history", "war", "western", "music")
NEVER_WILD = {"reality", "soap", "talk", "news", "kids", "family"}  # not a wildcard genre
LOW_VALUE_TV = {"News", "Reality", "Soap", "Talk"}
SERIES_LIKE = {"Director": "More from", "Creator": "More from", "Writer": "More from", "Actor": "With"}
NOTHING = "Nothing more that suits you right now. Try again after you’ve watched or marked a few more."
NOTHING_HERE = "That’s everything here that suits you for now."
OFF = "For you is off, so there’s nothing more to show. Choose how often under For you."


@dataclass
class Recipe:
    """One row More could make."""

    id: str  # stable: "more:…"
    title: str
    kind: str  # a For you row kind (recommendations.ROW_KINDS), for counting what gets opened
    cons: Optional[dict] = None  # what it asks of Find's index
    cards: Optional[list] = None  # or titles already chosen (a kept row)
    like: str = ""  # a title key: ordered by likeness to it
    ordered: bool = False  # a film series, in its order
    reason: str = ""


@dataclass
class Reading:
    """What More reads about one person, kept a couple of minutes."""

    stamp: str
    at: float
    user: dict
    data: dict
    kinds: str
    reach: str
    exclude: set
    library: dict
    known: dict
    taste: Optional[T.Taste]
    ways: Optional[S.Habits]
    ceiling: Optional[int]
    personal: Optional[C.Personal]
    search: object
    page_names: set
    page_keys: set
    library_numbers: np.ndarray = field(default_factory=lambda: np.zeros(0, np.int64))


def cons_of(entities=(), genres=(), languages=(), years=None, quality=(), kind=None) -> dict:
    return {"entities": list(entities), "genres": list(genres), "languages": list(languages), "countries": [],
            "kind": kind, "quality": list(quality), "years": years, "exclude": None,
            "year_quality": "decade" if years else ""}


def _split(key: str) -> tuple[str, int]:
    kind, _, number = key.partition(":")
    return kind, int(number)


# Each TMDB genre id as one of Find's genre words ("g.scifi").
GENRE_KEY: dict[int, str] = {}
for _key, (_s, _p, _film, _series, _w) in C.GENRES.items():
    for _g in [*_film, *_series]:
        GENRE_KEY.setdefault(_g, _key)


class More:
    def __init__(self, recs):
        self.recs = recs
        self._readings: dict[str, Reading] = {}
        self._series = weakref.WeakKeyDictionary()  # concepts -> {title number: film series concept}

    def search(self):
        from . import title_index

        return self.recs.title_search or title_index.current()

    # Reading the person -----------------------------------------------------

    def reading(self, user: dict) -> Reading:
        from .recommendations import rating_ceiling

        recs = self.recs
        now = time.time()
        data = recs.row(user["id"])
        signals = recs.signals(user, now)
        library = recs.household(user)
        stamp = hashlib.sha256(json.dumps(
            [recs.fingerprint(signals), sorted(library), data.get("generated_at"), data.get("stated"),
             data["settings"], (data.get("here") or {}).get("at")], sort_keys=True, default=str).encode()).hexdigest()
        hit = self._readings.get(user["id"])
        if hit and hit.stamp == stamp and now - hit.at < KEEP:
            return hit
        search = self.search()
        concepts = getattr(search, "concepts", None)
        weights = T.weights(signals, now)
        heavy = sorted((k for k in weights if weights[k]), key=lambda k: -abs(weights[k]))[:60]
        known = self.titles(heavy, search)
        taste = ways = ceiling = None
        if any(s.kind in T.POSITIVE and s.key in known for s in signals):
            profiles = recs.profiles.get(known)
            taste = T.apply_stated(T.build_taste(signals, known, now, profiles=profiles), data.get("stated"))
            taste.idf = T.keyword_idf(known.values())
            ways = S.habits(taste, known)
            ceiling = rating_ceiling(taste, known)
        personal = None
        if concepts is not None:
            source = getattr(search, "personal", None)
            if source:
                try:
                    personal = source(user)
                except Exception:  # their order is a nicety; More still answers
                    personal = None
            if personal is None:
                personal = C.build_personal(concepts, search.facts, signals, data.get("stated"), library, now)
        names, keys = recs.page_taken(user, data)
        numbers = np.zeros(0, np.int64)
        if concepts is not None and library:
            found = [search.index.number(*_split(k)) for k in library]
            numbers = np.array(sorted(n for n in found if n is not None), dtype=np.int64)
        reading = Reading(stamp, now, user, data, data["settings"].get("kinds", "both"), recs.reach(user),
                          {s.key for s in signals if s.kind in DONE}, library, known, taste, ways, ceiling,
                          personal, search, names, keys, numbers)
        if len(self._readings) > 64:
            self._readings.clear()
        self._readings[user["id"]] = reading
        return reading

    def titles(self, keys: list[str], search) -> dict[str, T.Title]:
        """Facts for some titles: the catalogue's details where For you has
        fetched them, else what Find's index holds (no age rating then)."""
        from .recommendations import normalise_genres

        out = self.recs.catalog.cached_titles(keys)
        missing = [k for k in keys if k not in out]
        index = getattr(search, "index", None)
        facts = getattr(search, "facts", None)
        if not missing or index is None or facts is None:
            return out
        rows = facts.some([_split(k) for k in missing])
        if not rows:
            return out
        decoded = {kt: (json.loads(r["genres"]), json.loads(r["keywords"])[:20], json.loads(r["cast_ids"])[:5],
                        json.loads(r["crew"])) for kt, r in rows.items()}
        keyword_names = facts.lookup("keywords", {k for _, kw, _, _ in decoded.values() for k in kw})
        people_names = facts.lookup("people", {pid for _, _, cast, crew in decoded.values()
                                               for pid in [*(p for p, _ in cast), *(p for p, role in crew
                                                                                   if role in ("d", "c"))]})
        for (kind, tmdb_id), (genres, kw, cast, crew) in decoded.items():
            i = index.number(kind, tmdb_id)
            if i is None:
                continue
            r = rows[(kind, tmdb_id)]
            year = int(index.years[i])
            makers = [pid for pid, role in crew if role == ("c" if kind == "tv" else "d")]
            t = T.Title(
                media_type=kind, tmdb_id=tmdb_id, title=index.names[i], year=str(year) if year else "",
                genres=[C.TMDB_GENRES[g] for g in genres if g in C.TMDB_GENRES],
                keywords=[keyword_names[k] for k in kw if k in keyword_names],
                cast=[people_names[p] for p, _ in cast if p in people_names],
                directors=[people_names[p] for p in makers if p in people_names],
                language=r["language"] or "", countries=json.loads(r["countries"] or "[]"),
                rating=float(index.ratings[i]), votes=int(index.votes[i]),
                collection_id=int(r["collection"] or 0))
            out[f"{kind}:{tmdb_id}"] = normalise_genres(t)
        return out

    def series_map(self, concepts) -> dict[int, int]:
        """Each title's film series (a concept number), once per index."""
        hit = self._series.get(concepts)
        if hit is None:
            hit = {}
            for c, concept in enumerate(concepts.concepts):
                if concept.kind == "franchise":
                    for n in concepts.members[c][0].tolist():
                        hit.setdefault(int(n), c)
            self._series[concepts] = hit
        return hit

    # The rows it could make ---------------------------------------------------

    def recipes(self, r: Reading) -> list[list[Recipe]]:
        lanes: list[list[Recipe]] = [[], [], [], []]
        rng = random.Random(f"{r.user['id']}:{date.today().toordinal()}")
        if r.reach != "here":
            for shelf in r.data.get("spare", []):
                lanes[1].append(Recipe(f"more:spare:{shelf['id']}", shelf["title"], shelf["kind"],
                                       cards=shelf["titles"]))
            rotating = r.data.get("rotating", {})
            for pool, name, kind in (("fresh", "More new releases", "fresh"), ("wild", "More wildcards", "wild")):
                if rotating.get(pool):
                    lanes[1].append(Recipe(f"more:{pool}", name, kind, cards=rotating[pool]))
            if r.data.get("reserves"):
                lanes[1].append(Recipe("more:reserves", "More picks for you", "top", cards=r.data["reserves"]))
            rng.shuffle(lanes[1])
        search = r.search
        concepts = getattr(search, "concepts", None)
        if concepts is None:
            return lanes
        p = r.personal or C.Personal()
        by_key = concepts.by_key
        kind = r.kinds if r.kinds in ("movie", "tv") else None
        # Their genres, strongest first (everyday words), none they keep out.
        weights: Counter = Counter()
        for gid, w in p.genres.items():
            if gid in GENRE_KEY:
                weights[GENRE_KEY[gid]] += w
        never = {GENRE_KEY[g] for g in C.TMDB_GENRES if g in GENRE_KEY and p.never and p.never >> C.GENRE_BIT[g] & 1}
        theirs = [g for g, _ in weights.most_common() if g not in never and f"g.{g}" in by_key]
        family = p.family >= 0.3
        starting = [g for g in COMMON if g not in never and (family or g not in ("family", "kids", "animation"))]
        genres = (theirs + [g for g in starting if g not in theirs]) if theirs else starting
        top = [by_key[f"g.{g}"] for g in genres if f"g.{g}" in by_key]
        decades = [d for d, _ in sorted(p.decades.items(), key=lambda dw: -dw[1]) if d >= 1920][:3] or [2010, 2000, 1990]

        # 1. Their taste: more like a favourite, people, film series they
        # started, subjects, studios, taking turns.
        likes, people, started_rows, subjects = [], [], [], []
        if r.taste:
            seeds = [k for k, _ in r.taste.seeds[:8]]
            shown = {k: c["title"] for k, c in self.cards(seeds, search).items()}
            for key in seeds:
                n = search.index.number(*_split(key))
                first = int(concepts.gfirst[n]) if n is not None else 255
                gid = next((g for g, b in C.GENRE_BIT.items() if b == first), None)
                g = by_key.get(f"g.{GENRE_KEY.get(gid, '')}")
                if key in shown and g is not None:
                    likes.append(Recipe(f"more:like:{key}", f"More like {shown[key]}", "like",
                                             cons=cons_of(genres=[g], kind=kind), like=key,
                                             reason=f"Like {shown[key]}"))
        for pid, _ in sorted(p.people.items(), key=lambda pw: -pw[1])[:8]:
            c = by_key.get(f"p{pid}")
            if c is None or concepts.concepts[c].label not in SERIES_LIKE:
                continue
            person = concepts.concepts[c]
            words_ = SERIES_LIKE[person.label]
            people.append(Recipe(f"more:p{pid}", f"{words_} {person.name}", "person",
                                     cons=cons_of([c], kind=kind), reason=f"{words_} {person.name}"))
        started = Counter()
        series = self.series_map(concepts)
        for n, v in p.history.items():
            if v > 0 and n in series:
                started[series[n]] += 1
        for c, _ in started.most_common(4):
            started_rows.append(Recipe(f"more:{concepts.concepts[c].key}", f"More {concepts.concepts[c].name}",
                                     "like", cons=cons_of([c]), ordered=True))
        for kid, _ in sorted(p.keywords.items(), key=lambda kw: -kw[1])[:6]:
            c = by_key.get(f"k{kid}")
            if c is None:
                continue
            cons = cons_of([c], genres=top[:1], kind=kind)
            subjects.append(Recipe(f"more:{concepts.key_of(cons)}", concepts.name_of(cons)[0], "strand", cons=cons))
        lanes[0] = self.turns([self.stir(group, rng) for group in
                               (likes, people, started_rows, subjects, self.studios(r, concepts, kind))], rng)

        # 2. Their genres by decade; a language they watch.
        eras = []
        for d in decades:
            for g in top[:4]:
                cons = cons_of(genres=[g], years=(d, d + 9), kind=kind)
                eras.append(Recipe(f"more:{concepts.key_of(cons)}", concepts.name_of(cons)[0], "genre", cons=cons))
        for code, w in sorted(p.languages.items(), key=lambda lw: -lw[1]):
            c = by_key.get(f"l.{code}")
            if code in ("en", "") or w < 0.15 or c is None:
                continue
            for cons in (cons_of(languages=[c], genres=top[:1], kind=kind), cons_of(languages=[c], kind=kind)):
                eras.append(Recipe(f"more:{concepts.key_of(cons)}", concepts.name_of(cons)[0], "language", cons=cons))
        lanes[2] = self.stir(eras, rng)

        # 3. Wider, and every genre by decade after that.
        wide = []
        for g in top[:4]:
            for quality, row_kind in (("best", "top"), ("classic", "top"), ("new", "fresh")):
                cons = cons_of(genres=[g], quality=[quality], kind=kind)
                wide.append(Recipe(f"more:{concepts.key_of(cons)}", concepts.name_of(cons)[0], row_kind, cons=cons))
        wild = [g for g in COMMON if g not in theirs and g not in never and g not in NEVER_WILD
                and f"g.{g}" in by_key]
        for g in wild:
            cons = cons_of(genres=[by_key[f"g.{g}"]], quality=["best"], kind=kind)
            wide.append(Recipe(f"more:wild:{g}", concepts.name_of(cons)[0], "wild", cons=cons))
        wide = self.stir(wide, rng)
        for d in DECADES:
            for g in top:
                cons = cons_of(genres=[g], years=(d, d + 9), kind=kind)
                wide.append(Recipe(f"more:{concepts.key_of(cons)}", concepts.name_of(cons)[0], "genre", cons=cons))
        for g in top:
            cons = cons_of(genres=[g], quality=["popular"], kind=kind)
            wide.append(Recipe(f"more:{concepts.key_of(cons)}", concepts.name_of(cons)[0], "popular", cons=cons))
        lanes[3] = wide
        return lanes

    @staticmethod
    def turns(groups: list[list[Recipe]], rng: random.Random) -> list[Recipe]:
        """One from each group in turn (the order of turns shuffled daily)."""
        groups = [list(g) for g in groups if g]
        rng.shuffle(groups)
        out = []
        while any(groups):
            for g in groups:
                if g:
                    out.append(g.pop(0))
        return out

    @staticmethod
    def stir(recipes: list[Recipe], rng: random.Random) -> list[Recipe]:
        """Mostly strongest first, loosened a little each day."""
        return [r for _, r in sorted(((n + rng.random() * 3, r) for n, r in enumerate(recipes)),
                                     key=lambda pair: pair[0])]

    def studios(self, r: Reading, concepts, kind) -> list[Recipe]:
        """Studios behind two or more of what they like (not the giants)."""
        p, search = r.personal, r.search
        if p is None:
            return []
        liked = [n for n, v in sorted(p.history.items(), key=lambda nv: -nv[1]) if v > 0][:25]
        rows = search.facts.some([search.index.key(n) for n in liked])
        counts = Counter(cid for row in rows.values() for cid in json.loads(row["companies"])[:2])
        names = search.facts.lookup("companies", list(counts))
        out, seen = [], set()
        for cid, count in counts.most_common(8):
            if count < 2:
                break
            key = studio_key(names.get(cid, ""), concepts.by_key)
            if not key or key in seen:
                continue
            seen.add(key)
            c = concepts.by_key[key]
            if concepts.concepts[c].size > 600:
                continue  # a giant's row is no particular kind of thing
            out.append(Recipe(f"more:{key}", concepts.concepts[c].name, "genre", cons=cons_of([c], kind=kind),
                              reason=concepts.concepts[c].name))
        return out

    # Making a row -------------------------------------------------------------

    def candidates(self, r: Reading, recipe: Recipe) -> list[int]:
        concepts = r.search.concepts
        personal = r.personal
        if recipe.like:
            seed = T.Signal(*_split(recipe.like), "liked", r.at)
            personal = C.build_personal(concepts, r.search.facts, [seed], now=r.at)
        if recipe.ordered:
            nums, _ = concepts.members_of(recipe.cons)
            return sorted(nums.tolist(), key=lambda n: int(concepts.years[n]) or 9999)
        if r.reach == "here":
            nums, belong = concepts.members_of(recipe.cons)
            keep = np.isin(nums, r.library_numbers)
            nums, belong = nums[keep], belong[keep]
            if not len(nums):
                return []
            score = concepts.base_scores(recipe.cons, nums, belong)
            if personal is not None:
                score = score + np.array([concepts.personal_fit(int(n), personal, section=True) for n in nums])
            return nums[np.argsort(-score)][:POOL].tolist()
        found = concepts.section(recipe.cons, personal, limit=POOL)
        return found["numbers"] if found else []

    def fits(self, r: Reading, t: T.Title, profile, ordered: bool) -> bool:
        from .recommendations import suits_here

        if r.reach == "here":
            return r.taste is not None and suits_here(t, profile, r.taste, r.ceiling)
        if t.media_type == "tv" and set(t.genres) & LOW_VALUE_TV and not (
                r.taste and set(t.genres) & set(r.taste.facets.get("genres", {}))):
            return False  # news, reality, soaps and talk only for people who watch them
        if r.taste is None:
            return True
        s = T.Scored(t, 0.0, {}, [], {}, profile=profile)
        return S.acceptable(s, r.taste) if ordered else S.suitable(s, r.taste, r.ways)

    def open(self, r: Reading, key: str) -> bool:
        """Not already theirs, and a kind they chose."""
        if key in r.exclude:
            return False
        return r.kinds not in ("movie", "tv") or key.startswith(r.kinds + ":")

    def make(self, r: Reading, recipe: Recipe, seen: set, fresh_at_least: int = NEW_AT_LEAST) -> Optional[dict]:
        if recipe.cards is not None:
            cards = [c for c in recipe.cards if self.open(r, c["key"])]
        else:
            concepts = r.search.concepts
            never = r.personal.never if r.personal else 0
            numbers = [n for n in self.candidates(r, recipe) if not (never and int(concepts.gmask[n]) & never)]
            keys = [k for k in (f"{a}:{b}" for a, b in (r.search.index.key(n) for n in numbers)) if self.open(r, k)]
            titles = self.titles(keys, r.search)
            profiles = self.recs.profiles.get(titles)
            kept = [T.Scored(titles[k], 0.0, {}, [], {}, profile=profiles.get(k)) for k in keys
                    if k in titles and self.fits(r, titles[k], profiles.get(k), recipe.ordered)]
            if not recipe.ordered:
                # One a film series and two a director, as on For you's rows;
                # titles on the page already go to the back first.
                kept = [s for s in kept if s.key not in seen] + [s for s in kept if s.key in seen]
                kept = S.fill(kept, "both", per_maker=2, limit=POOL)
            shown = self.cards([s.key for s in kept], r.search)
            reason = recipe.reason or recipe.title
            cards = [{**shown[s.key], "reason": reason} for s in kept if s.key in shown]
        for c in cards:
            c["in_library"] = c["key"] in r.library or bool(c.get("in_library"))
            c["item_id"] = r.library.get(c["key"], c.get("item_id", ""))
        fresh = [c for c in cards if c["key"] not in seen]
        again = [c for c in cards if c["key"] in seen]
        if len(fresh) < fresh_at_least or len(fresh) + len(again) < FEWEST:
            return None
        chosen = cards if recipe.ordered else fresh + again
        return {"id": recipe.id, "title": recipe.title, "kind": recipe.kind, "titles": chosen[:SHOW]}

    def cards(self, keys: list[str], search) -> dict[str, dict]:
        """How titles show, from the stored titles: name, year, cover."""
        if not keys or search is None:
            return {}
        out = {}
        for c in search._cards([_split(k) for k in keys]):
            key = f"{c['media_type']}:{c['tmdb_id']}"
            poster = c.get("poster_url")
            out[key] = {**c, "key": key, "poster_url": poster.replace("/w185/", "/w342/") if poster else poster,
                        "reason": "", "lane": "more", "in_library": False, "item_id": ""}
        return out

    # A press --------------------------------------------------------------------

    def press(self, user: dict, rows: list[str], seen: list[str]) -> dict:
        r = self.reading(user)
        if r.reach == "here" and r.taste is None:
            return {"rows": [], "done": True, "message": NOTHING_HERE}
        if r.reach != "here" and r.data["settings"].get("cadence") == "off":
            return {"rows": [], "done": True, "message": OFF}
        lanes = self.recipes(r)
        shown_ids = set(rows)
        names = {n.casefold() for n in r.page_names}
        by_id = {recipe.id: recipe for lane in lanes for recipe in lane}
        names |= {by_id[i].title.casefold() for i in shown_ids if i in by_id}
        taken = set(seen) | r.page_keys
        presses = sum(1 for i in shown_ids if i.startswith("more:")) // ROWS
        order = [(lane + presses) % 4 for lane in range(4)]
        out: list[dict] = []
        # Rows that bring titles not shown yet first; then, to keep them
        # looking, new kinds of row from what's been shown (repackaged).
        for fresh_at_least in (NEW_AT_LEAST, 0):
            place = [0, 0, 0, 0]
            looks, slot, dry = 0, 0, set()
            while len(out) < ROWS and looks < LOOKS and len(dry) < 4:
                lane = order[slot % 4]
                slot += 1
                if lane in dry:
                    continue
                made = None
                while place[lane] < len(lanes[lane]) and looks < LOOKS:
                    recipe = lanes[lane][place[lane]]
                    place[lane] += 1
                    if recipe.id in shown_ids or recipe.title.casefold() in names:
                        continue
                    looks += 1
                    made = self.make(r, recipe, taken, fresh_at_least)
                    if made:
                        break
                if made is None:
                    if place[lane] >= len(lanes[lane]):
                        dry.add(lane)
                    continue
                out.append(made)
                shown_ids.add(made["id"])
                names.add(made["title"].casefold())
                taken |= {c["key"] for c in made["titles"]}
        message = "" if out else (NOTHING_HERE if r.reach == "here" else NOTHING)
        return {"rows": out, "done": not out, "message": message}


def studio_key(name: str, by_key: dict) -> str:
    """A company's name as Find's studio key, its brand first ("Pixar
    Animation Studios" is s.brand-pixar)."""
    full = words(name)
    if not full:
        return ""
    short = [w for w in full if w not in C.COMPANY_WORDS] or full
    for brand in C.BRANDS:
        bws = brand.split()
        if any(short[k:k + len(bws)] == bws for k in range(len(short))) or (
                len(bws) == 1 and len(brand) >= 4 and short[0].startswith(brand)):
            key = "s.brand-" + brand.replace(" ", "-")
            if key in by_key:
                return key
    key = "s." + "-".join(short)
    return key if key in by_key else ""

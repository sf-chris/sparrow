"""Rows by description, and the theme page behind each row.

A row can be described as a query over what's known of each title: its
catalogue facts (genres, themes, language, year, runtime, people), its
profile (dials, flags, subjects, vibe, setting; ``title_profiles``) and its
awards. One query language serves every row that isn't simply a catalogue
list: micro-genres ("Dark true stories", "Slow-burn Nordic crime"), rows the
Recommender writes, next interests it proposes, the person's own typed
shelves, award winners, and every theme page's sub-rows. Plumbing: code
builds and matches rows; the agent decides which to show and names them.

Micro-genres are combinations, as Netflix's were: one of the person's moods
(their dials far from the middle and consistent) with one of their genres,
subjects, settings or "true stories", kept when enough suitable titles
match. A theme page takes a row's query, gathers more of the catalogue for
it, and splits what fits into rows by kind, mood, era, acclaim, length,
language, subject and maker: every title once, the person's best first.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Iterable, Optional

from . import shelves as S
from . import taste as T
from . import title_profiles as P

FEWEST = S.FEWEST

# A mood is a dial at one end. Titles count as matching at 4+ (or 2-).
MOODS = {
    ("dark", "high"): "Dark", ("dark", "low"): "Light-hearted",
    ("pace", "low"): "Slow-burn", ("pace", "high"): "Fast-paced",
    ("challenge", "high"): "Cerebral", ("challenge", "low"): "Easy-going",
    ("tension", "high"): "Gripping", ("tension", "low"): "Laid-back",
    ("funny", "high"): "Funny", ("emotion", "high"): "Moving",
    ("ending", "high"): "Uplifting", ("ending", "low"): "Bleak",
    ("twisty", "high"): "Mind-bending", ("comfort", "high"): "Feel-good",
    ("comfort", "low"): "Unsettling", ("scary", "high"): "Scary",
    ("spectacle", "high"): "Epic", ("spectacle", "low"): "Intimate",
    ("romance", "high"): "Romantic",
}
FILM_NOUNS = {
    "Crime": "crime films", "Thriller": "thrillers", "Drama": "dramas", "Comedy": "comedies", "Horror": "horror",
    "Science Fiction": "sci-fi", "Documentary": "documentaries", "Romance": "romances", "Animation": "animation",
    "Mystery": "mysteries", "Fantasy": "fantasy", "Action": "action films", "Adventure": "adventures",
    "War": "war films", "History": "history films", "Family": "family films", "Western": "westerns",
    "Music": "music films",
}
SERIES_NOUNS = {
    "Crime": "crime series", "Drama": "drama series", "Comedy": "comedy series", "Documentary": "docuseries",
    "Animation": "animated series", "Mystery": "mystery series", "Science Fiction": "sci-fi series",
    "Fantasy": "fantasy series", "Action": "action series", "Family": "family series", "War": "war series",
    "Reality": "reality series", "Kids": "kids' series",
}
BOTH_NOUNS = {"Crime": "crime", "Drama": "drama", "Comedy": "comedy", "Documentary": "documentaries",
              "Science Fiction": "sci-fi", "Animation": "animation", "Mystery": "mysteries", "Thriller": "thrillers",
              "Horror": "horror", "Romance": "romance", "Fantasy": "fantasy", "Action": "action",
              "Adventure": "adventure", "War": "war stories", "History": "history", "Family": "family viewing"}


def noun(genre: str, kind: str) -> str:
    table = SERIES_NOUNS if kind == "tv" else FILM_NOUNS if kind == "movie" else BOTH_NOUNS
    return table.get(genre, genre.lower())


def norm(text: str) -> str:
    """A tag or theme for comparing: lowercase, no articles, no plural s."""
    words = [w for w in re.findall(r"[a-z0-9']+", str(text).lower()) if w not in ("a", "an", "the")]
    return " ".join(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w for w in words)


def has_tag(s: T.Scored, term: str) -> bool:
    """A title is about a theme when its catalogue themes or its profile's
    subjects, vibe or setting name it (in either direction, as words)."""
    want = norm(term)
    if not want:
        return False
    tags = [*s.title.keywords]
    if s.profile is not None:
        tags += s.profile.tags()
    for tag in tags:
        have = norm(tag)
        if have == want or f" {want} " in f" {have} " or (len(have) > 3 and f" {have} " in f" {want} "):
            return True
    return False


# ─── The query ────────────────────────────────────────────────────────────

# Every profile dial (the row tool's schema offers all thirteen; the moods
# name only some, so violence was refused).
DIAL_NAMES = {name for name, _, _ in P.DIALS}


@dataclass
class Query:
    kind: str = "both"  # movie | tv | both
    genres: list = field(default_factory=list)  # any of these
    without: list = field(default_factory=list)  # none of these genres
    themes: list = field(default_factory=list)  # about any of these (catalogue themes, subjects, vibe, setting)
    dials: dict = field(default_factory=dict)  # dial -> [lowest, highest], 1..5
    flags: list = field(default_factory=list)  # all of these profile flags
    language: str = ""  # an ISO code, or "other" for anything not in English
    years: list = field(default_factory=list)  # [from, to]
    awards: bool = False  # won a major award
    max_minutes: int = 0  # films up to this long; series episodes up to half of it
    people: list = field(default_factory=list)  # made by or starring any of these
    like: str = ""  # a title's key: feels like it

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v not in ("", [], {}, 0, False) and not (k == "kind" and v == "both")}

    @classmethod
    def read(cls, data: dict) -> "Query":
        """From an agent's or a stored description; raises ValueError naming
        what's wrong, so a tool can say so."""
        if not isinstance(data, dict):
            raise ValueError("a query is an object")
        q = cls()
        kind = str(data.get("kind") or "both")
        if kind not in ("movie", "tv", "both"):
            raise ValueError("kind is movie, tv or both")
        q.kind = kind
        genres = set(S.GENRES)
        for name in ("genres", "without"):
            values = [str(g) for g in data.get(name) or []][:4]
            unknown = [g for g in values if g not in genres]
            if unknown:
                raise ValueError(f"unknown genre {unknown[0]!r}; use one of {', '.join(sorted(genres))}")
            setattr(q, name, values)
        q.themes = [" ".join(str(t).lower().split())[:40] for t in data.get("themes") or [] if str(t).strip()][:4]
        dials = {}
        for name, value in (data.get("dials") or {}).items():
            if name not in DIAL_NAMES:
                raise ValueError(f"unknown dial {name!r}")
            dials[name] = read_range(value)
        q.dials = dials
        flags = [f for f in (str(x) for x in data.get("flags") or []) if f][:4]
        awarded = "awards" in flags or "award_winner" in flags  # awards is its own field; taken either way
        q.flags = [f for f in flags if f not in ("awards", "award_winner")][:3]
        bad = [f for f in q.flags if f not in P.FLAGS]
        if bad:
            raise ValueError(f"unknown flag {bad[0]!r}; flags are {', '.join(P.FLAGS)}")
        q.language = str(data.get("language") or "")[:5]
        years = [int(y) for y in data.get("years") or [] if str(y).isdigit()][:2]
        q.years = years if len(years) == 2 and years[0] <= years[1] else []
        q.awards = bool(data.get("awards")) or awarded
        q.max_minutes = max(0, min(600, int(data.get("max_minutes") or 0)))
        q.people = [str(p) for p in data.get("people") or []][:3]
        q.like = str(data.get("like") or "")
        if not (q.genres or q.themes or q.dials or q.flags or q.language or q.years or q.awards or q.max_minutes
                or q.people or q.like):
            raise ValueError("describe the row: at least a genre, theme, dial, flag, language, era, award, length, "
                             "person or a title it feels like")
        return q

    def words(self) -> str:
        """The query in plain words, for the agent and for a theme page."""
        bits = []
        if self.dials:
            bits += [f"{name} {lo:g}–{hi:g}" for name, (lo, hi) in self.dials.items()]
        if self.genres:
            bits.append(" or ".join(g.lower() for g in self.genres))
        if self.without:
            bits.append("not " + "/".join(g.lower() for g in self.without))
        if self.themes:
            bits.append("about " + " or ".join(self.themes))
        bits += [f.replace("_", " ") for f in self.flags]
        if self.language:
            bits.append("not in English" if self.language == "other" else f"in {S.LANGUAGES.get(self.language, self.language)}")
        if self.years:
            bits.append(f"{self.years[0]}–{self.years[1]}")
        if self.awards:
            bits.append("award winners")
        if self.max_minutes:
            bits.append(f"under {self.max_minutes} minutes")
        if self.people:
            bits.append("with " + " or ".join(self.people))
        if self.kind != "both":
            bits.append("films" if self.kind == "movie" else "series")
        return ", ".join(bits)


def read_range(value) -> list:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        lo, hi = float(value[0]), float(value[1])
    elif isinstance(value, dict):
        lo, hi = float(value.get("min", 1)), float(value.get("max", 5))
    elif isinstance(value, str) and re.fullmatch(r"\s*(>=|<=|>|<)\s*\d(\.\d)?\s*", value):
        op, number = re.match(r"\s*(>=|<=|>|<)\s*(\d(?:\.\d)?)", value).groups()
        lo, hi = (float(number), 5.0) if op.startswith(">") else (1.0, float(number))
    elif isinstance(value, (int, float)):
        lo, hi = float(value) - 0.5, float(value) + 0.5
    else:
        raise ValueError("a dial is [lowest, highest], {min, max} or '>=4'")
    lo, hi = max(1.0, min(5.0, lo)), max(1.0, min(5.0, hi))
    if lo > hi:
        raise ValueError("a dial's lowest is above its highest")
    return [lo, hi]


def matches(s: T.Scored, q: Query, awards: Optional[dict] = None, like: Optional[T.Scored] = None) -> bool:
    t = s.title
    if q.kind != "both" and t.media_type != q.kind:
        return False
    if q.genres and not set(q.genres) & set(t.genres):
        return False
    if q.without and set(q.without) & set(t.genres):
        return False
    if q.themes and not any(has_tag(s, term) for term in q.themes):
        return False
    if q.dials:
        if s.profile is None:
            return False
        for name, (lo, hi) in q.dials.items():
            if not lo <= s.profile.dials.get(name, 3.0) <= hi:
                return False
    if q.flags and (s.profile is None or not set(q.flags) <= set(s.profile.flags)):
        return False
    if q.language:
        if q.language == "other" and t.language in ("en", ""):
            return False
        if q.language != "other" and t.language != q.language:
            return False
    if q.years and not (t.year.isdigit() and q.years[0] <= int(t.year) <= q.years[1]):
        return False
    if q.awards and not (awards or {}).get(t.key, {}).get("wins"):
        return False
    if q.max_minutes:
        limit = q.max_minutes if t.media_type == "movie" else q.max_minutes / 2
        if not t.runtime or t.runtime > limit:
            return False
    if q.people and not set(q.people) & set(t.people):
        return False
    if q.like and like is not None:
        if s.key == like.key:
            return False
        if max(T.likeness(t, like.title), 0.8 * T.feel_likeness(s.profile, like.profile) - 0.35) < 0.15:
            return False
    return True


def run(q: Query, pool: Iterable[T.Scored], awards: Optional[dict] = None, by_key: Optional[dict] = None) -> list:
    """The pool's titles that match, best for the person first."""
    like = (by_key or {}).get(q.like) if q.like else None
    found = [s for s in pool if matches(s, q, awards, like)]
    if q.themes:  # about more of them ranks higher
        return sorted(found, key=lambda s: -(s.score + 0.03 * sum(has_tag(s, x) for x in q.themes)))
    return sorted(found, key=lambda s: -s.score)


# ─── Micro-genres ─────────────────────────────────────────────────────────


def moods(taste: T.Taste, most: int = 4) -> list[tuple[str, str]]:
    """Their moods: dials far from the middle that they keep to, strongest first."""
    out = []
    for name, d in sorted(taste.tone.items(), key=lambda kv: -kv[1]["weight"]):
        side = "high" if d["mean"] >= 3.6 else "low" if d["mean"] <= 2.4 else ""
        if side and (name, side) in MOODS and d["spread"] <= 1.1:
            out.append((name, side))
    return out[:most]


def mood_range(name: str, side: str) -> list:
    return [4.0, 5.0] if side == "high" else [1.0, 2.0]


def tag_counts(taste: T.Taste, profiles: dict, field_name: str) -> list[str]:
    """Subjects (or settings) that come up in two or more titles they like."""
    counts: Counter = Counter()
    for key, _ in taste.seeds[:30]:
        p = profiles.get(key)
        if p is not None and not p.estimated:
            counts.update({norm(x): x for x in getattr(p, field_name)}.keys())
    return [x for x, n in counts.most_common(6) if n >= 2]


def micro_rows(pool: list[T.Scored], taste: T.Taste, profiles: dict, awards: dict, kinds: str) -> list[S.Shelf]:
    """Mood-by-genre (subject, setting, true stories) rows for this person,
    each with enough suitable titles, best rows first."""
    if not taste.tone:
        return []
    kind = kinds if kinds != "both" else ("tv" if taste.kinds.get("tv", 0) >= 0.7 else
                                          "movie" if taste.kinds.get("movie", 0) >= 0.7 else "both")
    genres = [g for g in list(taste.facets.get("genres", {}))[:4] if g in FILM_NOUNS or g in SERIES_NOUNS]
    subjects = tag_counts(taste, profiles, "subjects")
    settings = tag_counts(taste, profiles, "setting")
    true_share = sum(1 for k, _ in taste.seeds[:20] if "true_story" in getattr(profiles.get(k), "flags", []))
    ideas = []
    mine = moods(taste)
    for name, side in mine:
        word = MOODS[(name, side)]
        rng = {name: mood_range(name, side)}
        for g in genres:
            ideas.append((f"{word} {noun(g, kind)}", Query(kind=kind, genres=[g], dials=rng)))
        for subject in subjects[:3]:
            ideas.append((f"{word} stories about {subject}", Query(kind=kind, themes=[subject], dials=rng)))
        for place in settings[:2]:
            lead = genres[0] if genres else ""
            ideas.append((f"{word} {place.title()} {noun(lead, kind) if lead else 'stories'}",
                          Query(kind=kind, themes=[place], dials=rng, genres=[lead] if lead else [])))
        if true_share >= 3:
            ideas.append((f"{word} true stories", Query(kind=kind, flags=["true_story"], dials=rng)))
    # Two moods together, for the strongest pair.
    if len(mine) >= 2:
        (a, sa), (b, sb) = mine[:2]
        ideas.append((f"{MOODS[(a, sa)]} and {MOODS[(b, sb)].lower()}", Query(
            kind=kind, dials={a: mood_range(a, sa), b: mood_range(b, sb)})))
    for subject in subjects[:3]:
        ideas.append((f"More about {subject}", Query(kind=kind, themes=[subject])))
    out = []
    for title, q in ideas:
        items = S.fill(run(q, pool, awards), kinds)
        if len(items) < FEWEST:
            continue
        strength = statistics.mean(s.score for s in items[:FEWEST])
        out.append((strength, S.Shelf(f"micro:{slug(title)}", title, "micro", f"titles that are {q.words()}",
                                      items, query=q)))
    out.sort(key=lambda x: -x[0])
    return distinct([shelf for _, shelf in out], 8)


def tone_stretch(pool: list[T.Scored], taste: T.Taste, kinds: str) -> Optional[S.Shelf]:
    """Their mood in genres they don't usually watch: the way past more of
    the same that keeps what they actually like about what they watch."""
    if not taste.tone or taste.confidence == "low":
        return None
    main = set(list(taste.facets.get("genres", {}))[:2])
    items = sorted((s for s in pool if s.fit.get("tone", 0) >= 0.72 and not set(s.title.genres[:1]) & main
                    and T.quality(s.title) >= 0.5), key=lambda s: -(s.fit.get("tone", 0) + 0.5 * s.score))
    items = S.fill(items, kinds)
    if len(items) < FEWEST:
        return None
    word = MOODS.get(next(iter(moods(taste)), ("", "")), "")
    return S.Shelf("tone", f"{word} beyond {next(iter(main), 'your usual').lower()}" if word else "Same feel, new ground",
                   "tone", "the same tone they like (dials) in genres they don't usually watch", items)


def award_rows(pool: list[T.Scored], taste: T.Taste, awards: dict, kinds: str) -> list[S.Shelf]:
    won = [s for s in pool if awards.get(s.key, {}).get("wins")]
    out = []
    lead = next(iter(taste.facets.get("genres", {})), "")
    items = S.fill(sorted((s for s in won if lead in s.title.genres), key=lambda s: -s.score), kinds)
    if lead and len(items) >= FEWEST:
        out.append(S.Shelf(f"award:{slug(lead)}", f"Award-winning {noun(lead, 'both')}", "award",
                           f"{lead.lower()} titles that won a major award (Oscars, Emmys, BAFTAs, Cannes and so on)",
                           items, query=Query(genres=[lead], awards=True)))
    items = S.fill(sorted(won, key=lambda s: -s.score), kinds)
    if len(items) >= FEWEST:
        out.append(S.Shelf("award", "Award winners for you", "award",
                           "titles that won a major award, closest to their taste first", items,
                           query=Query(awards=True)))
    return distinct(out, 2)


def context_rows(pool: list[T.Scored], kinds: str) -> dict[str, list]:
    """For the moment: something short on a weeknight, a whole series to get
    into at the weekend. The page picks one by the viewer's own clock."""
    short = [s for s in pool if s.title.runtime and (
        (s.title.media_type == "movie" and 70 <= s.title.runtime <= 100)
        or (s.title.media_type == "tv" and s.title.runtime <= 30))]
    this_year = date.today().year
    binge = [s for s in pool if s.title.media_type == "tv" and 1 <= s.title.seasons <= 4
             and s.title.year.isdigit() and int(s.title.year) <= this_year - 1]
    return {"short": S.fill(sorted(short, key=lambda s: -s.score), kinds, limit=S.SHOW),
            "binge": S.fill(sorted(binge, key=lambda s: -s.score), "tv" if kinds != "movie" else "none",
                            limit=S.SHOW)}


def blend(pool: list[T.Scored], mine: T.Taste, theirs: T.Taste, their_titles: dict, their_exclude: set,
          now: float) -> list:
    """Titles for two people together: suitable for both, scored against
    each taste and ranked by the less keen of the two."""
    from .title_profiles import Profile  # noqa: F401  (profiles ride on the scored titles)

    their_ways = S.habits(theirs, their_titles)
    out = []
    for s in pool:
        if s.key in their_exclude:
            continue
        other = T.score(s.title, theirs, 0.0, [], now, s.in_library, profile=s.profile)
        if not S.suitable(other, theirs, their_ways):
            continue
        out.append((min(s.score, other.score) + 0.25 * (s.score + other.score) / 2, s))
    out.sort(key=lambda x: -x[0])
    return [s for _, s in out]


# ─── Helpers ──────────────────────────────────────────────────────────────


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:60]


def distinct(shelves: list[S.Shelf], most: int) -> list[S.Shelf]:
    """Leave out a row that's nearly another one."""
    out: list[S.Shelf] = []
    for shelf in shelves:
        top = {s.key for s in shelf.items[:8]}
        if any(len(top & {s.key for s in other.items[:8]}) >= 5 for other in out):
            continue
        out.append(shelf)
        if len(out) >= most:
            break
    return out


# ─── Theme pages ──────────────────────────────────────────────────────────

PAGE_ROWS = 10  # rows on a theme page under the top picks
TOP = 12


def focus(shelf: S.Shelf, profiles: Optional[dict] = None, keys: Iterable[str] = ()) -> list[str]:
    """What a row's titles are about, in the profiles' own words: subjects
    shared by its titles (and the titles it came from, counted double), so a
    sports fan's documentary page is about sport, not every documentary."""
    counts: Counter = Counter()
    names: dict[str, str] = {}
    sources = [(s.profile, 1) for s in shelf.items[:12]]
    sources += [((profiles or {}).get(k), 3) for k in keys]  # what they watched: one is enough
    for profile, weight in sources:
        if profile is None or profile.estimated:
            continue
        for x in profile.subjects:
            counts[norm(x)] += weight
            names.setdefault(norm(x), x)
    return [names[k] for k, n in counts.most_common(4) if n >= 3]


def era(shelf: S.Shelf, titles: dict[str, T.Title], keys: Iterable[str] = (), today: Optional[date] = None) -> list:
    """The years a row keeps to, when nearly all of it comes from well
    before now (a classic film buff's rows stay classic on their pages)."""
    today = today or date.today()
    theirs = [titles[k] for k in keys if k in titles]
    # From what they watched when there's enough of it; the row's own titles
    # may already have drifted to now.
    years = sorted(int(t.year) for t in (theirs if len(theirs) >= 3 else [s.title for s in shelf.items[:12]] + theirs)
                   if t.year.isdigit())
    if len(years) < 3:
        return []
    inner = years[len(years) // 10: len(years) - len(years) // 10 or None]  # the middle eight in ten
    if inner and inner[-1] <= today.year - 25:
        return [inner[0] - 10, inner[-1] + 10]
    return []


def theme_query(shelf: S.Shelf, titles: dict[str, T.Title], taste: T.Taste, profiles: Optional[dict] = None) -> Optional[Query]:
    """What a shelf is about, as a query its theme page can gather more for."""
    if shelf.query is not None:
        if shelf.kind in ("micro", "award") and not shelf.query.years:
            years = era(shelf, titles)
            if years:  # a classic film buff's mood rows stay classic on their pages
                return Query(**{**asdict(shelf.query), "years": years})
        return shelf.query
    kind, _, rest = shelf.id.partition(":")
    if kind == "like" and rest in titles:
        seed = titles[rest]
        return Query(like=rest, genres=seed.genres[:2], kind=seed.media_type if shelf.kind == "like" else "both",
                     themes=focus(shelf, profiles, [rest]), years=era(shelf, titles, [rest]))
    if kind == "strand":
        members = [titles[k] for st in taste.strands if st["name"] == rest for k in st["seeds"] if k in titles]
        if not members:
            return None
        genres = Counter(g for m in members for g in m.genres[:2])
        themes = Counter(k for m in members for k in T._values(m, "keywords"))
        label = rest.rsplit(" ", 1)[0] if rest.endswith((" films", " series")) else rest
        kinds = {m.media_type for m in members}
        seeds = [k for st in taste.strands if st["name"] == rest for k in st["seeds"]]
        q = Query(kind=next(iter(kinds)) if len(kinds) == 1 else "both", genres=[g for g, _ in genres.most_common(2)],
                  years=era(shelf, titles, seeds))
        # What its titles are about first; a strand named for a theme only
        # when they share nothing narrower.
        q.themes = focus(shelf, profiles, seeds) or ([label] if label in themes else [])
        return q
    if kind == "person":
        return Query(people=[rest])
    if kind == "language":
        return Query(language=rest)
    if kind == "genre":
        seeds = [k for k, _ in taste.seeds[:30] if k in titles and rest in titles[k].genres]
        return Query(genres=[rest], themes=focus(shelf, profiles, seeds), years=era(shelf, titles, seeds))
    main = [g for g in list(taste.facets.get("genres", {}))[:2] if g in S.GENRES]
    if shelf.kind == "tone":
        # Their feel, new ground: their two strongest moods outside their main genres.
        dials = {name: mood_range(name, side) for name, side in moods(taste, 2)}
        return Query(dials=dials, without=main) if dials else None
    if shelf.kind == "new" and main:
        year = date.today().year
        return Query(genres=main, years=[year - 1, year])
    if shelf.kind == "world" and main:
        return Query(genres=main[:1], language="other", kind="movie")
    if shelf.kind == "different" and main:
        # Past their main genres, about what that row's titles share.
        return Query(without=main, themes=focus(shelf, profiles))
    return None


def broad(q: Query) -> Query:
    """The same theme without its focus (subjects; then era too), for when
    the focused page is thin."""
    if q.themes:
        return Query(**{**asdict(q), "themes": []})
    return Query(**{**asdict(q), "years": []})


def page_rows(pool: list[T.Scored], q: Query, taste: T.Taste, awards: dict, kinds: str,
              today: Optional[date] = None) -> list[tuple[str, str, list]]:
    """A theme page: (id, name, titles) rows. The person's top picks first,
    then the theme split by subject, kind, mood, acclaim, era, length,
    language and maker. Each title once; a row needs six."""
    today = today or date.today()
    pool = sorted(pool, key=lambda s: -s.score)
    rows: list[tuple[str, str, list]] = []
    taken: set = set()

    # Two rows of top picks when there's plenty for the rows under them, one otherwise.
    top = S.fill(pool, kinds, limit=TOP if len(pool) >= 4 * TOP else FEWEST)
    if len(top) < FEWEST:
        return []
    rows.append(("top", "Top picks for you", top))
    taken |= {s.key for s in top}
    rest = [s for s in pool if s.key not in taken]
    profiled = [s for s in rest if s.profile is not None]

    def median(name):
        values = sorted(s.profile.dials.get(name, 3.0) for s in profiled)
        return values[len(values) // 2] if values else 3.0

    ideas: list[tuple[str, str, list]] = []
    # Subjects that recur within the theme, in their own words.
    counts: Counter = Counter()
    names: dict[str, str] = {}
    for s in rest:
        if s.profile is not None and not s.profile.estimated:
            for x in s.profile.subjects:
                counts[norm(x)] += 1
                names.setdefault(norm(x), x)
    wanted = {norm(t) for t in q.themes}
    for subject, n in counts.most_common(8):
        if n >= FEWEST and subject not in wanted:
            label = names[subject]
            ideas.append((f"about:{slug(label)}", label[:1].upper() + label[1:],
                          [s for s in rest if has_tag(s, label)]))
    kinds_here = Counter(s.title.media_type for s in rest)
    if q.kind == "both" and min(kinds_here.get("movie", 0), kinds_here.get("tv", 0)) >= FEWEST:
        ideas.append(("films", "Films", [s for s in rest if s.title.media_type == "movie"]))
        ideas.append(("series", "Series", [s for s in rest if s.title.media_type == "tv"]))
    dark = median("dark")
    ideas.append(("darker", "Darker", [s for s in profiled if s.profile.dials["dark"] >= max(3.5, dark + 0.8)]))
    ideas.append(("lighter", "Lighter", [s for s in profiled if s.profile.dials["dark"] <= min(2.5, dark - 0.8)]))
    ideas.append(("slow", "Slow burns", [s for s in profiled if s.profile.dials["pace"] <= 2]))
    ideas.append(("tense", "Edge of your seat", [s for s in profiled if s.profile.dials["tension"] >= 4.5]))
    ideas.append(("twisty", "Mind-bending", [s for s in profiled if s.profile.dials["twisty"] >= 4]))
    ideas.append(("feel-good", "Feel-good", [s for s in profiled if s.profile.dials["comfort"] >= 4]))
    ideas.append(("awards", "Award winners", [s for s in rest if awards.get(s.key, {}).get("wins")]))
    # Acclaimed: the theme's best rated fifth, and well rated by any measure
    # (series rate higher than films, so the bar is the theme's own).
    rated = sorted((S.bayes(s.title) for s in rest), reverse=True)
    bar = rated[len(rated) // 5] if len(rated) >= 10 else 9.9
    ideas.append(("acclaimed", "Acclaimed", [s for s in rest if S.bayes(s.title) >= max(bar, 7.6 if s.title.media_type == "movie" else 8.1)]))
    ideas.append(("true", "True stories", [s for s in profiled if "true_story" in s.profile.flags]))
    ideas.append(("classics", "Classics", [s for s in rest if s.title.year.isdigit() and int(s.title.year) <= 1990]))
    ideas.append(("new", "Recent", [s for s in rest if s.title.year.isdigit() and int(s.title.year) >= today.year - 2]))
    ideas.append(("short", "Short watches", [s for s in rest if s.title.runtime and (
        s.title.runtime <= 100 if s.title.media_type == "movie" else s.title.runtime <= 30)]))
    if q.language in ("", "en"):
        ideas.append(("world", "From around the world", [s for s in rest if s.title.language not in ("en", "")]))
    if "Documentary" not in q.genres:
        ideas.append(("docs", "Documentaries", [s for s in rest if "Documentary" in s.title.genres]))
    makers = Counter(d for s in rest for d in s.title.directors[:1])
    for maker, n in makers.most_common(2):
        if n >= 4 and maker not in q.people:
            ideas.append((f"by:{slug(maker)}", f"More from {maker}",
                          [s for s in rest if maker in s.title.directors[:1]]))
    # The scarcest row claims its titles first, as on For you; rows show in
    # the order above (subjects first: they're the most particular).
    order = sorted(range(len(ideas)), key=lambda i: (len(ideas[i][2]), i))
    kept: dict[int, list] = {}
    for i in order:
        items = S.fill([s for s in ideas[i][2] if s.key not in taken], kinds, per_maker=None if
                       ideas[i][0].startswith("by:") else 2, limit=S.SHOW + 2)
        if len(items) < FEWEST:
            continue
        kept[i] = items
        taken |= {s.key for s in items}
    rows += [(ideas[i][0], ideas[i][1], kept[i]) for i in range(len(ideas)) if i in kept][:PAGE_ROWS]
    return rows

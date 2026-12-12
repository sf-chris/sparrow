"""A person's taste, worked out from what they do, and titles scored against it.

Plumbing for recommendations: no model call happens here. What someone
watched (and how far), requested, follows, liked or turned down becomes
weighted *signals*; each title's catalogue facts become a compact *Title*;
the signals and titles become a *Taste* (weighted genres, themes, people,
decades, languages, how mainstream); candidates are scored against it and a
varied slate is chosen. The Recommender agent (``recommendations.py``) reads
these facts through its tools and makes the final picks; without a model the
slate here is shown as it is.
"""

from __future__ import annotations

import math
import re
import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Iterable, Optional

DAY = 86400.0
HALF_LIFE = 150 * DAY  # a signal's weight halves every five months

# How much each kind of signal says about taste. Finishing something is the
# clearest sign; saving it to watch is intent; a thumbs-down pushes away.
SIGNAL_WEIGHT = {
    "finished": 3.0,  # a film watched to the end, or a series episode
    "watching": 1.6,  # well into it, still going (or marked Watching)
    "sampled": 0.4,  # opened it, not far in, recently
    "abandoned": -0.8,  # stopped early a while ago
    "dropped": -0.8,  # marked Dropped: gave up on it
    # Asking for a download is no more than To watch: people request for
    # others too (a parent for their children). Only for a month (REQUEST_COUNTS)
    # unless they start it; then watching speaks for itself.
    "requested": 1.2,
    "followed": 1.0,
    "liked": 3.0,  # "Liked it": on top of watching it
    "seen": 1.5,  # seen elsewhere, marked from a recommendation or brought over from a list
    "wanted": 1.2,  # on their list to watch, not downloaded
    "dismissed": -1.5,  # "Not for me" without watching it
    "disliked": -3.0,  # "Didn't like it": outweighs having watched it
}
POSITIVE = {k for k, v in SIGNAL_WEIGHT.items() if v > 0}
REQUEST_COUNTS = 30 * DAY
# Why someone didn't like a title, as a limit on one of its dials: "too
# dark" caps darkness a little below that title's, "too slow" asks for more
# pace than it had.
REASONS = {"slow": ("pace", "min"), "dark": ("dark", "max"), "violent": ("violence", "max"),
           "scary": ("scary", "max"), "silly": ("challenge", "min")}
REASON_WORDS = {"slow": "too slow", "dark": "too dark", "violent": "too violent", "scary": "too scary",
                "silly": "too silly"}

# Keywords that describe the production, not the story.
META_KEYWORDS = {
    "duringcreditsstinger", "aftercreditsstinger", "woman director", "sequel", "remake", "3d",
    "based on novel or book", "based on comic", "based on true story", "biography", "imax",
    "live action remake", "independent film", "anthology", "miniseries", "reboot", "prequel",
    "spin off", "short film", "black and white", "silent film", "lgbt", "gay theme", "christmas",
}
KIDS_GENRES = {"Family", "Kids", "Animation"}
GROWN_UP = {"R", "NC-17", "TV-MA", "PG-13", "TV-14"}
FAMILY_GENRES = {"Family", "Kids"}

# The parts of a title that taste is measured on, and how much each counts.
FACETS = {"genres": 0.26, "keywords": 0.30, "people": 0.20, "decade": 0.06, "language": 0.13, "kind": 0.05}
# Fewest votes a candidate needs: too few and nobody can say it's any good.
MIN_VOTES = {"movie": 40, "tv": 15}


@dataclass
class Title:
    """The facts about one film or series that taste is measured on."""

    media_type: str
    tmdb_id: int
    title: str
    year: str = ""
    genres: list = field(default_factory=list)
    keywords: list = field(default_factory=list)
    cast: list = field(default_factory=list)  # top billed, in order
    directors: list = field(default_factory=list)  # films: directors; series: creators
    language: str = ""
    countries: list = field(default_factory=list)
    runtime: int = 0  # minutes (a series: an episode)
    rating: float = 0.0
    votes: int = 0
    popularity: float = 0.0
    poster_path: str = ""
    overview: str = ""
    collection: str = ""  # a film series ("The Godfather Collection")
    collection_id: int = 0
    released: str = ""  # first release or air date, ISO
    seasons: int = 0
    keyword_ids: dict = field(default_factory=dict)  # name -> catalogue id
    person_ids: dict = field(default_factory=dict)
    certification: str = ""  # US age rating: G, PG, PG-13, R; TV-Y, TV-PG, TV-14, TV-MA
    networks: list = field(default_factory=list)  # a series' channels or services

    @property
    def key(self) -> str:
        return f"{self.media_type}:{self.tmdb_id}"

    @property
    def people(self) -> list:
        # An animated title's cast are voices: its makers say more about it.
        if "Animation" in self.genres:
            return self.directors[:2]
        return [*self.directors[:2], *self.cast[:5]]

    @property
    def decade(self) -> str:
        return f"{self.year[:3]}0s" if len(self.year) == 4 and self.year.isdigit() else ""

    def card(self) -> dict:
        return {
            "media_type": self.media_type,
            "tmdb_id": self.tmdb_id,
            "title": self.title,
            "year": self.year,
            "poster_path": self.poster_path,
            "rating": round(self.rating, 1),
        }

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Title":
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in known})


def title_from_tmdb(media_type: str, data: dict) -> Optional[Title]:
    """Facts from a catalogue details answer fetched with
    ``append_to_response=keywords,credits`` (films) or
    ``keywords,aggregate_credits`` (series). None for adult titles."""
    if not data or data.get("adult") or not data.get("id"):
        return None
    keywords = data.get("keywords") or {}
    keywords = keywords.get("keywords") or keywords.get("results") or []
    credits = data.get("aggregate_credits") or data.get("credits") or {}
    cast = sorted(credits.get("cast") or [], key=lambda c: (c.get("order", 999), -(c.get("total_episode_count") or 0)))
    if media_type == "tv":
        directors = [c.get("name", "") for c in data.get("created_by") or []]
        runtimes = data.get("episode_run_time") or []
        runtime = int(runtimes[0]) if runtimes else 0
        released = data.get("first_air_date") or ""
        countries = data.get("origin_country") or []
    else:
        directors = [c.get("name", "") for c in credits.get("crew") or [] if c.get("job") == "Director"]
        runtime = int(data.get("runtime") or 0)
        released = data.get("release_date") or ""
        countries = [c.get("iso_3166_1", "") for c in data.get("production_countries") or []]
    collection = data.get("belongs_to_collection") or {}
    certification = ""
    if media_type == "tv":
        for rating in (data.get("content_ratings") or {}).get("results") or []:
            if rating.get("iso_3166_1") == "US":
                certification = rating.get("rating") or ""
    else:
        for country in (data.get("release_dates") or {}).get("results") or []:
            if country.get("iso_3166_1") == "US":
                certification = next((r.get("certification") for r in country.get("release_dates") or []
                                      if r.get("certification")), "")
    people = {c.get("name"): c.get("id") for c in [*(data.get("created_by") or []), *(credits.get("crew") or []), *cast[:8]]
              if c.get("name") and c.get("id")}
    return Title(
        media_type=media_type,
        tmdb_id=int(data["id"]),
        title=data.get("title") or data.get("name") or "",
        year=released[:4],
        genres=[g.get("name", "") for g in data.get("genres") or [] if g.get("name")],
        keywords=[k.get("name", "").lower() for k in keywords if k.get("name")][:20],
        cast=[c.get("name", "") for c in cast[:8] if c.get("name")],
        directors=[d for d in dict.fromkeys(directors) if d][:3],
        language=data.get("original_language") or "",
        countries=[c for c in countries if c][:3],
        runtime=runtime,
        rating=float(data.get("vote_average") or 0),
        votes=int(data.get("vote_count") or 0),
        popularity=float(data.get("popularity") or 0),
        poster_path=data.get("poster_path") or "",
        overview=(data.get("overview") or "")[:600],
        collection=collection.get("name") or "",
        collection_id=int(collection.get("id") or 0),
        released=released,
        seasons=int(data.get("number_of_seasons") or 0),
        keyword_ids={k.get("name", "").lower(): k.get("id") for k in keywords[:20] if k.get("name") and k.get("id")},
        person_ids={n: people[n] for n in [*directors[:3], *[c.get("name") for c in cast[:8]]] if n in people},
        certification=certification,
        networks=[n.get("name", "") for n in data.get("networks") or [] if n.get("name")][:2],
    )


# ─── Signals ──────────────────────────────────────────────────────────────


@dataclass
class Signal:
    """One thing a person did with a title."""

    media_type: str
    tmdb_id: int
    kind: str  # a SIGNAL_WEIGHT key
    at: float  # when
    count: int = 1  # episodes, for a series
    title: str = ""
    reason: str = ""  # why they didn't like it: a REASONS key
    source: str = ""  # watch (in Sparrow) | mark (said by them) | request | follow


    @property
    def key(self) -> str:
        return f"{self.media_type}:{self.tmdb_id}"


def decay(at: float, now: float) -> float:
    return 0.5 ** (max(0.0, now - at) / HALF_LIFE)


def watch_kind(position: float, duration: float, watched: bool, updated: float, now: float) -> str:
    """What one watch record says: finished, still watching, sampled or abandoned."""
    if watched or (duration > 0 and position / duration >= 0.9):
        return "finished"
    share = position / duration if duration > 0 else 0.0
    if share >= 0.35:
        return "watching"
    if now - updated > 21 * DAY:
        return "abandoned" if share >= 0.03 else ""
    return "sampled" if share >= 0.03 else ""


def weights(signals: Iterable[Signal], now: Optional[float] = None) -> dict[str, float]:
    """Each title's taste weight: its signals added up, newer counting more.
    A series watched across many episodes counts more than one sampled."""
    now = now or time.time()
    out: dict[str, float] = defaultdict(float)
    said: dict[str, Signal] = {}
    for s in signals:
        if s.kind in ("liked", "disliked"):
            said[s.key] = s
            continue
        base = SIGNAL_WEIGHT.get(s.kind, 0.0)
        if s.media_type == "tv" and s.kind in ("finished", "watching") and s.count > 1:
            base *= 1 + min(1.2, math.log2(s.count) / 3)
        out[s.key] += base * decay(s.at, now)
    # What someone says about a title beats what watching it suggests: a
    # thumbs-down is a thumbs-down however much they watched; a thumbs-up
    # adds to it (and lifts a title they stopped early).
    for key, s in said.items():
        verdict = SIGNAL_WEIGHT[s.kind] * decay(s.at, now)
        out[key] = verdict if s.kind == "disliked" else max(0.0, out.get(key, 0.0)) + verdict
    return dict(out)


# ─── Taste ────────────────────────────────────────────────────────────────


@dataclass
class Taste:
    """A person's taste: each facet's weighted shares, plus what they avoid."""

    facets: dict  # facet -> {value: weight 0..1, best = 1}
    avoid: dict  # facet -> {value: weight 0..1} from turned-down titles
    seeds: list  # [(key, weight)] positive, strongest first
    kinds: dict  # {"movie": share, "tv": share}
    fame: float  # typical log10(votes) of what they like
    fame_spread: float
    recent_share: float  # share of liked titles from the last three years
    kids_share: float  # share of liked weight in family/kids titles
    signal_count: int
    idf: dict = field(default_factory=dict)
    rating: float = 7.0  # typical rating of what they like
    strands: list = field(default_factory=list)  # [{"name", "seeds": [keys], "share"}]
    watched_series: list = field(default_factory=list)  # film-series ids they've watched part of
    confidence: str = "high"  # low | medium | high: how much there is to go on
    # Taste on the title dials (title_profiles.DIALS): per dial the weighted
    # mean of what they like, how consistent they are, and how much it matters.
    tone: dict = field(default_factory=dict)
    limits: dict = field(default_factory=dict)  # dial -> {"max" or "min": value} from their reasons
    foreign_share: float = 0.0  # share of liked weight in titles not in English
    ratings: dict = field(default_factory=dict)  # typical rating of what they like, per kind (series rate higher)
    never: list = field(default_factory=list)  # catalogue genres they keep out, said in Your taste
    usual: dict = field(default_factory=dict)  # their own habits before anything they said: {"tone", "genres"}

    def rating_for(self, kind: str) -> float:
        return self.ratings.get(kind, self.rating)

    def to_dict(self) -> dict:
        return asdict(self)

    def strand_of(self, keys: Iterable[str]) -> str:
        keys = set(keys)
        for strand in self.strands:
            if keys & set(strand["seeds"]):
                return strand["name"]
        return ""


def _values(t: Title, facet: str) -> list:
    if facet == "genres":
        return t.genres
    if facet == "keywords":
        return [k for k in t.keywords if k not in META_KEYWORDS]
    if facet == "people":
        return t.people
    if facet == "decade":
        return [t.decade] if t.decade else []
    if facet == "language":
        return [t.language] if t.language else []
    if facet == "kind":
        return [t.media_type]
    return []


def keyword_idf(titles: Iterable[Title]) -> dict[str, float]:
    """How telling each theme is across these titles: common ones count less."""
    titles = list(titles)
    df: Counter = Counter()
    for t in titles:
        df.update(set(_values(t, "keywords")))
    n = max(1, len(titles))
    return {k: math.log(1 + n / c) for k, c in df.items()}


def build_taste(signals: list[Signal], titles: dict[str, Title], now: Optional[float] = None,
                idf: Optional[dict] = None, profiles: Optional[dict] = None) -> Taste:
    now = now or time.time()
    w = weights(signals, now)
    known = {k: v for k, v in w.items() if k in titles}
    positive = sorted(((k, v) for k, v in known.items() if v > 0), key=lambda kv: -kv[1])
    negative = [(k, -v) for k, v in known.items() if v < 0]
    idf = idf or keyword_idf(titles.values())

    def shares(pairs) -> dict:
        out = {}
        for facet in FACETS:
            totals: Counter = Counter()
            for key, weight in pairs:
                t = titles[key]
                values = _values(t, facet)
                if not values:
                    continue
                # Earlier-billed people and the first genres count more.
                for rank, value in enumerate(values):
                    share = weight / (1 + 0.25 * rank) if facet in ("people", "genres") else weight
                    if facet == "keywords":
                        share *= idf.get(value, 1.0)
                    totals[value] += share
            # A person or theme met once is a coincidence; twice is taste.
            if facet in ("people", "keywords") and len(pairs) >= 4:
                counts: Counter = Counter()
                for key, _ in pairs:
                    counts.update(set(_values(titles[key], facet)))
                totals = Counter({v: s for v, s in totals.items() if counts[v] >= 2})
            best = max(totals.values(), default=0)
            out[facet] = {v: round(s / best, 4) for v, s in totals.most_common(40)} if best else {}
        return out

    total = sum(v for _, v in positive) or 1.0
    kinds = Counter()
    for key, v in positive:
        kinds[titles[key].media_type] += v / total
    fames = [(math.log10(titles[k].votes + 1), v) for k, v in positive if titles[k].votes]
    if fames:
        mean = sum(f * v for f, v in fames) / sum(v for _, v in fames)
        spread = math.sqrt(sum(v * (f - mean) ** 2 for f, v in fames) / sum(v for _, v in fames))
    else:
        mean, spread = 3.3, 0.8
    this_year = date.fromtimestamp(now).year
    recent = sum(v for k, v in positive if titles[k].year.isdigit() and int(titles[k].year) >= this_year - 3) / total
    # A title they only requested or follow may be for someone else (a
    # parent's request for their children): what they watch and say decides
    # whether they're someone who watches children's titles.
    own = {s.key for s in signals if s.source not in ("request", "follow")}
    theirs = [(k, v) for k, v in positive if k in own]
    kids = sum(v for k, v in theirs if set(titles[k].genres) & FAMILY_GENRES) / (sum(v for _, v in theirs) or 1.0)
    foreign = sum(v for k, v in positive if titles[k].language not in ("en", "")) / total
    rated = [(titles[k].rating, v) for k, v in positive if titles[k].votes >= 50]
    rating = sum(r * v for r, v in rated) / sum(v for _, v in rated) if rated else 7.0
    # Per kind: series rate higher than films on the catalogue, so a bar from
    # someone's series would shut out the films they'd like (and the reverse).
    ratings = {}
    for kind in ("movie", "tv"):
        some = [(titles[k].rating, v) for k, v in positive if titles[k].votes >= 50 and titles[k].media_type == kind]
        if len(some) >= 2:
            ratings[kind] = round(sum(r * v for r, v in some) / sum(v for _, v in some), 2)
    liked = len(positive)
    liked_facets = shares(positive)
    avoided = shares(negative) if negative else {}
    # One "Not for me" is a hint, a few thumbs-down a pattern: what they avoid
    # grows with how much they've turned down.
    certainty = min(1.0, sum(v for _, v in negative) / 4.5)
    # Turning down one romantic drama doesn't mean avoiding drama they love:
    # what they avoid counts only beyond how much they like it.
    avoided = {f: {v: round(a * certainty - liked_facets.get(f, {}).get(v, 0), 4) for v, a in values.items()
                   if a * certainty > liked_facets.get(f, {}).get(v, 0)} for f, values in avoided.items()}
    tone = tone_taste(positive, profiles or {})
    return Taste(
        facets=liked_facets,
        avoid=avoided,
        seeds=[(k, round(v, 3)) for k, v in positive],
        kinds={k: round(v, 3) for k, v in kinds.items()},
        fame=round(mean, 3),
        fame_spread=round(max(0.35, spread), 3),
        recent_share=round(recent, 3),
        kids_share=round(kids, 3),
        signal_count=len(signals),
        idf=idf,
        rating=round(rating, 2),
        strands=strands(positive, titles),
        watched_series=sorted({titles[k].collection_id for k, _ in positive if titles[k].collection_id}),
        confidence="low" if liked < 4 else "medium" if liked < 8 else "high",
        tone=tone,
        foreign_share=round(foreign, 3),
        ratings=ratings,
        limits=limits_from(signals, profiles or {}, now),
        usual={"tone": {d: tone[d]["mean"] for d in MOOD_DIALS if d in tone}, "moods": usual_moods(tone),
               "genres": list(dict.fromkeys(GENRE_OF[g] for g, v in sorted(liked_facets.get("genres", {}).items(),
                                                                          key=lambda kv: -kv[1])
                                            if v >= 0.3 and g in GENRE_OF))[:6]},
    )


# ─── What they said in Your taste ─────────────────────────────────────────

# Genres as a person names them, for films and series alike (the catalogue
# names some differently for series).
GENRES = {
    "Action": ("Action", "Action & Adventure"), "Animation": ("Animation",), "Comedy": ("Comedy",),
    "Crime": ("Crime",), "Documentary": ("Documentary",), "Drama": ("Drama",),
    "Family": ("Family", "Kids"), "Fantasy": ("Fantasy", "Sci-Fi & Fantasy"), "History": ("History",),
    "Horror": ("Horror",), "Music": ("Music",), "Mystery": ("Mystery",), "Reality": ("Reality",),
    "Romance": ("Romance",), "Sci-fi": ("Science Fiction", "Sci-Fi & Fantasy"), "Thriller": ("Thriller",),
    "War": ("War", "War & Politics"), "Western": ("Western",),
}
GENRE_OF = {name: friendly for friendly, names in GENRES.items() for name in names}
# Keep out, on the dials: graphic violence, frights, bleak endings.
KEEP_OUT = {"gore": ("violence", "max", 3.0), "scary": ("scary", "max", 2.5), "bleak": ("ending", "min", 2.5)}
# Moods in the words people choose by, each one way along a title dial.
# Opposites share a dial (Dark, Light-hearted), so only one of them holds.
MOODS = {
    "Feel-good": ("comfort", 1), "Funny": ("funny", 1), "Light-hearted": ("dark", -1), "Dark": ("dark", 1),
    "Gripping": ("tension", 1), "Mind-bending": ("twisty", 1), "Moving": ("emotion", 1),
    "Romantic": ("romance", 1), "Scary": ("scary", 1), "Epic": ("spectacle", 1), "Fast-paced": ("pace", 1),
    "Slow-burn": ("pace", -1), "Thought-provoking": ("challenge", 1), "Easy watch": ("challenge", -1),
}
MOOD_DIALS = tuple(dict.fromkeys(dial for dial, _ in MOODS.values()))


def usual_moods(tone: dict, most: int = 3) -> list:
    """The moods someone keeps to: a dial they're well along, one way."""
    found = []
    for mood, (dial, step) in MOODS.items():
        d = tone.get(dial)
        if d and d["spread"] <= 1.1 and (d["mean"] - 3) * step >= 0.6:
            found.append((-(d["mean"] - 3) * step, mood))
    return [mood for _, mood in sorted(found)[:most]]


def chosen_moods(moods, out=()) -> list:
    """Moods as chosen: known ones, one per dial (the first), Scary not
    when frights are kept out."""
    kept, dials = [], set()
    for mood in dict.fromkeys(moods):
        if mood not in MOODS or (mood == "Scary" and "scary" in out) or MOODS[mood][0] in dials:
            continue
        kept.append(mood)
        dials.add(MOODS[mood][0])
    return kept


def apply_stated(taste: Taste, stated: Optional[dict]) -> Taste:
    """What they said in Your taste, over what their watching shows: more of
    some genres, some kept out (genres, or gore, frights and bleak endings as
    limits on the dials), and moods to lean toward from their usual."""
    if not stated:
        return taste
    genres = taste.facets.setdefault("genres", {})
    for friendly in stated.get("more", []):
        for name in GENRES.get(friendly, ()):
            genres[name] = max(genres.get(name, 0.0), 0.9)
            taste.avoid.get("genres", {}).pop(name, None)
    never = set()
    for key in stated.get("out", []):
        if key in KEEP_OUT:
            dial, side, value = KEEP_OUT[key]
            limit = taste.limits.setdefault(dial, {})
            limit[side] = min(limit.get(side, 9.0), value) if side == "max" else max(limit.get(side, 0.0), value)
        for name in GENRES.get(key, ()):
            # A shared series genre is kept out only when both its halves are.
            if name == "Sci-Fi & Fantasy" and not {"Sci-fi", "Fantasy"} <= set(stated.get("out", [])):
                continue
            never.add(name)
    for name in never:
        genres.pop(name, None)
    taste.facets["genres"] = dict(sorted(genres.items(), key=lambda kv: -kv[1]))  # searched best first
    taste.never = sorted(never)
    for mood in chosen_moods(stated.get("moods") or [], stated.get("out") or []):
        dial, step = MOODS[mood]
        d = dict(taste.tone.get(dial) or {"mean": 3.0, "spread": 1.0, "weight": 0.3})
        d["mean"] = round(min(5.0, max(1.0, d["mean"] + step)), 2)
        d["spread"] = min(d["spread"], 0.8)
        d["weight"] = max(d["weight"], 1.0)
        taste.tone[dial] = d
    return taste


def kept_out(t: Title, taste: Taste) -> bool:
    """A genre they said to keep out."""
    return bool(taste.never) and bool(set(t.genres) & set(taste.never))


def stated_words(stated: Optional[dict]) -> str:
    """What they said in Your taste, in a line for the Recommender."""
    if not stated:
        return ""
    parts = []
    if stated.get("more"):
        parts.append("more " + ", ".join(stated["more"]))
    if stated.get("out"):
        words = {"gore": "gore", "scary": "anything scary", "bleak": "bleak endings"}
        parts.append("keep out " + ", ".join(words.get(k, k) for k in stated["out"]))
    moods = chosen_moods(stated.get("moods") or [], stated.get("out") or [])
    if moods:
        parts.append("in the mood for " + ", ".join(m.lower() for m in moods))
    return "; ".join(parts)


# ─── Tone: taste on the title dials ───────────────────────────────────────


def tone_taste(positive: list, profiles: dict) -> dict:
    """Each dial's weighted mean over what they like, its spread, and how
    much it matters: a lot when they're consistent and away from the middle
    (always dark; always light), little when they range. Estimated profiles
    count half."""
    rows = [(profiles[k], w * (0.5 if getattr(profiles[k], "estimated", False) else 1.0))
            for k, w in positive if k in profiles]
    if len(rows) < 2:
        return {}
    total = sum(w for _, w in rows) or 1.0
    out = {}
    for name in next(iter(rows))[0].dials:
        mean = sum(p.dials[name] * w for p, w in rows) / total
        spread = math.sqrt(sum(w * (p.dials[name] - mean) ** 2 for p, w in rows) / total)
        out[name] = {"mean": round(mean, 2), "spread": round(spread, 2),
                     "weight": round((0.3 + abs(mean - 3) / 2) / (0.6 + spread), 3)}
    return out


def limits_from(signals: list[Signal], profiles: dict, now: float) -> dict:
    """Limits on dials from why they turned titles down, this last year."""
    out: dict = {}
    for s in signals:
        if s.reason not in REASONS or s.key not in profiles or now - s.at > 365 * DAY:
            continue
        dial, side = REASONS[s.reason]
        value = profiles[s.key].dials.get(dial, 3.0)
        if side == "max":
            out.setdefault(dial, {})["max"] = round(min(out.get(dial, {}).get("max", 9.0), max(1.5, value - 0.5)), 2)
        else:
            out.setdefault(dial, {})["min"] = round(max(out.get(dial, {}).get("min", 0.0), min(4.5, value + 0.5)), 2)
    return out


def tone_fit(profile, taste: "Taste") -> float:
    """How well a title's dials sit with their taste (0..1); 0.5 when
    either side is unknown."""
    if profile is None or not taste.tone:
        return 0.5
    num = den = 0.0
    for name, d in taste.tone.items():
        gap = abs(profile.dials.get(name, 3.0) - d["mean"])
        fit = max(0.0, 1 - gap / (2.2 * (0.8 + d["spread"])))
        num += d["weight"] * fit
        den += d["weight"]
    return num / den if den else 0.5


def over_limits(profile, taste: "Taste") -> float:
    """How far past their stated limits a title goes (0 within them)."""
    if profile is None or not taste.limits:
        return 0.0
    out = 0.0
    for dial, limit in taste.limits.items():
        value = profile.dials.get(dial, 3.0)
        if "max" in limit:
            out += max(0.0, value - limit["max"])
        if "min" in limit:
            out += max(0.0, limit["min"] - value)
    return out


def feel_likeness(a, b) -> float:
    """How alike two titles feel on their dials and subjects (0..1)."""
    if a is None or b is None:
        return 0.0
    gaps = [abs(a.dials[n] - b.dials.get(n, 3.0)) for n in a.dials]
    dial = 1 - (sum(gaps) / len(gaps)) / 4 if gaps else 0.0
    sa, sb = set(a.subjects), set(b.subjects)
    shared = len(sa & sb) / len(sa | sb) if sa and sb else 0.0
    return 0.75 * dial + 0.25 * shared


def strands(positive: list, titles: dict[str, Title], join: float = 0.22) -> list[dict]:
    """Group what someone likes into strands (true crime; nature; sport), so a
    set covers each rather than letting the biggest take every place. Each
    title joins the strand it most resembles, or starts its own."""
    groups: list[dict] = []
    for key, weight in positive:
        t = titles[key]
        best, alike = None, join
        for g in groups:
            score = max(likeness(t, titles[k]) for k in g["seeds"])
            if score >= alike:
                best, alike = g, score
        if best:
            best["seeds"].append(key)
            best["weight"] += weight
        else:
            groups.append({"seeds": [key], "weight": weight})
    total = sum(g["weight"] for g in groups) or 1.0
    out = []
    for g in sorted(groups, key=lambda g: -g["weight"]):
        members = [titles[k] for k in g["seeds"]]
        genre = Counter(x for t in members for x in t.genres[:2]).most_common(1)
        theme = Counter(x for t in members for x in _values(t, "keywords")[:6]).most_common(1)
        label = (theme[0][0] if theme and theme[0][1] >= 2 else genre[0][0].lower() if genre else "")
        kind = "series" if all(t.media_type == "tv" for t in members) else "films" if all(
            t.media_type == "movie" for t in members) else ""
        out.append({"name": " ".join(x for x in (label, kind) if x) or members[0].title,
                    "seeds": g["seeds"], "share": round(g["weight"] / total, 3),
                    "titles": [t.title for t in members[:5]]})
    return out


def describe(taste: Taste, titles: dict[str, Title], top: int = 6) -> dict:
    """The taste in plain facts, for the agent and the page."""
    f = taste.facets

    def best(facet, n=top, floor=0.2):
        return [v for v, s in f.get(facet, {}).items() if s >= floor][:n]

    # With little to go on, a person or theme seen once isn't a pattern.
    if taste.confidence == "low":
        counts: Counter = Counter()
        for key, _ in taste.seeds:
            if key in titles:
                counts.update(set(titles[key].people) | set(_values(titles[key], "keywords")))
        repeated = {v for v, c in counts.items() if c >= 2}
    else:
        repeated = None

    fame = taste.fame
    leaning = ("well-known titles" if fame >= 4.0 else "popular titles" if fame >= 3.4
               else "lesser-known titles" if fame >= 2.7 else "deep cuts")
    return {
        "genres": best("genres"),
        "themes": [v for v in best("keywords", 10, 0.15) if repeated is None or v in repeated],
        "people": [v for v in best("people", 8, 0.25) if repeated is None or v in repeated],
        "decades": best("decade", 4, 0.25),
        "languages": best("language", 4, 0.15),
        "films_vs_series": {k: round(v, 2) for k, v in taste.kinds.items()},
        "leans_toward": leaning,
        "new_release_share": taste.recent_share,
        "family_share": taste.kids_share,
        "avoids": {k: list(v)[:5] for k, v in taste.avoid.items() if k in ("genres", "keywords", "people") and v},
        "favourites": [titles[k].title for k, _ in taste.seeds[:8] if k in titles],
        "typical_rating": taste.rating,
        "series_from": [n for n, _ in Counter(n for k, _ in taste.seeds if k in titles
                                              for n in titles[k].networks).most_common(4)],
        "strands": [{"about": st["name"], "share": st["share"], "titles": st["titles"]} for st in taste.strands[:6]],
        "confidence": taste.confidence,
    }


# ─── Scoring ──────────────────────────────────────────────────────────────


@dataclass
class Scored:
    title: Title
    score: float
    fit: dict  # facet -> match 0..1
    because: list  # seed keys that led here (catalogue "more like this")
    matched: dict  # facet -> the values that matched
    lane: str = "match"  # match | new | stretch | here | popular
    in_library: bool = False
    sources: list = field(default_factory=list)  # how it was found
    famous: bool = False  # among the most-seen titles of their taste: probably seen
    follows: str = ""  # a film series they've watched part of
    profile: object = None  # its title_profiles.Profile, when known

    @property
    def key(self) -> str:
        return self.title.key


def facet_fit(values: list, weights_: dict, idf: Optional[dict] = None) -> tuple[float, list]:
    """How well a title's values for one facet meet the taste (0..1): the best
    two matches, so one strong match is not diluted by many small ones."""
    if not values or not weights_:
        return 0.0, []
    hits = sorted(((weights_.get(v, 0.0) * (min(1.5, idf.get(v, 1.0)) / 1.5 if idf else 1.0), v) for v in values),
                  reverse=True)
    hits = [(s, v) for s, v in hits if s > 0]
    if not hits:
        return 0.0, []
    score = hits[0][0] + (0.5 * hits[1][0] if len(hits) > 1 else 0.0)
    return min(1.0, score / 1.25), [v for _, v in hits[:3]]


# Votes' worth of an average rating a title's own rating is weighed against:
# series get far fewer votes than films, so fewer.
PRIOR = {"movie": 150, "tv": 80}


def bayes(t: Title) -> float:
    """The rating, pulled toward the middle when few have voted."""
    m = PRIOR.get(t.media_type, 150)
    return (t.votes * t.rating + m * 6.3) / (t.votes + m)


def quality(t: Title) -> float:
    """The rating, pulled toward the middle when few have voted (0..1)."""
    return max(0.0, min(1.0, (bayes(t) - 5.5) / 3.0))


def score(t: Title, taste: Taste, support: float = 0.0, because: Optional[list] = None,
          now: Optional[float] = None, in_library: bool = False, profile=None) -> Scored:
    """One candidate against the taste. ``support`` is how strongly the
    person's favourites point at it (0..1, from the catalogue's
    "more like this" lists)."""
    now = now or time.time()
    fit, matched = {}, {}
    for facet in FACETS:
        fit[facet], matched[facet] = facet_fit(_values(t, facet), taste.facets.get(facet, {}),
                                               taste.idf if facet == "keywords" else None)
    similarity = sum(FACETS[f] * fit[f] for f in FACETS)
    avoid = 0.0
    for facet in ("genres", "keywords", "people"):
        a, _ = facet_fit(_values(t, facet), taste.avoid.get(facet, {}))
        avoid += a * (0.5 if facet == "genres" else 0.35)
    # Fame: far from what they usually like costs a little.
    fame_gap = abs(math.log10(t.votes + 1) - taste.fame) / (taste.fame_spread * 2.2)
    fame_cost = 0.06 * max(0.0, fame_gap - 0.5)
    # Children's titles for someone who never watches them.
    kids = bool(set(t.genres) & FAMILY_GENRES)
    kids_cost = 0.18 if kids and taste.kids_share < 0.1 else 0.0
    # A household that watches children's titles: grown-up ratings step back.
    if taste.kids_share >= 0.3 and t.certification in GROWN_UP:
        kids_cost += 0.3 if t.certification in ("R", "NC-17", "TV-MA") else 0.12
    this_year = date.fromtimestamp(now).year
    fresh = t.year.isdigit() and int(t.year) >= this_year - 1
    new_bonus = 0.05 * (0.5 + taste.recent_share) if fresh else 0.0
    # Well below the standard of what they usually like.
    rating_cost = 0.08 * max(0.0, taste.rating_for(t.media_type) - 0.8 - bayes(t))
    follow_cost = 0.06 if t.collection_id and t.collection_id in taste.watched_series else 0.0
    if taste.tone and profile is not None:
        # Tone counts beside genres, themes and people: how dark, how fast,
        # how demanding, how it ends, matched to what they choose.
        fit["tone"] = tone_fit(profile, taste)
        match = 0.44 * similarity + 0.22 * fit["tone"]
    else:
        match = 0.58 * similarity
    limit_cost = 0.12 * over_limits(profile, taste)
    # Someone who mostly watches in other languages: English is the exception
    # (tone doesn't see language, so it would otherwise drift to English).
    if taste.foreign_share >= 0.6 and t.language == "en":
        limit_cost += 0.1 * taste.foreign_share
    total = (match + 0.16 * min(1.0, support) + 0.18 * quality(t) + new_bonus
             - fame_cost - kids_cost - rating_cost - follow_cost - limit_cost - 0.4 * avoid)
    lane = "here" if in_library else "new" if fresh else "match"
    if lane == "match" and fit["genres"] < 0.35 and (fit["people"] > 0.3 or fit["keywords"] > 0.35):
        lane = "stretch"
    return Scored(t, round(total, 4), {k: round(v, 3) for k, v in fit.items()}, because or [],
                  {k: v for k, v in matched.items() if v}, lane, in_library, profile=profile)


def famous(t: Title) -> bool:
    """So widely seen that almost anyone has watched it."""
    old = t.year.isdigit() and int(t.year) <= date.today().year - 4
    return old and t.votes >= (15000 if t.media_type == "movie" else 5000)


def mark_famous(scored: list["Scored"], taste: Taste, share: float = 0.15, now: Optional[float] = None):
    """Flag the candidates a fan of this taste has probably seen already: the
    most-voted tenth or so of what was found for them (by kind, a few years
    old, in their genres), and anything famous to everyone. Also flag
    follow-ups to film series they've watched. Both cost a little score."""
    this_year = date.fromtimestamp(now or time.time()).year
    for kind in ("movie", "tv"):
        group = sorted((s for s in scored if s.title.media_type == kind), key=lambda s: -s.title.votes)
        if not group:
            continue
        cut = group[max(0, int(len(group) * share) - 1)].title.votes
        for s in group:
            t = s.title
            old = t.year.isdigit() and int(t.year) <= this_year - 4
            # (Counting celebrated older titles as seen too was tried in
            # benchmark run 6: fewer classics, and worse sets.)
            if famous(t) or (old and t.votes >= max(cut, 300) and s.fit.get("genres", 0) >= 0.4):
                s.famous = True
                s.score = round(s.score - 0.06, 4)
            if t.collection_id and t.collection_id in taste.watched_series:
                s.follows = t.collection


def likeness(a: Title, b: Title) -> float:
    """How alike two titles are (0..1), for keeping a slate varied."""
    def jac(x, y):
        x, y = set(x), set(y)
        return len(x & y) / len(x | y) if x and y else 0.0

    same_series = 1.0 if a.collection_id and a.collection_id == b.collection_id else 0.0
    return max(same_series, 0.4 * jac(a.genres, b.genres) + 0.35 * jac(_values(a, "keywords"), _values(b, "keywords"))
               + 0.25 * jac(a.people, b.people))


def slate(scored: list[Scored], size: int = 12, variety: float = 0.3, kinds: str = "both",
          new_share: float = 0.17, taste: Optional[Taste] = None) -> list[Scored]:
    """Pick a varied set: best score first, each next pick traded off against
    how much it resembles what is already chosen. Films and series in about
    the proportion they watch them; each strand of their taste gets places in
    proportion to its share (at least one when it's a real strand); one title
    per film series, two per director, and a couple of new releases when there
    are good ones."""
    pool = [s for s in scored if kinds == "both" or s.title.media_type == kinds]
    pool.sort(key=lambda s: -s.score)
    pool = pool[: size * 10]
    chosen: list[Scored] = []
    series, directors = set(), Counter()
    want_new = max(1, round(size * new_share)) if any(s.lane == "new" for s in pool[: size * 3]) else 0
    # With little to go on (a download or two), one reading of it mustn't
    # fill the set: more variety, and at most half in either of its genres.
    main: list = []  # at most half in either of their main genres
    minority = ""  # and about a quarter the other kind: one series watched isn't a rule against films
    if taste and taste.confidence == "low":
        variety = max(variety, 0.45)
        main = list(taste.facets.get("genres", {}))[:2]
        if kinds == "both" and taste.kinds:
            minority = min(("movie", "tv"), key=lambda k: taste.kinds.get(k, 0.0))
    # How many of each kind, from what they watch (a little room either way).
    # (Shares of the set so far, held at every length, so the top picks
    # follow their mix too, not only the whole slate with its reserves.)
    caps = {"movie": 1.0, "tv": 1.0}
    if taste and kinds == "both" and taste.kinds:
        room = 0.4 if taste.confidence == "low" else 0.12  # one series watched isn't a rule against films
        for kind in caps:
            caps[kind] = min(1.0, taste.kinds.get(kind, 0.0) + room)
    # Calibrated to their languages too (Steck, "Calibrated recommendations"):
    # someone who mostly watches in other languages gets English about as
    # often as they choose it, a little more.
    english = 1.0  # the largest share of the set so far that may be in English
    if taste and taste.foreign_share >= 0.5:
        english = 1.1 - taste.foreign_share
    # Places per strand: proportional, at least one for any strand with a tenth.
    quotas: dict[str, int] = {}
    if taste and len(taste.strands) > 1:
        for st in taste.strands:
            if st["share"] >= 0.1:
                quotas[st["name"]] = max(1, round(size * st["share"]))
    strand_of = {}
    if taste:
        for s in pool:
            strand_of[s.key] = taste.strand_of(s.because)
    used: Counter = Counter()
    while pool and len(chosen) < size:
        best, best_value = None, -9.0
        need_new = want_new and sum(1 for c in chosen if c.lane == "new") < want_new and len(chosen) >= size - want_new * 2
        need_other = minority and sum(1 for c in chosen if c.title.media_type == minority) < \
            math.floor((len(chosen) + 1) * 0.25)
        for s in pool:
            t = s.title
            if t.collection_id and t.collection_id in series:
                continue
            if any(directors[d] >= 2 for d in t.directors[:1]):
                continue
            if caps.get(t.media_type, 1.0) < 1 and sum(1 for c in chosen if c.title.media_type == t.media_type) + 1 > \
                    max(1, math.ceil((len(chosen) + 1) * caps[t.media_type])):
                continue
            if t.language == "en" and english < 1 and sum(1 for c in chosen if c.title.language == "en") + 1 > \
                    max(1, math.ceil((len(chosen) + 1) * english)):
                continue  # at every length, so the top picks are calibrated too
            if need_new and s.lane != "new":
                continue
            if need_other and t.media_type != minority:
                continue
            if any(g in t.genres and sum(1 for c in chosen if g in c.title.genres) + 1 >
                   max(1, math.ceil((len(chosen) + 1) * 0.5)) for g in main):
                continue
            penalty = max((likeness(t, c.title) for c in chosen), default=0.0)
            value = (1 - variety) * s.score - variety * penalty * 0.6
            strand = strand_of.get(s.key, "")
            if strand in quotas:
                # Over its share: step back; under it: step forward.
                value += 0.04 if used[strand] < quotas[strand] else -0.05 * (used[strand] - quotas[strand] + 1)
            if value > best_value:
                best, best_value = s, value
        if best is None:
            if need_new:
                want_new = 0
                continue
            if need_other:
                minority = ""  # none of the other kind left
                continue
            if main:
                main = []  # too few outside them: fill the rest
                continue
            if any(c < 1 for c in caps.values()):
                caps = {k: 1.0 for k in caps}  # too few of one kind: the other fills the rest
                continue
            break
        chosen.append(best)
        pool.remove(best)
        used[strand_of.get(best.key, "")] += 1
        if best.title.collection_id:
            series.add(best.title.collection_id)
        directors.update(best.title.directors[:1])
    return chosen


def reason(s: Scored, titles: dict[str, Title]) -> str:
    """A plain reason for a pick, when no model wrote one."""
    t = s.title
    seed = next((titles[k].title for k in s.because if k in titles), "")
    people = [p for p in s.matched.get("people", []) if p in t.people]
    if s.in_library:
        lead = "Already in Sparrow"
        if seed:
            return f"{lead}, and like {seed}"
        genre = next(iter(s.matched.get("genres", [])), "")
        return f"{lead}: {genre.lower()} you haven't watched" if genre else f"{lead}, not watched yet"
    if people and t.directors and people[0] in t.directors:
        return f"From {people[0]}" + (f", like {seed}" if seed else "")
    if seed:
        return f"Because you liked {seed}"
    if people:
        return f"With {people[0]}"
    themes = s.matched.get("keywords", [])
    if themes:
        return f"More {themes[0]}"
    genre = next(iter(s.matched.get("genres", [])), "")
    if s.lane == "new":
        return f"New {genre.lower()}".strip() if genre else "New this year"
    return f"Highly rated {genre.lower()}".strip() if genre else "Highly rated"


_SEQUEL = re.compile(r"\b(?:part\s+)?(?:ii|iii|iv|[2-9])\b|\bchapter\s+\w+", re.I)


def looks_like_sequel(t: Title) -> bool:
    return bool(t.collection_id) and bool(_SEQUEL.search(t.title))

"""Find beyond titles: people, studios, film series, genres, years, languages
and catalogue keywords ("tom hanks", "studio ghibli", "war movies", "1980 sci
fi"), answered from the title facts (``title_facts.py``) held in memory.

Reading. The query's words are matched against a vocabulary of things: names
from the facts (people, studios and channels, film series, keywords) and a
short written one (genres in everyday words, decades, languages and
countries, films or series, best, new, classic), with the title index's typo
allowance; a year is a year. A reading explains every word with things and a
few joining words ("with", "from", "the"), so "1980 sci fi" reads as the year
1980 and science fiction, and each reading is a section of the titles that
have all of its things. An exact year comes with the rest of its decade
straight after it ("More 80s sci-fi").

Ranking. One score, in the title index's units (fame: +1 is about ten times
the votes):

    a title in a section = fame + belonging (a lead role, directing, the
                           first genre or studio) + personal fit
    a section            = its best titles' fame and belonging
                           + how well the words named its things - typos

Personal fit (taste, and what the person is watching, saved or turned down)
reorders titles inside a section and never moves a section. Weights are in
``WEIGHTS`` and tuned by ``tests/evals/find_bench.py``. No model call.
"""

from __future__ import annotations

import bisect
import math
import re
import time
import weakref
from array import array
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Optional

import numpy as np
from rapidfuzz import process
from rapidfuzz.distance import OSA

from .title_index import allowance, plain, words

WEIGHTS = {
    "typo": 1.56,  # one typo, in fame: about thirty times fewer votes
    "lead": 1.0,  # a lead role, directing or creating, over a small part
    "support": 0.42,  # a supporting role, writing it, the book it's from, its music
    "main_genre": 0.5,  # the title's first genre is the one asked for
    "main_studio": 0.09,  # the studio is named first
    "main_keyword": 0.5,  # the subject is among the title's first few keywords
    "best": 0.7,  # "best" and "classic": per rating point over 6.5
    "reading": 1.0,  # how well the words named the section's things
    "titles_dropped": 2.0,  # titles found only by leaving words out
    "gap": 2.5,  # sections this far below the best one are left out
    "personal": 1.2,  # taste fit within a section, times confidence
    "section_fame": 1.0,  # fame's share of the order within a section, for someone with a taste
    "personal_titles": 0.4,  # taste fit among titles named: a tie-break
    "history": 0.94,  # watching, saved or in Sparrow; turned down
    "limit": 1.0,  # a genre they keep out, within a section
}
# How surely each kind of word names its thing (0..1), before WEIGHTS["reading"].
QUALITY = {
    "person": 1.0, "surname": 0.45, "studio": 1.0, "franchise": 1.0, "keyword": 0.5, "genre": 0.7,
    "language": 0.6, "country": 0.6, "decade": 0.5, "year": 0.1, "range": 0.4,
    "subjects": 0.5,  # less, for each subject beyond the first
}
SECTIONS = 3  # most sections shown with the titles
SHOWN = 8  # titles a section shows in the list
ALL = 120  # titles a section's own page shows
MIN_CREDITS = 2  # a person needs this many credits, or one well-known title
MIN_KEYWORD = 5  # a keyword needs this many titles
MAIN_KEYWORDS = 5  # a title's first few keywords are what it's most about
MAX_TOKENS = 8
MAX_FORM = 6  # most words in one name matched as a unit
PREFIX = 0.3  # a word only begun, in typos
PREFIX_MOST = 4000  # a word still being typed that begins more words than this isn't expanded

# The catalogue's genres: id -> its name, for films and series.
TMDB_GENRES = {
    28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy", 80: "Crime", 99: "Documentary", 18: "Drama",
    10751: "Family", 14: "Fantasy", 36: "History", 27: "Horror", 10402: "Music", 9648: "Mystery",
    10749: "Romance", 878: "Science Fiction", 10770: "TV Movie", 53: "Thriller", 10752: "War", 37: "Western",
    10759: "Action & Adventure", 10762: "Kids", 10763: "News", 10764: "Reality", 10765: "Sci-Fi & Fantasy",
    10766: "Soap", 10767: "Talk", 10768: "War & Politics",
}
GENRE_BIT = {g: n for n, g in enumerate(sorted(TMDB_GENRES))}

# Genres in everyday words: key -> (singular, plural, film ids, series ids, words).
GENRES = {
    "action": ("Action", "Action", [28], [10759], ["action"]),
    "adventure": ("Adventure", "Adventure", [12], [10759], ["adventure", "adventures"]),
    "animation": ("Animated", "Animation", [16], [16], ["animation", "animated", "cartoon", "cartoons"]),
    "comedy": ("Comedy", "Comedies", [35], [35], ["comedy", "comedies", "funny"]),
    "crime": ("Crime", "Crime", [80], [80], ["crime"]),
    "documentary": ("Documentary", "Documentaries", [99], [99],
                    ["documentary", "documentaries", "doco", "docos", "docuseries", "doc"]),
    "drama": ("Drama", "Dramas", [18], [18], ["drama", "dramas"]),
    "family": ("Family", "Family", [10751], [10751, 10762], ["family"]),
    "fantasy": ("Fantasy", "Fantasy", [14], [10765], ["fantasy"]),
    "history": ("Historical", "History", [36], [], ["history", "historical", "period"]),
    "horror": ("Horror", "Horror", [27], [], ["horror", "horrors", "scary"]),
    "music": ("Music", "Music", [10402], [], ["music"]),
    "mystery": ("Mystery", "Mysteries", [9648], [9648], ["mystery", "mysteries", "whodunnit", "whodunit"]),
    "romance": ("Romantic", "Romance", [10749], [], ["romance", "romantic", "romances", "love story"]),
    "scifi": ("Sci-fi", "Sci-fi", [878], [10765], ["sci fi", "scifi", "science fiction", "sf", "syfy"]),
    "thriller": ("Thriller", "Thrillers", [53], [], ["thriller", "thrillers", "suspense"]),
    "war": ("War", "War", [10752], [10768], ["war"]),
    "western": ("Western", "Westerns", [37], [37], ["western", "westerns", "cowboy", "cowboys"]),
    "kids": ("Kids'", "Kids'", [10751], [10762], ["kids", "kid", "children", "childrens", "kiddie"]),
    "reality": ("Reality", "Reality", [], [10764], ["reality"]),
    "soap": ("Soap", "Soaps", [], [10766], ["soap", "soaps", "soap opera", "soap operas"]),
    "talk": ("Talk", "Talk shows", [], [10767], ["talk show", "talk shows", "chat show", "chat shows"]),
    "news": ("News", "News", [], [10763], ["news"]),
}
# Words that name more than one thing at once.
COMBOS = {
    "rom com": ["g:romance", "g:comedy"], "romcom": ["g:romance", "g:comedy"], "romcoms": ["g:romance", "g:comedy"],
    "rom coms": ["g:romance", "g:comedy"], "romantic comedy": ["g:romance", "g:comedy"],
    "romantic comedies": ["g:romance", "g:comedy"], "anime": ["g:animation", "l:ja"],
    "k drama": ["l:ko", "g:drama", "t:tv"], "kdrama": ["l:ko", "g:drama", "t:tv"],
    "k dramas": ["l:ko", "g:drama", "t:tv"], "kdramas": ["l:ko", "g:drama", "t:tv"],
    "bollywood": ["l:hi", "t:movie"], "j horror": ["l:ja", "g:horror"], "sitcom": ["g:comedy", "t:tv"],
    "sitcoms": ["g:comedy", "t:tv"], "nordic noir": ["c:NORDIC", "g:crime"], "scandi noir": ["c:NORDIC", "g:crime"], "docuseries": ["g:documentary", "t:tv"], "cartoon series": ["g:animation", "t:tv"],
}
LANGUAGES = {
    "ko": ("Korean", ["korean"]), "ja": ("Japanese", ["japanese"]), "fr": ("French", ["french"]),
    "es": ("Spanish", ["spanish", "spanish language"]), "de": ("German", ["german"]),
    "it": ("Italian", ["italian"]), "zh": ("Chinese", ["chinese", "mandarin"]), "cn": ("Cantonese", ["cantonese"]),
    "hi": ("Hindi", ["hindi"]), "ta": ("Tamil", ["tamil"]), "te": ("Telugu", ["telugu"]),
    "ml": ("Malayalam", ["malayalam"]), "tr": ("Turkish", ["turkish"]), "da": ("Danish", ["danish"]),
    "sv": ("Swedish", ["swedish"]), "no": ("Norwegian", ["norwegian"]), "fi": ("Finnish", ["finnish"]),
    "is": ("Icelandic", ["icelandic"]), "nl": ("Dutch", ["dutch", "flemish"]), "pl": ("Polish", ["polish"]),
    "ru": ("Russian", ["russian"]), "pt": ("Portuguese", ["portuguese"]), "th": ("Thai", ["thai"]),
    "fa": ("Persian", ["persian", "farsi", "iranian"]), "ar": ("Arabic", ["arabic"]), "he": ("Hebrew", ["hebrew"]),
    "el": ("Greek", ["greek"]), "cs": ("Czech", ["czech"]), "hu": ("Hungarian", ["hungarian"]),
    "ro": ("Romanian", ["romanian"]), "id": ("Indonesian", ["indonesian"]), "tl": ("Filipino", ["filipino", "tagalog"]),
    "vi": ("Vietnamese", ["vietnamese"]), "uk": ("Ukrainian", ["ukrainian"]), "en": ("English", ["english"]),
    "foreign": ("Foreign", ["foreign", "foreign language", "subtitled", "world cinema"]),
}
COUNTRIES = {
    "GB": ("British", ["british", "uk", "english made"], ["GB"]),
    "IE": ("Irish", ["irish"], ["IE"]),
    "AU": ("Australian", ["australian", "aussie"], ["AU"]),
    "NZ": ("New Zealand", ["new zealand", "kiwi"], ["NZ"]),
    "CA": ("Canadian", ["canadian"], ["CA"]),
    "IN": ("Indian", ["indian"], ["IN"]),
    "MX": ("Mexican", ["mexican"], ["MX"]),
    "BR": ("Brazilian", ["brazilian"], ["BR"]),
    "AR": ("Argentine", ["argentine", "argentinian", "argentinean"], ["AR"]),
    "HK": ("Hong Kong", ["hong kong"], ["HK"]),
    "TW": ("Taiwanese", ["taiwanese"], ["TW"]),
    "NORDIC": ("Nordic", ["nordic", "scandinavian", "scandi"],
               ["SE", "NO", "DK", "FI", "IS"]),
}
KINDS = {"movie": ["movie", "movies", "film", "films", "flick", "flicks", "cinema"],
         "tv": ["show", "shows", "series", "tv", "tv show", "tv shows", "tv series", "television",
                "miniseries", "mini series", "limited series", "box set", "boxset"]}
QUALITIES = {"best": ["best", "top", "greatest", "great", "good", "acclaimed", "top rated", "highest rated",
                      "best rated", "must see", "must watch", "essential", "masterpiece", "masterpieces"],
             "new": ["new", "newest", "latest", "recent", "this year", "brand new"],
             "classic": ["classic", "classics", "old", "golden age", "vintage"],
             "popular": ["popular", "trending", "most popular", "famous"]}
FILLERS = {"with", "starring", "featuring", "feat", "ft", "by", "from", "directed", "made", "about", "set",
           "in", "on", "and", "the", "a", "an", "of", "for", "to", "or", "era", "years", "decade", "all",
           "some", "any", "me", "watch", "find", "s", "produced", "written", "voiced", "plus"}
DECADE_WORDS = {"twenties": 1920, "thirties": 1930, "forties": 1940, "fifties": 1950, "sixties": 1960,
                "seventies": 1970, "eighties": 1980, "nineties": 1990, "noughties": 2000, "aughts": 2000,
                "naughties": 2000, "tens": 2010}
DECADE_PART = {"early": (0, 3), "mid": (3, 6), "late": (6, 9)}
_DECADE = re.compile(r"(?:(1[89]|20)(\d)0|(\d)0)s")
# Words that name a company's kind, not the company: "Pixar Animation Studios" is Pixar.
COMPANY_WORDS = {"studio", "studios", "pictures", "picture", "films", "film", "productions", "production",
                 "entertainment", "animation", "company", "co", "corporation", "corp", "inc", "ltd", "llc",
                 "limited", "media", "group", "international", "the", "and", "motion", "features", "feature",
                 "television", "tv", "channel", "network", "classics", "releasing", "distribution", "presents"}
# A brand is every studio and channel named with its word: "disney" is Walt
# Disney Pictures, its animation studios, Disney+ and Disney Channel together.
BRANDS = {
    "disney": "Disney", "marvel": "Marvel", "warner": "Warner Bros.", "dreamworks": "DreamWorks", "bbc": "BBC",
    "hbo": "HBO", "netflix": "Netflix", "amazon": "Amazon", "apple": "Apple", "universal": "Universal",
    "paramount": "Paramount", "sony": "Sony", "fox": "Fox", "nickelodeon": "Nickelodeon", "lionsgate": "Lionsgate",
    "lucasfilm": "Lucasfilm", "pixar": "Pixar", "illumination": "Illumination", "aardman": "Aardman",
    "toho": "Toho", "ghibli": "Studio Ghibli", "dc": "DC", "miramax": "Miramax", "hulu": "Hulu",
    "cartoon network": "Cartoon Network", "showtime": "Showtime", "fx": "FX", "amc": "AMC",
}
STUDIO_ALIASES = {"warner brothers": "warner", "wb": "warner", "20th century": "fox", "mgm": "s.metro-goldwyn-mayer",
                  "walt disney": "disney", "prime video": "amazon", "apple tv": "apple", "dc comics": "dc",
                  "dc studios": "dc", "studio ghibli": "ghibli"}
SURNAME_SKIP = {"jr", "sr", "ii", "iii", "iv"}
META_KEYWORDS = {
    "duringcreditsstinger", "aftercreditsstinger", "woman director", "3d", "imax", "independent film",
    "short film", "lgbt", "gay theme", "based on novel or book", "anime", "live action and animation",
}

SET_NAMES = {("g.animation", "l.ja"): "Anime", ("g.drama", "l.ko", "t.tv"): "K-dramas",
             ("l.hi", "t.movie"): "Bollywood films", ("g.comedy", "g.romance"): "Romantic comedies",
             ("g.comedy", "t.tv"): "Comedy series"}

FAMILY_BITS = sum(1 << GENRE_BIT[g] for g in (10751, 10762))
GROWN_UP_BITS = sum(1 << GENRE_BIT[g] for g in (27, 53, 80, 10752))

LEAD, SUPPORT, MINOR = 0, 1, 2  # how much a title is someone's or something's
NAMED = ("person", "surname", "studio", "franchise", "keyword")  # forms from the catalogue's names
ROLES = {"a": 0, "c": 1, "d": 2, "w": 3, "n": 4, "m": 5}  # acted, created, directed, wrote, the book, the music


def _fold(token: str) -> list[str]:
    """A word and its singular: "comedies" → "comedy", "zombies" → "zombie"."""
    out = [token]
    if len(token) > 4 and token.endswith("ies"):
        out.append(token[:-3] + "y")
    if len(token) > 4 and token.endswith("es"):
        out.append(token[:-2])
    if len(token) > 3 and token.endswith("s") and not token.endswith("ss"):
        out.append(token[:-1])
    return out


def decade_of(token: str) -> Optional[int]:
    """ "80s", "1980s", "eighties" → 1980."""
    if token in DECADE_WORDS:
        return DECADE_WORDS[token]
    m = _DECADE.fullmatch(token)
    if not m:
        return None
    if m.group(1):
        return int(m.group(1) + m.group(2) + "0")
    d = int(m.group(3))
    return 2000 + 10 * d if d < 2 else 1900 + 10 * d


def is_year(token: str) -> bool:
    return len(token) == 4 and token.isdigit() and 1870 <= int(token) <= date.today().year + 5


def era_name(lo: int, hi: int) -> str:
    def decade(y):
        return f"{y % 100:02d}s" if 1920 <= y < 2000 else f"{y}s"
    if lo == hi:
        return str(lo)
    base = lo - lo % 10
    for part, (a, b) in DECADE_PART.items():
        if lo == base + a and hi == base + b:
            return f"{part} {decade(base)}"
    if lo == base and hi == base + 9:
        return decade(base)
    return f"{lo}–{hi}"


class Lexicon:
    """Names as words, matched with typos: which forms a run of query words
    could be, and at what cost."""

    def __init__(self, forms: list[tuple[tuple[str, ...], int]]):
        vocab = sorted({w for ws, _ in forms for w in ws})
        self.vocab = vocab
        self.word_id = {w: n for n, w in enumerate(vocab)}
        self.target = array("I", (t for _, t in forms))
        self.length = bytes(min(255, len(ws)) for ws, _ in forms)
        self.flat = array("I")
        self.offsets = array("I", [0])
        postings: dict[int, list[int]] = defaultdict(list)
        for f, (ws, _) in enumerate(forms):
            ids = [self.word_id[w] for w in ws]
            self.flat.extend(ids)
            self.offsets.append(len(self.flat))
            for w in set(ids):
                postings[w].append(f)
        self.postings = [array("I", postings.get(n, ())) for n in range(len(vocab))]
        by_length: dict[int, list[str]] = defaultdict(list)
        for w in vocab:
            if not w.isdigit():
                by_length[len(w)].append(w)
        self.by_length = dict(by_length)
        self._cache: dict[tuple, dict[int, float]] = {}

    def _span(self, start: str) -> range:
        lo = bisect.bisect_left(self.vocab, start)
        return range(lo, bisect.bisect_left(self.vocab, start + "￿", lo))

    def expand(self, token: str, typing: bool, alone: bool) -> dict[int, float]:
        """Words one query word can be: itself or its singular (free), a word
        it begins while still typed (free), or within the typo allowance."""
        key = (token, typing, alone)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        out: dict[int, float] = {}
        for form in _fold(token):
            if form in self.word_id:
                out[self.word_id[form]] = 0.0
        whole = len(token) >= 4 and token in self.word_id
        if typing and len(token) >= (3 if alone else 1) and not whole:
            span = self._span(token)
            if len(span) <= PREFIX_MOST:
                for w in span:
                    out.setdefault(w, PREFIX)
        k = allowance(token)
        if k:
            for n in range(len(token) - k, len(token) + k + 1):
                for w, d, _ in process.extract(token, self.by_length.get(n, ()), scorer=OSA.distance,
                                               score_cutoff=k, limit=None):
                    number = self.word_id[w]
                    if d < out.get(number, 99):
                        out[number] = float(d)
        if len(self._cache) > 8192:
            self._cache.clear()
        self._cache[key] = out
        return out

    def match(self, span: tuple[str, ...], typing: bool) -> list[tuple[int, float]]:
        """Forms that are exactly these words in this order: (form, typos)."""
        n = len(span)
        expansions = [self.expand(t, typing and i == n - 1, n == 1) for i, t in enumerate(span)]
        # A last word still being typed can begin too many words to list ("tom h"):
        # then the words before it find the forms, and it's checked against those.
        last = span[-1]
        open_end = (typing and n > 1 and not (len(last) >= 4 and last in self.word_id)
                    and len(self._span(last)) > PREFIX_MOST)
        if not all(e or (open_end and i == n - 1) for i, e in enumerate(expansions)):
            return []
        sizes = [sum(len(self.postings[w]) for w in e) for e in expansions]
        lead = min(range(n - 1) if open_end else range(n), key=sizes.__getitem__)
        if sizes[lead] > 200000:
            return []
        found: dict[int, float] = {}
        flat, offsets, length, vocab = self.flat, self.offsets, self.length, self.vocab
        for w, cost in expansions[lead].items():
            for f in self.postings[w]:
                if length[f] != n or f in found:
                    continue
                start = offsets[f]
                if flat[start + lead] != w:
                    continue
                total = 0.0
                for i in range(n):
                    c = expansions[i].get(flat[start + i])
                    if c is None and open_end and i == n - 1 and vocab[flat[start + i]].startswith(last):
                        c = PREFIX
                    if c is None:
                        break
                    total += c
                else:
                    found[f] = total
        return list(found.items())


class Members:
    """The titles each concept holds and how much each is its own, kept as
    ranges of a few shared arrays (a quarter of a million small arrays would
    cost far more than the titles in them)."""

    EMPTY = (np.zeros(0, np.int32), np.zeros(0, np.uint8))

    def __init__(self):
        self.arrays: list[tuple[np.ndarray, np.ndarray]] = []
        self.src, self.lo, self.hi = array("i"), array("i"), array("i")

    def add(self):
        self.src.append(-1)
        self.lo.append(0)
        self.hi.append(0)

    def source(self, nums: np.ndarray, strength: np.ndarray) -> int:
        self.arrays.append((nums, strength))
        return len(self.arrays) - 1

    def set(self, c: int, source: int, lo: int, hi: int):
        self.src[c], self.lo[c], self.hi[c] = source, lo, hi

    def __getitem__(self, c: int) -> tuple[np.ndarray, np.ndarray]:
        source = self.src[c]
        if source < 0:
            return self.EMPTY
        nums, strength = self.arrays[source]
        return nums[self.lo[c]:self.hi[c]], strength[self.lo[c]:self.hi[c]]

    def __len__(self) -> int:
        return len(self.src)


@dataclass(slots=True)
class Concept:
    kind: str  # person studio franchise keyword genre language country kind quality
    key: str  # stable: p31, s.ghibli, f10, k9951, g.scifi, l.ko, c.GB, t.movie, q.best
    name: str
    prior: float = 0.0  # how much it holds: log10 of its titles' summed fame
    label: str = ""
    size: int = 0


@dataclass
class Reading:
    concepts: list  # (concept number, quality kind)
    years: Optional[tuple] = None  # (lo, hi)
    year_quality: str = ""
    typos: float = 0.0
    fillers: int = 0

    @property
    def quality(self) -> float:
        kinds = [q for _, q in self.concepts if q] + ([self.year_quality] if self.year_quality else [])
        if not kinds:
            return 0.0
        # Subjects put together ("christmas" and "vacation") are a guess at a title's words.
        subjects = sum(1 for q in kinds if q == "keyword")
        return sum(QUALITY.get(q, 0.0) for q in kinds) / len(kinds) - QUALITY["subjects"] * max(0, subjects - 1)


@dataclass
class Personal:
    """One person's taste in the index's terms, and what they've done with
    titles: built by ``ConceptIndex.personal`` and kept a few minutes."""

    weight: float = 0.0  # taste confidence: 0 none, up to 1
    history: dict = field(default_factory=dict)  # title number -> -1..1
    seen: set = field(default_factory=set)  # title numbers finished
    genres: dict = field(default_factory=dict)  # catalogue genre id -> 0..1
    keywords: dict = field(default_factory=dict)  # keyword id -> 0..1
    people: dict = field(default_factory=dict)  # person id -> 0..1
    decades: dict = field(default_factory=dict)  # 1980 -> 0..1
    languages: dict = field(default_factory=dict)  # "ja" -> 0..1
    kinds: dict = field(default_factory=dict)  # "movie" -> 0..1
    avoid_genres: dict = field(default_factory=dict)
    avoid_keywords: dict = field(default_factory=dict)
    avoid_people: dict = field(default_factory=dict)
    never: int = 0  # genre bits kept out
    family: float = 0.0  # share of what they like that's for children
    built: float = 0.0


def _best_two(values, weights: dict) -> float:
    if not weights:
        return 0.0
    hits = sorted((weights.get(v, 0.0) for v in values), reverse=True)
    if not hits or hits[0] <= 0:
        return 0.0
    score = hits[0] + (0.5 * hits[1] if len(hits) > 1 and hits[1] > 0 else 0.0)
    return min(1.0, score / 1.25)


class ConceptIndex:
    """The facts of every title in the title index, laid out by the index's
    title numbers (best known first), with the vocabulary that reads queries."""

    def __init__(self, index, facts: Iterable, people, names: dict[str, dict]):
        """``people`` is {person id: (name, popularity, department)}, or a
        function giving that for a set of ids (only the people kept are asked for)."""
        self.index = index
        n = index.size
        self.size = n
        self.fame = np.frombuffer(index.fame, dtype=np.float64)
        self.kinds = np.frombuffer(index.kinds, dtype=np.uint8)
        self.years = np.frombuffer(index.years, dtype=np.uint16)
        self.rating = np.frombuffer(index.ratings, dtype=np.float32)
        self.votes = np.frombuffer(index.votes, dtype=np.uint32)
        self.has = np.zeros(n, dtype=bool)
        self.gmask = np.zeros(n, dtype=np.uint32)
        self.gfirst = np.full(n, 255, dtype=np.uint8)
        self.cmask = np.zeros(n, dtype=np.uint16)
        self.lang = np.zeros(n, dtype=np.uint16)
        self.languages = [""]
        lang_id = {"": 0}
        country_bit = {}
        for code, (_, _, codes) in COUNTRIES.items():
            for c in codes:
                country_bit.setdefault(c, 0)
                country_bit[c] |= 1 << list(COUNTRIES).index(code)
        # Raw links: (thing, title number, strength), collected per kind of thing.
        raw = {k: (array("i"), array("i"), array("B")) for k in ("p", "s", "n", "f", "k")}
        roles = array("B")  # each person link's role (ROLES), alongside raw["p"]
        kw_flat, kw_off = array("i"), array("I", [0])
        pp_flat, pp_off = array("i"), array("I", [0])
        number = index.number
        order = array("I")  # title numbers in the order their per-title lists were written
        import json

        for row in facts:
            i = number(row["media_type"], row["tmdb_id"])
            if i is None:
                continue
            self.has[i] = True
            genres = json.loads(row["genres"])
            mask = 0
            for g in genres:
                if g in GENRE_BIT:
                    mask |= 1 << GENRE_BIT[g]
            self.gmask[i] = mask
            if genres and genres[0] in GENRE_BIT:
                self.gfirst[i] = GENRE_BIT[genres[0]]
            code = row["language"] or ""
            if code not in lang_id:
                lang_id[code] = len(self.languages)
                self.languages.append(code)
            self.lang[i] = lang_id[code]
            cm = 0
            for c in json.loads(row["countries"]):
                cm |= country_bit.get(c, 0)
            self.cmask[i] = cm
            cast = json.loads(row["cast_ids"])
            crew = json.loads(row["crew"])
            p_ids, p_num, p_str = raw["p"]
            for pid, billed in cast:
                p_ids.append(pid)
                p_num.append(i)
                p_str.append(LEAD if billed < 3 else SUPPORT if billed < 6 else MINOR)
                roles.append(ROLES["a"])
            tv = row["media_type"] == "tv"
            for pid, role in crew:
                if tv and role not in ("c", "m"):
                    continue  # a series' episode directors and writers aren't its makers
                p_ids.append(pid)
                p_num.append(i)
                p_str.append(LEAD if role in ("d", "c") else SUPPORT)
                roles.append(ROLES.get(role, ROLES["w"]))
            for kind, field_ in (("s", "companies"), ("n", "networks")):
                ids, nums, strength = raw[kind]
                for pos, cid in enumerate(json.loads(row[field_])):
                    ids.append(cid)
                    nums.append(i)
                    strength.append(LEAD if pos == 0 else SUPPORT)
            if row["collection"]:
                ids, nums, strength = raw["f"]
                ids.append(row["collection"])
                nums.append(i)
                strength.append(LEAD)
            ids, nums, strength = raw["k"]
            keywords = json.loads(row["keywords"])
            for place, kid in enumerate(keywords):
                # The catalogue lists what a title is most about first.
                ids.append(kid)
                nums.append(i)
                strength.append(LEAD if place < MAIN_KEYWORDS else SUPPORT)
            order.append(i)
            kw_flat.extend(keywords[:20])
            kw_off.append(len(kw_flat))
            directors = [pid for pid, role in crew if role == ("c" if tv else "d")][:2]
            animated = 16 in genres
            pp_flat.extend(directors if animated else directors + [pid for pid, _ in cast[:5]])
            pp_off.append(len(pp_flat))
        # Per-title lists (for taste) indexed by title number.
        where = np.full(n, -1, dtype=np.int64)
        where[np.frombuffer(order, dtype=np.uint32)] = np.arange(len(order))
        self._where = where
        self._kw = (np.frombuffer(kw_flat, dtype=np.int32), np.frombuffer(kw_off, dtype=np.uint32))
        self._pp = (np.frombuffer(pp_flat, dtype=np.int32), np.frombuffer(pp_off, dtype=np.uint32))
        self.lang_id = lang_id
        self.facts_count = int(self.has.sum())

        self.concepts: list[Concept] = []
        self.by_key: dict[str, int] = {}
        forms: list[tuple[tuple[str, ...], int]] = []
        self.form_quality: list[str] = []
        self.targets: list[tuple[int, ...]] = []
        target_of: dict[tuple, int] = {}
        members = Members()

        def concept(kind, key, name, label="", prior=0.0, size=0) -> int:
            if key in self.by_key:
                return self.by_key[key]
            self.concepts.append(Concept(kind, key, name, prior, label, size))
            self.by_key[key] = len(self.concepts) - 1
            members.add()
            return len(self.concepts) - 1

        plain: set[str] = set()  # the written vocabulary's words, once it's made

        def everyday(w: str) -> bool:
            return w in plain or w + "s" in plain or any(f in plain for f in _fold(w))

        def add_form(text: str, targets: tuple[int, ...], quality: str):
            ws = tuple(words(text))
            if not ws or len(ws) > MAX_FORM or all(w in FILLERS for w in ws):
                return
            if quality in NAMED and all(everyday(w) for w in ws):
                return  # a studio called "Best Film" or a series called "War" can't take those words
            t = target_of.get((targets, quality))
            if t is None:
                t = target_of[(targets, quality)] = len(self.targets)
                self.targets.append(targets)
                self.form_quality.append(quality)
            forms.append((ws, t))

        def links(kind):
            ids, nums, strength = raw[kind]
            ids = np.frombuffer(ids, dtype=np.int32)
            nums = np.frombuffer(nums, dtype=np.int32)
            strength = np.frombuffer(strength, dtype=np.uint8)
            # Strongest link per (thing, title) first.
            o = np.lexsort((strength, nums, ids))
            ids, nums, strength = ids[o], nums[o], strength[o]
            keep = np.ones(len(ids), dtype=bool)
            keep[1:] = (ids[1:] != ids[:-1]) | (nums[1:] != nums[:-1])
            ids, nums, strength = ids[keep], nums[keep], strength[keep]
            things, starts = np.unique(ids, return_index=True)
            ends = np.append(starts[1:], len(ids))
            return ids, nums, strength, things, starts, ends

        fame_pow = np.power(10.0, np.clip(self.fame, -2, 9))

        def weight_of(nums_slice) -> float:
            return float(np.log10(fame_pow[nums_slice].sum() + 1))

        # The written vocabulary.
        for key, (single, plural, film, series, ws) in GENRES.items():
            c = concept("genre", f"g.{key}", plural, "Genre")
            for w in ws:
                add_form(w, (c,), "genre")
        for code, (adjective, ws) in LANGUAGES.items():
            c = concept("language", f"l.{code}", adjective, "Language")
            for w in ws:
                add_form(w, (c,), "language")
        for code, (adjective, ws, _) in COUNTRIES.items():
            c = concept("country", f"c.{code}", adjective, "Country")
            for w in ws:
                add_form(w, (c,), "country")
        for kind, ws in KINDS.items():
            c = concept("kind", f"t.{kind}", "Films" if kind == "movie" else "Series")
            for w in ws:
                add_form(w, (c,), "")
        for quality, ws in QUALITIES.items():
            c = concept("quality", f"q.{quality}", quality.capitalize())
            for w in ws:
                add_form(w, (c,), "")
        written = dict(self.by_key)
        written_words = {" ".join(ws) for ws, _ in forms}
        for text, keys in COMBOS.items():
            add_form(text, tuple(written[k.replace(":", ".", 1)] for k in keys), "genre")
        plain.update(w for ws, _ in forms for w in ws)
        plain.update(FILLERS, COMPANY_WORDS)

        # People: anyone with a few credits or one well-known title.
        role_counts = np.zeros((0, len(ROLES)), dtype=np.int32)
        if len(raw["p"][0]):
            every, inverse = np.unique(np.frombuffer(raw["p"][0], dtype=np.int32), return_inverse=True)
            role_counts = np.zeros((len(every), len(ROLES)), dtype=np.int32)
            np.add.at(role_counts, (inverse, np.frombuffer(roles, dtype=np.uint8)), 1)
        del roles
        ids, nums, strength, things, starts, ends = links("p")
        source = members.source(nums, strength)
        if len(things):
            counts = ends - starts
            best_fame = np.maximum.reduceat(self.fame[nums], starts)
            known = (counts >= MIN_CREDITS) | (best_fame >= 4.5)
        else:
            counts = best_fame = known = np.zeros(0)
        # Names only for the people kept (most of the catalogue's half million aren't).
        if callable(people):
            people = people({int(p) for p in things[known.astype(bool)]})
        surnames: dict[str, list[tuple[float, int]]] = defaultdict(list)
        for k in np.flatnonzero(known).tolist():
            pid, a, b = int(things[k]), int(starts[k]), int(ends[k])
            person = people.get(pid)
            if not person or not person[0]:
                continue
            count = b - a
            prior = weight_of(nums[a:b])
            led = nums[a:b][strength[a:b] == LEAD]
            lead_prior = weight_of(led) if len(led) else 0.0
            acted, created, directed, wrote, novel, scored = role_counts[k].tolist()
            label = ("Creator" if created >= max(1, directed) and created * 2 >= acted else
                     "Director" if directed >= 2 and directed * 2 >= acted else
                     "Writer" if (wrote + novel) > acted and wrote + novel >= scored else
                     "Composer" if scored > acted else "Actor")
            c = concept("person", f"p{pid}", person[0], label, prior, count)
            members.set(c, source, a, b)
            ws = words(person[0])
            add_form(" ".join(ws), (c,), "person")
            if len(ws) >= 2:
                last = ws[-1] if ws[-1] not in SURNAME_SKIP else ws[-2]
                if len(last) >= 4 and last not in FILLERS:
                    surnames[last].append((lead_prior, c))
        # A surname alone ("nolan", "spielberg") is the one person it plainly means.
        for last, who in surnames.items():
            who.sort(reverse=True)
            if who[0][0] >= 4.8 and (len(who) == 1 or who[0][0] - who[1][0] >= 0.6):
                add_form(last, (who[0][1],), "surname")

        # Studios and channels, one per name without its company words.
        groups: dict[str, list[tuple[float, str, np.ndarray, np.ndarray]]] = defaultdict(list)
        for kind, table in (("s", names.get("companies", {})), ("n", names.get("networks", {}))):
            ids, nums, strength, things, starts, ends = links(kind)
            for cid, a, b in zip(things.tolist(), starts.tolist(), ends.tolist()):
                name = table.get(cid) or ""
                full = words(name)
                if not full or (b - a < 3 and float(self.fame[nums[a:b]].max()) < 4.5):
                    continue
                short = [w for w in full if w not in COMPANY_WORDS] or full
                groups[" ".join(short)].append((weight_of(nums[a:b]), name, nums[a:b], strength[a:b]))
        brand_of = {}  # studio alias -> brand word
        for alias in groups:
            ws = alias.split()
            for brand in BRANDS:
                bws = brand.split()
                if any(ws[k:k + len(bws)] == bws for k in range(len(ws))) or (
                        len(bws) == 1 and len(brand) >= 4 and ws and ws[0].startswith(brand)):
                    brand_of[alias] = brand
                    break
        brand_parts: dict[str, list] = defaultdict(list)

        def union(parts):
            nums_all = np.concatenate([p[2] for p in parts])
            str_all = np.concatenate([p[3] for p in parts])
            o = np.lexsort((str_all, nums_all))
            nums_all, str_all = nums_all[o], str_all[o]
            keep = np.ones(len(nums_all), dtype=bool)
            keep[1:] = nums_all[1:] != nums_all[:-1]
            return nums_all[keep], str_all[keep]

        for alias, parts in groups.items():
            parts.sort(key=lambda p: -p[0])
            if alias in brand_of:
                brand_parts[brand_of[alias]] += parts
            nums_all, str_all = union(parts)
            name = parts[0][1]
            c = concept("studio", "s." + alias.replace(" ", "-"), name, "Studio", weight_of(nums_all), len(nums_all))
            members.set(c, members.source(nums_all, str_all), 0, len(nums_all))
            if alias in BRANDS:
                continue  # the brand answers its own word
            add_form(alias, (c,), "studio")
            for _, full, _, _ in parts[:3]:
                if " ".join(words(full)) not in BRANDS:
                    add_form(full, (c,), "studio")
        for brand, parts in brand_parts.items():
            nums_all, str_all = union(parts)
            c = concept("studio", "s.brand-" + brand.replace(" ", "-"), BRANDS[brand], "Studio",
                        weight_of(nums_all), len(nums_all))
            members.set(c, members.source(nums_all, str_all), 0, len(nums_all))
            add_form(brand, (c,), "studio")
        for alias, target in STUDIO_ALIASES.items():
            c = self.by_key.get(target if target.startswith("s.") else "s.brand-" + target.replace(" ", "-"))
            if c is not None:
                add_form(alias, (c,), "studio")

        # Film series, and each title's own (the rest of it follows a title found by name).
        self.series_of = np.full(n, -1, dtype=np.int32)
        ids, nums, strength, things, starts, ends = links("f")
        source = members.source(nums, strength)
        table = names.get("collections", {})
        for fid, a, b in zip(things.tolist(), starts.tolist(), ends.tolist()):
            name = re.sub(r"\s*[-:]?\s*(?:the\s+)?(?:collection|film series|saga|trilogy)\s*$", "",
                          table.get(fid) or "", flags=re.I).strip()
            if not name or b - a < 2:
                continue
            c = concept("franchise", f"f{fid}", name, "Film series", weight_of(nums[a:b]), b - a)
            members.set(c, source, a, b)
            self.series_of[nums[a:b]] = c
            add_form(name, (c,), "franchise")
            ws = words(name)
            if len(ws) > 1 and ws[0] == "the":
                add_form(" ".join(ws[1:]), (c,), "franchise")

        # Catalogue keywords with enough titles to be a subject.
        ids, nums, strength, things, starts, ends = links("k")
        source = members.source(nums, strength)
        table = names.get("keywords", {})
        self.keyword_names = table
        for kid, a, b in zip(things.tolist(), starts.tolist(), ends.tolist()):
            name = (table.get(kid) or "").strip()
            if b - a < MIN_KEYWORD or not name or name in META_KEYWORDS or " ".join(words(name)) in written_words:
                continue
            c = concept("keyword", f"k{kid}", name[:1].upper() + name[1:], "Subject", weight_of(nums[a:b]), b - a)
            members.set(c, source, a, b)
            add_form(name, (c,), "keyword")

        self.members = members
        self.lexicon = Lexicon(forms)
        self.genre_masks = {}
        for key, (_, _, film, series, _) in GENRES.items():
            self.genre_masks[f"g.{key}"] = (
                sum(1 << GENRE_BIT[g] for g in film), sum(1 << GENRE_BIT[g] for g in series))
        self.built = time.time()

    # Reading ---------------------------------------------------------------

    def readings(self, tokens: list[str], typing: bool) -> list[Reading]:
        """Ways the words are things, best first (at most a few)."""
        n = len(tokens)
        if not n or n > MAX_TOKENS:
            return []
        spans: dict[int, list[tuple[int, int, str, float]]] = defaultdict(list)  # start -> (end, target, quality, typos)
        for s in range(n):
            for length in range(1, min(MAX_FORM, n - s) + 1):
                span = tuple(tokens[s:s + length])
                if all(t in FILLERS for t in span):
                    continue
                last = typing and s + length == n
                best: dict[int, float] = {}
                for f, typos in self.lexicon.match(span, last):
                    t = self.lexicon.target[f]
                    if typos < best.get(t, 99):
                        best[t] = typos
                for t, typos in best.items():
                    spans[s].append((s + length, t, self.form_quality[t], typos))
        # Partial readings: (score, concepts, years, year quality, typos, fillers)
        BEAM = 8

        def rank(state):  # equal readings ("tom h": hundreds of Toms): the better known first
            return -round(state[0], 6), -sum(self.concepts[c].prior for c, _ in state[1])

        states: list[list[tuple]] = [[] for _ in range(n + 1)]
        states[0] = [(0.0, (), None, "", 0.0, 0)]
        for i in range(n):
            if not states[i]:
                continue
            token = tokens[i]
            for score, concepts, years, yq, typos, fillers in states[i]:
                def push(j, add_concepts=(), new_years=None, new_yq=None, add_typos=0.0, filler=0, gain=0.0):
                    y = years
                    q = yq
                    if new_years is not None:
                        if years is None:
                            y, q = new_years, new_yq
                        else:  # two years: the span between them
                            y, q = (min(years[0], new_years[0]), max(years[1], new_years[1])), "range"
                    states[j].append((score + gain - WEIGHTS["typo"] * add_typos - 0.05 * filler,
                                      concepts + add_concepts, y, q, typos + add_typos, fillers + filler))
                if token in FILLERS:
                    push(i + 1, filler=1)
                if is_year(token):
                    push(i + 1, new_years=(int(token), int(token)), new_yq="year", gain=0.1)
                decade = decade_of(token)
                if decade:
                    push(i + 1, new_years=(decade, decade + 9), new_yq="decade", gain=0.5)
                if token in DECADE_PART and i + 1 < n and decade_of(tokens[i + 1]):
                    a, b = DECADE_PART[token]
                    d = decade_of(tokens[i + 1])
                    push(i + 2, new_years=(d + a, d + b), new_yq="range", gain=0.6)
                for end, t, quality, cost in spans.get(i, ()):
                    if quality == "surname" and cost and (cost != 1 or len(tokens[i]) < 7):
                        continue  # a surname alone: whole and exact, or one slip in a long one ("speilberg")
                    gain = (QUALITY.get(quality, 0.0) if quality else 0.5) + 0.02 * (end - i)
                    push(end, add_concepts=tuple((c, quality) for c in self.targets[t]), add_typos=cost, gain=gain)
            for j in range(i + 1, n + 1):
                if len(states[j]) > BEAM * 4:
                    states[j] = sorted(states[j], key=rank)[:BEAM]
        out, seen = [], set()
        fewest = min((s[4] for s in states[n]), default=0.0)
        for score, concepts, years, yq, typos, fillers in sorted(states[n], key=rank):
            if not concepts and years is None or typos > fewest + 0.6:
                continue
            uniq = tuple(dict.fromkeys(concepts))
            kinds = {self.concepts[c].kind for c, _ in uniq}
            if not (kinds - {"kind", "quality"}) and years is None:
                if "quality" not in kinds or "kind" not in kinds:
                    continue  # "movies" alone isn't a section; "best movies" is
            sig = (tuple(sorted(c for c, _ in uniq)), years)
            if sig in seen:
                continue
            seen.add(sig)
            out.append(Reading(list(uniq), years, yq, typos, fillers))
            if len(out) >= 8:
                break
        return out

    # Sections --------------------------------------------------------------

    def constraints(self, reading: Reading, exclude_year: Optional[int] = None) -> dict:
        found = {"entities": [], "genres": [], "languages": [], "countries": [], "kind": None, "quality": [],
                 "years": reading.years, "exclude": exclude_year, "year_quality": reading.year_quality}
        kinds = set()
        for c, _ in reading.concepts:
            concept = self.concepts[c]
            if concept.kind in ("person", "studio", "franchise", "keyword"):
                found["entities"].append(c)
            elif concept.kind == "genre":
                found["genres"].append(c)
            elif concept.kind == "language":
                found["languages"].append(c)
            elif concept.kind == "country":
                found["countries"].append(c)
            elif concept.kind == "kind":
                kinds.add(concept.key[2:])
            elif concept.kind == "quality":
                found["quality"].append(concept.key[2:])
        found["kind"] = kinds.pop() if len(kinds) == 1 else None
        return found

    def key_of(self, cons: dict) -> str:
        parts = [self.concepts[c].key for c in cons["entities"] + cons["genres"] + cons["languages"] + cons["countries"]]
        if cons["kind"]:
            parts.append(f"t.{cons['kind']}")
        parts += [f"q.{q}" for q in cons["quality"]]
        if cons["years"]:
            lo, hi = cons["years"]
            parts.append(f"y{lo}" if lo == hi else f"y{lo}-{hi}")
        if cons["exclude"]:
            parts.append(f"x{cons['exclude']}")
        return "+".join(parts)

    def parse_key(self, key: str) -> Optional[dict]:
        """A section's key back into what it asks for (a section's own page)."""
        cons = {"entities": [], "genres": [], "languages": [], "countries": [], "kind": None, "quality": [],
                "years": None, "exclude": None, "year_quality": ""}
        for part in key.split("+"):
            if not part:
                continue
            if part.startswith("t."):
                cons["kind"] = part[2:] if part[2:] in ("movie", "tv") else None
            elif part.startswith("q."):
                cons["quality"].append(part[2:])
            elif re.fullmatch(r"y\d{4}(-\d{4})?", part):
                lo, _, hi = part[1:].partition("-")
                cons["years"] = (int(lo), int(hi or lo))
                cons["year_quality"] = "year" if not hi else "decade"
            elif re.fullmatch(r"x\d{4}", part):
                cons["exclude"] = int(part[1:])
            elif part in self.by_key:
                c = self.by_key[part]
                kind = self.concepts[c].kind
                bucket = {"genre": "genres", "language": "languages", "country": "countries"}.get(kind, "entities")
                cons[bucket].append(c)
            else:
                return None
        return cons

    def members_of(self, cons: dict) -> tuple[np.ndarray, np.ndarray]:
        """Title numbers with everything a section asks for (best known
        first), and how much each belongs to it (in fame units)."""
        belong = None
        nums = None
        for c in cons["entities"]:
            m, strength = self.members[c]
            value = np.where(strength == LEAD, WEIGHTS["lead"], np.where(strength == SUPPORT, WEIGHTS["support"], 0.0))
            if self.concepts[c].kind == "studio":
                value = np.where(strength == LEAD, WEIGHTS["main_studio"], 0.0)
            elif self.concepts[c].kind == "keyword":
                value = np.where(strength == LEAD, WEIGHTS["main_keyword"], 0.0)
            elif self.concepts[c].kind == "franchise":
                value = np.zeros(len(m))
            if nums is None:
                nums, belong = m.astype(np.int64), value
            else:
                common, a, b = np.intersect1d(nums, m, assume_unique=True, return_indices=True)
                nums, belong = common, belong[a] + value[b]
        if nums is None:
            mask = self.has.copy()
        else:
            mask = None
        conditions = []
        for c in cons["genres"]:
            film, series = self.genre_masks[self.concepts[c].key]
            conditions.append(lambda idx, film=film, series=series: np.where(
                self.kinds[idx] == 1, (self.gmask[idx] & series) != 0, (self.gmask[idx] & film) != 0))
        if cons["languages"]:
            codes = [self.concepts[c].key[2:] for c in cons["languages"]]
            if "foreign" in codes:
                english = self.lang_id.get("en", -1)
                conditions.append(lambda idx, english=english: (self.lang[idx] != english) & (self.lang[idx] != 0))
            ids = [self.lang_id[c] for c in codes if c in self.lang_id]
            if ids or "foreign" not in codes:
                conditions.append(lambda idx, ids=ids: np.isin(self.lang[idx], ids))
        if cons["countries"]:
            bits = 0
            for c in cons["countries"]:
                bits |= 1 << list(COUNTRIES).index(self.concepts[c].key[2:])
            conditions.append(lambda idx, bits=bits: (self.cmask[idx] & bits) != 0)
        if cons["kind"]:
            want = 1 if cons["kind"] == "tv" else 0
            conditions.append(lambda idx, want=want: self.kinds[idx] == want)
        this_year = date.today().year
        if cons["years"]:
            lo, hi = cons["years"]
            conditions.append(lambda idx, lo=lo, hi=hi: (self.years[idx] >= lo) & (self.years[idx] <= hi))
        if cons["exclude"]:
            conditions.append(lambda idx, x=cons["exclude"]: self.years[idx] != x)
        if "new" in cons["quality"]:
            conditions.append(lambda idx: (self.years[idx] >= this_year - 1) & (self.years[idx] <= this_year))
        if "classic" in cons["quality"]:
            conditions.append(lambda idx: (self.years[idx] > 0) & (self.years[idx] <= this_year - 30))
        if nums is None:
            idx = np.flatnonzero(mask)
            for cond in conditions:
                idx = idx[cond(idx)]
            nums, belong = idx, np.zeros(len(idx))
        else:
            for cond in conditions:
                keep = cond(nums)
                nums, belong = nums[keep], belong[keep]
        if cons["genres"] and len(nums):
            bits = set()
            for c in cons["genres"]:
                film, series = self.genre_masks[self.concepts[c].key]
                bits |= {b for b in range(32) if (film | series) >> b & 1}
            first = self.gfirst[nums]
            belong = belong + np.isin(first, list(bits)) * WEIGHTS["main_genre"]
        return nums, belong

    def base_scores(self, cons: dict, nums: np.ndarray, belong: np.ndarray) -> np.ndarray:
        score = self.fame[nums] + belong
        if "best" in cons["quality"] or "classic" in cons["quality"]:
            v = self.votes[nums].astype(np.float64)
            r = self.rating[nums].astype(np.float64)
            bayes = (v * r + 300 * 6.4) / (v + 300)
            score = score + WEIGHTS["best"] * 3 * (bayes - 6.5)
        if "popular" in cons["quality"]:
            score = score + 0.5 * self.fame[nums]
        return score

    def name_of(self, cons: dict) -> tuple[str, str]:
        """A section's name and what kind of thing it is: "Studio Ghibli" ·
        "Studio", "80s sci-fi", "War films", "Tom Hanks · Comedies"."""
        entities = [self.concepts[c] for c in cons["entities"]]
        genres = [GENRES[self.concepts[c].key[2:]] for c in cons["genres"]]
        languages = [self.concepts[c].name for c in cons["languages"] + cons["countries"]]
        kind = cons["kind"]
        quality = [q for q in cons["quality"]]
        era = ""
        suffix = ""
        if cons["years"]:
            lo, hi = cons["years"]
            if lo == hi:
                suffix = f"from {lo}"
            else:
                era = era_name(lo, hi)
                if not era[0].isdigit() and not era.startswith(("early", "mid", "late")):
                    era = ""
                    suffix = f"from {lo}–{hi}"
        words_ = []
        words_ += [q.capitalize() if q != "best" else "Best" for q in quality if q in ("best", "new", "classic", "popular")]
        if era:
            words_.append(era)
        words_ += languages
        noun = ""
        if genres:
            if kind:
                words_ += [g[0].lower() for g in genres]
                noun = "films" if kind == "movie" else "series"
            else:
                words_ += [g[0].lower() for g in genres[:-1]]
                noun = genres[-1][1].lower()
        elif kind:
            noun = "films" if kind == "movie" else "series"
        elif languages or era or quality:
            noun = "films and series"
        if noun:
            words_.append(noun)
        if suffix:
            words_.append(suffix)
        rest = " ".join(words_).strip()
        rest = rest[:1].upper() + rest[1:] if rest else ""
        own = SET_NAMES.get(tuple(sorted(self.concepts[c].key for c in cons["genres"] + cons["languages"]))
                            + ((f"t.{kind}",) if kind else ()))
        if own and not (era or quality or suffix):
            rest = own
        if entities and all(e.kind == "keyword" for e in entities) and rest:
            head = " ".join(e.name for e in entities)
            return f"{head} {rest[:1].lower()}{rest[1:]}", ""
        if entities:
            head = " · ".join(e.name for e in entities)
            name = f"{head} · {rest}" if rest else head
            label = entities[0].label if len(entities) == 1 and not rest else ""
            return name, label
        return rest or "Titles", ""

    def section(self, cons: dict, personal: Optional[Personal], limit: int = SHOWN, sort: str = "") -> Optional[dict]:
        nums, belong = self.members_of(cons)
        if not len(nums):
            return None
        # Popular is the section's own order: how well known, and how much it's theirs.
        base = self.base_scores(cons, nums, belong)
        if sort == "rating":
            v = self.votes[nums].astype(np.float64)
            base = (v * self.rating[nums] + 300 * 6.4) / (v + 300)
        elif sort == "newest":
            base = self.years[nums].astype(np.float64) + self.fame[nums] / 100
        top = np.argsort(-base)[: max(3, limit)]
        strength = float(base[np.argsort(-base)[:3]].mean()) if len(base) else 0.0
        if sort in ("popular", "rating", "newest") or personal is None or not personal.built:
            chosen = top[:limit]
        else:
            # Personal fit reorders the best of the section (enough below the
            # top that it can lift a title), never adds a title from outside.
            pool = np.argsort(-base)[: max(limit * 25, 200)]
            lift = np.array([self.personal_fit(int(nums[k]), personal, section=True) for k in pool])
            # With a taste to go on, fame counts a little less among titles that all fit.
            damp = 1.0 - (1.0 - WEIGHTS["section_fame"]) * min(1.0, personal.weight)
            order = np.argsort(-(base[pool] - (1.0 - damp) * self.fame[nums[pool]] + lift))
            chosen = pool[order][:limit]
        name, label = self.name_of(cons)
        return {
            "key": self.key_of(cons),
            "name": name,
            "label": label,
            "numbers": [int(nums[k]) for k in chosen],
            "total": int(len(nums)),
            "strength": strength,
        }

    def sections(self, tokens: list[str], typing: bool, personal: Optional[Personal] = None,
                 limit: int = SHOWN) -> list[list[dict]]:
        """The query's readings as sections, strongest first. Each comes as a
        group: an exact year is followed by the rest of its decade."""
        out = []
        seen = set()
        for reading in self.readings(tokens, typing)[:6]:
            cons = self.constraints(reading)
            key = self.key_of(cons)
            if key in seen:
                continue
            seen.add(key)
            found = self.section(cons, personal, limit)
            wider = None
            if reading.years and reading.years[0] == reading.years[1]:
                year = reading.years[0]
                decade = (year - year % 10, year - year % 10 + 9)
                more = dict(cons, years=decade, exclude=year, year_quality="decade")
                wider = self.section(more, personal, limit)
                if wider:
                    name = self.name_of(dict(more, exclude=None))[0]
                    wider["name"] = f"More {name[:1].lower()}{name[1:]}" if found else name
                    seen.add(wider["key"])
            group = [s for s in (found, wider) if s]
            if not group:
                continue
            score = group[0]["strength"] + WEIGHTS["reading"] * reading.quality - WEIGHTS["typo"] * reading.typos
            for s in group:
                s["score"], s["typos"] = score, reading.typos
            out.append(group)
        out.sort(key=lambda group: -group[0]["score"])
        return out

    # Personal --------------------------------------------------------------

    def values(self, i: int) -> tuple[list, list, list]:
        """A title's genres, keywords and makers, for taste."""
        genres = [g for g, b in GENRE_BIT.items() if int(self.gmask[i]) >> b & 1]
        w = int(self._where[i])
        if w < 0:
            return genres, [], []
        kw, kwo = self._kw
        pp, ppo = self._pp
        return genres, kw[kwo[w]:kwo[w + 1]].tolist(), pp[ppo[w]:ppo[w + 1]].tolist()

    def personal_fit(self, i: int, p: Personal, section: bool) -> float:
        """How much one person's taste and history lift a title (fame units)."""
        lift = WEIGHTS["history"] * p.history.get(i, 0.0)
        if section and i in p.seen:
            lift -= 0.3 * WEIGHTS["history"]
        if p.weight <= 0:
            return lift
        genres, keywords, people = self.values(i)
        year = int(self.years[i])
        # Titles in one section share their genres, so how many of a title's
        # genres they like tells them apart better than its best one.
        genre_fit = sum(p.genres.get(g, 0.0) for g in genres) / len(genres) if genres else 0.0
        fit = (0.26 * genre_fit + 0.30 * _best_two(keywords, p.keywords)
               + 0.20 * _best_two(people, p.people)
               + 0.06 * p.decades.get(year - year % 10, 0.0)
               + 0.13 * p.languages.get(self.languages[int(self.lang[i])], 0.0)
               + 0.05 * p.kinds.get("tv" if self.kinds[i] else "movie", 0.0))
        avoid = (0.5 * _best_two(genres, p.avoid_genres) + 0.35 * _best_two(keywords, p.avoid_keywords)
                 + 0.35 * _best_two(people, p.avoid_people))
        weight = WEIGHTS["personal"] if section else WEIGHTS["personal_titles"]
        if p.family >= 0.3:
            # A household that watches children's titles: theirs first, grown-up genres after.
            mask = int(self.gmask[i])
            fit += 0.3 * p.family * (bool(mask & FAMILY_BITS) - bool(mask & GROWN_UP_BITS))
        lift += weight * p.weight * (fit - 0.4 * avoid)
        if section and p.never and int(self.gmask[i]) & p.never:
            lift -= WEIGHTS["limit"]
        return lift


# ─── For one person ──────────────────────────────────────────────────────

HISTORY = {"watching": 1.0, "sampled": 0.8, "wanted": 0.6, "liked": 0.6, "requested": 0.6, "followed": 0.6,
           "abandoned": -0.3, "dismissed": -1.0, "disliked": -1.0}
IN_SPARROW = 0.4
CONFIDENCE = {"low": 0.4, "medium": 0.7, "high": 1.0}


def build_personal(concepts: ConceptIndex, facts, signals: list, stated: Optional[dict] = None,
                   library: Iterable[str] = (), now: Optional[float] = None) -> Personal:
    """A person's taste (as For you measures it) and history, in the index's
    terms: catalogue ids and title numbers."""
    from . import taste as T

    now = now or time.time()
    index = concepts.index
    p = Personal(built=now)
    for s in signals:
        i = index.number(s.media_type, s.tmdb_id)
        if i is None:
            continue
        if s.kind in ("finished", "seen"):
            p.seen.add(i)
        value = HISTORY.get(s.kind)
        if value is None:
            continue
        held = p.history.get(i)
        if held is None:
            p.history[i] = value
        elif value < 0 or held < 0:
            p.history[i] = min(held, value)  # turned down stays turned down
        else:
            p.history[i] = max(held, value)
    for key in library:
        kind, _, tmdb_id = key.partition(":")
        i = index.number(kind, int(tmdb_id)) if tmdb_id.isdigit() else None
        if i is not None and p.history.get(i, 0.0) >= 0:
            p.history[i] = max(p.history.get(i, 0.0), IN_SPARROW)
    weights = T.weights(signals, now)
    keys = [k for k in sorted(weights, key=lambda k: -abs(weights[k]))[:80]]
    rows = facts.some([(k.split(":")[0], int(k.split(":")[1])) for k in keys])
    if not rows:
        return p
    import json

    decoded = {key: (json.loads(r["genres"]), json.loads(r["keywords"]), json.loads(r["cast_ids"]),
                     json.loads(r["crew"])) for key, r in rows.items()}
    keyword_names = facts.lookup("keywords", {k for _, kw, _, _ in decoded.values() for k in kw})
    people_names = facts.lookup("people", {pid for _, _, cast, crew in decoded.values()
                                           for pid, _ in [*cast, *crew]})
    titles: dict[str, T.Title] = {}
    keyword_id, person_id = {}, {}
    for (kind, tmdb_id), (genres, kw, cast, crew) in decoded.items():
        i = index.number(kind, tmdb_id)
        if i is None:
            continue
        r = rows[(kind, tmdb_id)]
        year = int(index.years[i])
        makers = [pid for pid, role in crew if role == ("c" if kind == "tv" else "d")]
        for pid in [*makers, *[pid for pid, _ in cast]]:
            if pid in people_names:
                person_id.setdefault(people_names[pid], pid)
        for k in kw:
            if k in keyword_names:
                keyword_id.setdefault(keyword_names[k], k)
        titles[f"{kind}:{tmdb_id}"] = T.Title(
            media_type=kind, tmdb_id=tmdb_id, title=index.names[i], year=str(year) if year else "",
            genres=[TMDB_GENRES[g] for g in genres if g in TMDB_GENRES],
            keywords=[keyword_names[k] for k in kw if k in keyword_names],
            cast=[people_names[pid] for pid, _ in cast if pid in people_names],
            directors=[people_names[pid] for pid in makers if pid in people_names],
            language=r["language"], rating=float(index.ratings[i]), votes=int(index.votes[i]),
            collection_id=int(r["collection"] or 0))
    if not any(w > 0 for k, w in weights.items() if k in titles):
        return p
    taste = T.apply_stated(T.build_taste(signals, titles, now), stated)
    by_name = {}
    for gid, name in TMDB_GENRES.items():
        by_name.setdefault(name, []).append(gid)

    def genres_of(values: dict) -> dict:
        return {gid: w for name, w in values.items() for gid in by_name.get(name, ())}

    p.genres = genres_of(taste.facets.get("genres", {}))
    p.keywords = {keyword_id[n]: w for n, w in taste.facets.get("keywords", {}).items() if n in keyword_id}
    p.people = {person_id[n]: w for n, w in taste.facets.get("people", {}).items() if n in person_id}
    p.decades = {int(d[:4]): w for d, w in taste.facets.get("decade", {}).items() if d[:4].isdigit()}
    p.languages = dict(taste.facets.get("language", {}))
    p.kinds = dict(taste.facets.get("kind", {}))
    p.avoid_genres = genres_of(taste.avoid.get("genres", {}))
    p.avoid_keywords = {keyword_id[n]: w for n, w in taste.avoid.get("keywords", {}).items() if n in keyword_id}
    p.avoid_people = {person_id[n]: w for n, w in taste.avoid.get("people", {}).items() if n in person_id}
    for name in taste.never:
        for gid in by_name.get(name, ()):
            p.never |= 1 << GENRE_BIT[gid]
    p.weight = CONFIDENCE.get(taste.confidence, 0.4)
    p.family = taste.kids_share
    return p


class PersonalSource:
    """Each person's ``Personal``, made from For you's record of what they
    did and said, and kept a few minutes (and until the index is rebuilt)."""

    TTL = 300

    def __init__(self, search, recommendations):
        self.search = search
        self.recs = recommendations
        # (A weak reference: an old index isn't kept alive for a cached person.)
        self.cache: dict[str, tuple[weakref.ref, Personal]] = {}

    def __call__(self, user: dict) -> Optional[Personal]:
        concepts = self.search.concepts
        if concepts is None or not user or not user.get("id"):
            return None
        hit = self.cache.get(user["id"])
        if hit and hit[0]() is concepts and time.time() - hit[1].built < self.TTL:
            return hit[1]
        made = build_personal(concepts, self.search.facts, self.recs.signals(user),
                              self.recs.row(user["id"]).get("stated"), self.recs.household(user))
        if len(self.cache) > 256:
            self.cache.clear()
        self.cache[user["id"]] = (weakref.ref(concepts), made)
        return made

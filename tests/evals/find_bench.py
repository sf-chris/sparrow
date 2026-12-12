"""Find's benchmark: typed queries and what must come first, run against a
copy of the title index and its facts. No model call, no catalogue call.

    python -m tests.evals.find_bench --data <dir with titles.sqlite3 and title_facts.sqlite3>
    python -m tests.evals.find_bench --data … --tune 200   # search the weights

Each case in ``find-queries.json`` names the first block Find should show
and titles that must (or must not) be near the top of a block; some run as
one of the synthetic viewers there, to check that ranking for a person moves
titles within a section and never breaks what was typed. ``--tune`` tries
random weights around the current ones on two thirds of the cases, keeps the
set that passes most, and reports it on the other third: a set that does
much worse there was fitted to the cases, not to search.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
from pathlib import Path

from backend.agents import taste as T
from backend.agents import title_concepts as C
from backend.agents.title_index import TitleSearch, plain, words

CASES = Path(__file__).with_name("find-queries.json")


def load(data: Path) -> TitleSearch:
    search = TitleSearch(data, lambda: "")
    search.rebuild()
    if search.concepts is None:
        sys.exit(f"No title facts in {data}")
    return search


def viewers(search: TitleSearch, spec: dict, now: float) -> dict:
    """Each viewer's Personal, from titles named by name and year."""
    index = search.index
    by_name: dict[tuple, int] = {}
    for i in range(index.size):
        key = (index.names[i], int(index.years[i]), "tv" if index.kinds[i] else "movie")
        by_name.setdefault(key, i)
    out = {}
    for name, kinds in spec.items():
        signals = []
        for kind, titles in kinds.items():
            for n, (media, title, year) in enumerate(titles):
                i = by_name.get((" ".join(plain(title).split()), int(year), media))
                if i is None:
                    print(f"  viewer {name}: no {title} ({year})", file=sys.stderr)
                    continue
                signals.append(T.Signal(media, index.ids[i], kind, now - 86400 * (n + 1)))
        out[name] = C.build_personal(search.concepts, search.facts, signals)
    return out


def blocks(answer: dict) -> list[tuple[str, list[str]]]:
    def label(card):
        return f"{card['title']} ({card['year']})" if card.get("year") else card["title"]

    found = [(s["name"], [label(c) for c in s["titles"]]) for s in answer["sections"]]
    if answer["titles"]:
        found.insert(min(answer["titles_at"], len(found)), ("Titles", [label(c) for c in answer["titles"]]))
    return found


def same(shown: str, wanted: str) -> bool:
    """ "Dune (2021)" matches only that year; "Dune" any."""
    title, _, year = shown.rpartition(" (")
    want_title, _, want_year = wanted.rpartition(" (") if wanted.endswith(")") else (wanted, "", "")
    if not want_title:
        want_title = wanted
    return plain(title) == plain(want_title) and (not want_year or want_year.rstrip(")") == year.rstrip(")"))


def check(case: dict, found: list[tuple[str, list[str]]]) -> list[str]:
    """What the case asked for that didn't happen."""
    wrong = []
    names = [name for name, _ in found]

    def block(name):
        if name == "first":
            return found[0][1] if found else []
        if name == "any":
            return None
        for n, titles in found:
            if n.lower() == name.lower():
                return titles
        return []

    if "first" in case:
        if not found or found[0][0].lower() != case["first"].lower():
            wrong.append(f"first is {found[0][0] if found else 'nothing'!r}, wanted {case['first']!r}")
    for name, title, n in case.get("has", []):
        titles = block(name)
        pool = [t for _, ts in found for t in ts[:n]] if titles is None else titles[:n]
        if not any(same(t, title) for t in pool):
            wrong.append(f"{title} not in top {n} of {name}")
    for name, title, n in case.get("not", []):
        titles = block(name)
        pool = [t for _, ts in found for t in ts[:n]] if titles is None else titles[:n]
        if any(same(t, title) for t in pool):
            wrong.append(f"{title} in top {n} of {name}")
    for name in case.get("no_block", []):
        if name in names:
            wrong.append(f"block {name} shown")
    return wrong


def run(search: TitleSearch, cases: list[dict], people: dict, verbose: bool = False) -> tuple[int, list]:
    passed, failures = 0, []
    search.concepts.lexicon._cache.clear()
    for case in cases:
        person = people.get(case.get("viewer", ""))
        search.personal = (lambda user, p=person: p) if person else None
        answer = search.search(case["q"], {"id": case.get("viewer", "x")} if person else None)
        found = blocks(answer)
        wrong = check(case, found)
        if wrong:
            failures.append((case, wrong, found))
        else:
            passed += 1
    search.personal = None
    if verbose:
        for case, wrong, found in failures:
            who = f" [{case['viewer']}]" if case.get("viewer") else ""
            print(f"✗ {case['q']!r}{who}: " + "; ".join(wrong))
            for name, titles in found[:3]:
                print(f"     {name}: " + ", ".join(titles[:6]))
    return passed, failures


def split(case: dict) -> str:
    digest = hashlib.sha256((case["q"] + case.get("viewer", "")).encode()).digest()[0]
    return "holdout" if digest % 3 == 0 else "train"


# What --tune may change, and the range it tries.
SPACE = {
    ("W", "typo"): (0.8, 2.5), ("W", "lead"): (0.3, 1.8), ("W", "support"): (0.1, 1.0),
    ("W", "main_genre"): (0.0, 1.2), ("W", "main_studio"): (0.0, 0.8), ("W", "main_keyword"): (0.0, 1.2), ("W", "best"): (0.3, 1.5),
    ("W", "reading"): (0.3, 2.5), ("W", "titles_dropped"): (0.5, 3.0), ("W", "gap"): (1.0, 4.0),
    ("W", "personal"): (0.5, 6.0), ("W", "section_fame"): (0.5, 1.0), ("W", "personal_titles"): (0.1, 1.5), ("W", "history"): (0.3, 2.0),
    ("W", "limit"): (0.3, 2.0),
    ("Q", "person"): (0.6, 1.4), ("Q", "surname"): (0.2, 1.0), ("Q", "studio"): (0.6, 1.4),
    ("Q", "franchise"): (0.4, 1.4), ("Q", "keyword"): (0.1, 1.0), ("Q", "genre"): (0.3, 1.2),
    ("Q", "language"): (0.3, 1.0), ("Q", "decade"): (0.2, 1.0), ("Q", "year"): (-0.5, 0.6),
}


def get(key):
    table = C.WEIGHTS if key[0] == "W" else C.QUALITY
    return table[key[1]]


def put(key, value):
    table = C.WEIGHTS if key[0] == "W" else C.QUALITY
    table[key[1]] = value


def tune(search: TitleSearch, cases: list[dict], people: dict, trials: int, seed: int = 7):
    train = [c for c in cases if split(c) == "train"]
    hold = [c for c in cases if split(c) == "holdout"]
    rng = random.Random(seed)
    start = {k: get(k) for k in SPACE}
    best = dict(start)
    best_score, _ = run(search, train, people)
    hold_start, _ = run(search, hold, people)
    print(f"start: train {best_score}/{len(train)}, holdout {hold_start}/{len(hold)}")
    for trial in range(trials):
        candidate = dict(best)
        # Move a few weights at a time, nearer the current best as it goes on.
        for key in rng.sample(list(SPACE), k=rng.randint(1, 4)):
            lo, hi = SPACE[key]
            spread = (hi - lo) * (0.5 if trial < trials // 2 else 0.2)
            candidate[key] = round(min(hi, max(lo, candidate[key] + rng.uniform(-spread, spread))), 2)
        for k, v in candidate.items():
            put(k, v)
        score, _ = run(search, train, people)
        if score > best_score or (score == best_score and sum(abs(candidate[k] - start[k]) for k in SPACE)
                                  < sum(abs(best[k] - start[k]) for k in SPACE)):
            best, best_score = candidate, score
            print(f"  trial {trial}: train {score}/{len(train)}")
    for k, v in best.items():
        put(k, v)
    hold_score, _ = run(search, hold, people)
    print(f"best: train {best_score}/{len(train)}, holdout {hold_score}/{len(hold)} (was {hold_start})")
    print(json.dumps({f"{k[0]}.{k[1]}": v for k, v in best.items() if v != start[k]}, indent=1))
    return best


FIXTURE_QUERIES = [
    "studio ghibli", "tom hanks", "meg ryan tom hanks", "war movies", "1980 sci fi", "80s sci fi", "nolan",
    "spielberg", "alien", "1917", "korean thriller", "elf", "danny elfman", "disney", "pixar", "zombie movies",
    "time travel", "the office", "anime", "best war films", "heat", "dune", "hbo", "christmas",
]


def fixture(search: TitleSearch, spec: dict, path: Path):
    """A slice of the real catalogue for the unit tests: every title these
    queries show (and their sections' first forty), with their facts and names."""
    from backend.agents import title_concepts as concepts_module

    keys = set()
    concepts = search.concepts
    shown = concepts_module.SHOWN
    concepts_module.SHOWN = 24
    try:
        for q in FIXTURE_QUERIES:
            answer = search.search(q)
            keys |= {(c["media_type"], c["tmdb_id"]) for c in answer["titles"]}
            for group in concepts.sections(words(q), False, None, limit=24):
                for s in group:
                    keys |= {search.index.key(i) for i in s["numbers"]}
    finally:
        concepts_module.SHOWN = shown
    index = search.index
    by_name = {(index.names[i], int(index.years[i])): i for i in range(index.size)}
    for kinds in spec["viewers"].values():
        for titles in kinds.values():
            for media, title, year in titles:
                i = by_name.get((" ".join(plain(title).split()), int(year)))
                if i is not None:
                    keys.add(index.key(i))
    keys = sorted(keys)
    with search._connect() as db:
        titles = [list(r) for r in db.execute("SELECT media_type, tmdb_id, title, original_title, year, popularity, "
                                               "votes, rating, poster_path FROM titles")
                  if (r[0], r[1]) in set(keys)]
    import json as _json

    rows = {}
    for key, r in search.facts.some(keys).items():
        row = {k: r[k] for k in r.keys() if k != "fetched"}
        # Small enough to keep in the repository: the top of each list.
        row["cast_ids"] = _json.dumps(_json.loads(row["cast_ids"])[:6])
        row["keywords"] = _json.dumps(_json.loads(row["keywords"])[:12])
        row["crew"] = _json.dumps([c for c in _json.loads(row["crew"]) if c[1] in ("d", "c", "n")][:4])
        rows[key] = row
    facts = list(rows.values())

    people = {pid for r in rows.values() for pid, _ in [*_json.loads(r["cast_ids"]), *_json.loads(r["crew"])]}
    with search.facts._connect() as db:
        people_rows = {}
        ids = sorted(people)
        for start in range(0, len(ids), 500):
            part = ids[start:start + 500]
            for r in db.execute(f"SELECT * FROM people WHERE id IN ({','.join('?' * len(part))})", part):
                people_rows[r["id"]] = [r["name"], round(r["popularity"], 2), r["department"]]
    names = {}
    for table, column in (("companies", "companies"), ("networks", "networks"), ("keywords", "keywords")):
        names[table] = search.facts.lookup(table, {i for r in rows.values() for i in _json.loads(r[column])})
    names["collections"] = search.facts.lookup("collections", {r["collection"] for r in rows.values() if r["collection"]})
    path.write_text(_json.dumps({"titles": titles, "facts": facts, "people": people_rows, **names},
                                ensure_ascii=False, separators=(",", ":")))
    print(f"fixture: {len(titles)} titles, {len(facts)} with facts, {len(people_rows)} people → {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--tune", type=int, default=0)
    parser.add_argument("--only", default="", help="run cases whose query contains this")
    parser.add_argument("--fixture", type=Path, help="write the unit tests' slice of the catalogue here")
    args = parser.parse_args()
    spec = json.loads(CASES.read_text())
    began = time.time()
    search = load(args.data)
    print(f"index: {search.index.size} titles, facts for {search.concepts.facts_count}, "
          f"{len(search.concepts.concepts)} things, built in {time.time() - began:.1f}s")
    if args.fixture:
        fixture(search, spec, args.fixture)
        return
    people = viewers(search, spec["viewers"], time.time())
    cases = [c for c in spec["cases"] if args.only in c["q"]]
    if args.tune:
        tune(search, cases, people, args.tune)
    began = time.time()
    passed, failures = run(search, cases, people, verbose=True)
    took = (time.time() - began) / max(1, len(cases)) * 1000
    print(f"\n{passed}/{len(cases)} passed ({took:.0f} ms a query)")


if __name__ == "__main__":
    main()

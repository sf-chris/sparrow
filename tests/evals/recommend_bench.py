"""For you evaluation: synthetic viewers, real catalogue, real models.

Each persona in ``recommend-personas.json`` is a watch history (finished,
watching, requested, followed, disliked). For every variant the persona gets
a fresh household; its history becomes signals; Sparrow's Recommendations
runs exactly as it does live (taste, candidates, scoring, and for agent
variants the Recommender in the real runtime). A judge model then rates each
set against the persona's written description, which the recommender never
sees.

    # catalogue answers are cached in --out, so reruns cost no TMDB requests
    TMDB_API_KEY=... ZAI_API_KEY=... .venv/bin/python tests/evals/recommend_bench.py \\
        --variants scored,flash,smart --out data/recommend-bench/run-1

    --config PATH   read the TMDB (and Z.ai) key from a Sparrow config.json instead
    --personas a,b  only these persona ids
    --judge MODEL   the rating model (default glm-5.3, effort high)
    --max-dollars   stop scheduling paid runs past this (default 3)

Variants: scored (no model), flash (glm-5.3-flash agent), smart (glm-5.3
agent), model=<id>[@effort], or llm: the model alone, one call with the
history and no catalogue (titles it names are looked up afterwards; ones
that don't exist or were watched are dropped). Writes results.json and
report.md. Keys are never written.

The judge rates the top picks one by one, then (in a second call) the shelves
under them: each shelf's fit and whether its titles belong under its name,
the titles on it that are wrong for the person, and whether the shelves
together reach past more of the same (breadth) and would show them good
things they haven't found (discovery). A third call rates the first theme
page the same way, its rows as shelves.

Every variant runs with title profiles: the Cataloguer writes them with the
real cheap model into the shared catalogue store beside --out, so a title
is profiled once across personas and runs. Each persona's ``expect`` block
is checked by code (moods, mix, languages, countries, genres, era, ratings,
row names, a row past their usual, theme pages), with checks every run must
pass: nothing they know is offered, each title once on the page, the page
and a theme page read in under 100 ms.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents import shelves as S  # noqa: E402
from backend.agents import taste as T  # noqa: E402
from backend.agents import title_profiles as P  # noqa: E402
from backend.agents.recommendations import Catalog, Recommendations, key_of  # noqa: E402

PERSONAS = Path(__file__).with_name("recommend-personas.json")
JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "picks": {"type": "array", "items": {"type": "object", "properties": {
            "n": {"type": "integer"}, "title": {"type": "string"}, "fit": {"type": "integer"},
            "obvious": {"type": "boolean"}, "note": {"type": "string"}}, "required": ["n", "title", "fit", "obvious"]}},
        "diversity": {"type": "integer"},
        "novelty": {"type": "integer"},
        "reasons": {"type": "integer"},
        "persona": {"type": "integer"},
        "summary": {"type": "string"},
    },
    "required": ["picks", "diversity", "novelty", "reasons", "persona", "summary"],
}
JUDGE_SYSTEM = (
    "You are a demanding film and TV critic rating a recommendation set for one viewer. You get the viewer's "
    "description and history (ground truth about their taste) and a set of recommended titles with the reason "
    "shown for each. Rate honestly; most sets have weak picks.\n"
    "Rate every numbered pick once, in order, giving its number (n) and title. For each pick: fit 1-5 (5 = this person would very likely love it; 3 = plausible but generic; 1 = wrong for "
    "them, e.g. a children's film for a horror fan, or something they said they dislike), and obvious = true if "
    "they have almost certainly seen or heard of it already given their history (a direct sequel, the most famous "
    "title in their favourite genre). Note: one short phrase.\n"
    "Set scores 1-5: diversity (varied within their taste, not ten of the same), novelty (would introduce them to "
    "things they haven't found), reasons (specific and accurate, not generic), persona (how accurately the "
    "persona sentence describes them; 1 if missing). Summary: one or two sentences on the set's strengths and "
    "worst misses. Answer as JSON."
)


SHELF_SCHEMA = {
    "type": "object",
    "properties": {
        "shelves": {"type": "array", "items": {"type": "object", "properties": {
            "n": {"type": "integer"}, "name": {"type": "string"}, "fit": {"type": "integer"},
            "coherent": {"type": "integer"}, "misfits": {"type": "array", "items": {"type": "string"}},
            "note": {"type": "string"}}, "required": ["n", "name", "fit", "coherent", "misfits"]}},
        "breadth": {"type": "integer"},
        "discovery": {"type": "integer"},
        "summary": {"type": "string"},
    },
    "required": ["shelves", "breadth", "discovery", "summary"],
}
SHELF_SYSTEM = (
    "You are a demanding film and TV critic rating the shelves (named rows of titles) on one viewer's "
    "recommendations page. You get the viewer's description and history (ground truth about their taste), the top "
    "picks shown above the shelves, and each numbered shelf with its name and titles. Rate honestly.\n"
    "Rate every numbered shelf once, in order, giving its number (n) and name. For each: fit 1-5 (5 = this person "
    "would want to browse this row and find several things to watch; 3 = plausible but generic; 1 = wrong for "
    "them), coherent 1-5 (do the titles belong under the name; 1 = the name is misleading), and misfits: the exact "
    "titles on the shelf that are wrong for this person (they'd rate them 1-2). Note: one short phrase.\n"
    "Then for the shelves as a whole: breadth 1-5 (5 = they cover different sides of the person's taste and at "
    "least one reaches sensibly past it; 1 = all more of the same, or random), discovery 1-5 (would they find good "
    "titles they haven't seen). Summary: one or two sentences on the strongest and weakest shelves. Answer as JSON.\n"
    "Two rows are meant to reach past their taste on purpose: \"New releases\" (the newest well-liked titles from "
    "every genre) and \"Wildcards\" (the best-loved titles from genres, languages and decades they never watch). "
    "Rate those for whether a viewer like this could well enjoy them as a change and whether they're excellent "
    "of their kind, not for closeness to their usual; a misfit there is a title they'd still dislike as a change."
)


def keys_from(config: str) -> tuple[str, str]:
    tmdb, zai = os.getenv("TMDB_API_KEY", ""), os.getenv("ZAI_API_KEY", "")
    if config:
        data = json.loads(Path(config).read_text())
        tmdb = tmdb or data.get("tmdb_api_key", "")
        zai = zai or data.get("glm_api_key", "")
    return tmdb, zai


async def resolve(catalog: Catalog, kind: str, name: str, year: int) -> int:
    path = "/search/movie" if kind == "movie" else "/search/tv"
    field = "year" if kind == "movie" else "first_air_date_year"
    found = await catalog.get(path, "search", query=name, **{field: year}, page=1)
    results = found.get("results") or []
    if not results:
        found = await catalog.get(path, "search", query=name, page=1)
        results = found.get("results") or []
    if not results:
        raise SystemExit(f"Persona title not found: {kind} {name} ({year})")
    return int(results[0]["id"])


async def signals_for(catalog: Catalog, persona: dict, now: float) -> list[T.Signal]:
    out = []
    for kind, name, year, what, count, days in persona["history"]:
        tmdb_id = await resolve(catalog, kind, name, year)
        out.append(T.Signal(kind, tmdb_id, what, now - days * 86400, count, name))
    return out


def variant_profile(variant: str) -> tuple[str, str]:
    """(model, effort) of an agent variant; ("", "") for scored."""
    if variant in ("scored", "llm"):
        return "", ""
    if variant == "flash":
        return "glm-5.3-flash", "low"
    if variant == "smart":
        return "glm-5.3", "low"
    if variant == "smart-high":
        return "glm-5.3", "high"
    if variant == "flash-high":
        return "glm-5.3-flash", "high"
    if variant.startswith("model="):
        model, _, effort = variant[6:].partition("@")
        return model, effort or "low"
    raise SystemExit(f"Unknown variant {variant}")


async def run_one(persona: dict, variant: str, catalog: Catalog, tmdb: str, zai: str, signals) -> dict:
    from fastapi import FastAPI

    from backend.agents.account_api import install_accounts
    from backend.agents.service import AgentService
    from backend.models import SparrowConfig
    from backend.storage import Storage

    model, _ = variant_profile(variant)  # main sets SPARROW_PROFILES for the whole variant
    with tempfile.TemporaryDirectory() as temp:
        storage = Storage(temp)
        await storage.load_all()
        # The key is set for every variant: the Cataloguer profiles titles
        # for the code-only variant too; only agent variants wake the agent.
        await storage.save_config(SparrowConfig(glm_api_key=zai, tmdb_api_key=tmdb))
        service = AgentService(storage, temp, AsyncMock())
        service.emit = AsyncMock()
        app = FastAPI()
        accounts = install_accounts(app, storage, lambda: service)
        user = accounts.create_user("viewer", "fixture-password-123", "Viewer", bootstrap=True)
        recs = Recommendations(accounts, storage, lambda: service, catalog)
        recs.signals = lambda u, now=None: list(signals)
        recs.household = lambda u: {}
        recs._cataloguer = P.Cataloguer(recs.profiles, None, concurrency=8)
        began, requests = time.time(), catalog.requests
        data = await recs.generate(user["id"], use_agent=bool(model))
        seconds = time.time() - began
        # What the person's browser would wait for: reading the page and a theme page.
        start = time.perf_counter()
        seen = recs.view(user)
        view_ms = (time.perf_counter() - start) * 1000
        themes = []
        theme_ms = 0.0
        for theme_id in recs.themes_ready(user["id"]):
            start = time.perf_counter()
            page = recs.theme(user["id"], theme_id)
            theme_ms = max(theme_ms, (time.perf_counter() - start) * 1000)
            themes.append({"id": theme_id, "title": page["title"], "about": page["about"],
                           "rows": [{"id": r["id"], "title": r["title"], "kind": "theme",
                                     "titles": r["titles"]} for r in page["rows"]]})
        cataloguer = recs._cataloguer
        sessions = [s for s in service.store.get_sessions() if s.agent.value == "recommender"]
        cost = sum(s.spend.dollars for s in sessions)
        calls = sum(len(s.spend.entries) if s.spend.entries else s.spend.turns for s in sessions)
        tools = []
        for s in sessions:
            for m in s.messages:
                if m.get("role") == "assistant" and isinstance(m.get("content"), list):
                    tools += [b.get("name") for b in m["content"] if b.get("type") == "tool_use"]
        errors = []
        for s in sessions:
            for m in s.messages:
                if m.get("role") == "user" and isinstance(m.get("content"), list):
                    errors += [str(b.get("content"))[:200] for b in m["content"]
                               if b.get("type") == "tool_result" and b.get("is_error")]
        ended = [s.close_reason or s.wake_reason for s in sessions]
        stored = recs.row(user["id"])
    return {
        "persona": persona["id"], "variant": variant, "model": model, "source": data.get("source", ""),
        "persona_text": data.get("persona", ""), "facts": data.get("facts", {}),
        "picks": seen.get("titles", []), "shelves": seen.get("shelves", []),
        "tone": data.get("tone", []), "interests": stored.get("interests", []), "context": data.get("context", {}),
        "themes": themes, "view_ms": round(view_ms, 1), "theme_ms": round(theme_ms, 1),
        "profiles_written": cataloguer.written, "profile_cost": round(cataloguer.dollars, 5),
        "exclude": sorted({key_of(s.media_type, s.tmdb_id) for s in signals}),
        "seconds": round(seconds, 1), "cost": round(cost, 5),
        "model_calls": calls, "tools": tools, "tool_errors": errors,
        "catalogue_requests": catalog.requests - requests, "message": data.get("message", ""),
        "ended": ended,
    }


LLM_SYSTEM = (
    "You recommend films and series to one viewer from their history, from your own knowledge. Give twelve top "
    "picks they haven't watched, each with a short reason (under 90 characters), and six shelves (rows) of eight "
    "titles each with a short name, at least one reaching sensibly past their usual taste. Real titles only, "
    "released by today; nothing they watched; no title twice anywhere."
)
TITLE = {"type": "object", "required": ["title", "year", "kind"], "properties": {
    "title": {"type": "string"}, "year": {"type": "integer"}, "kind": {"type": "string", "enum": ["film", "series"]}}}
LLM_SCHEMA = {"type": "object", "required": ["picks", "shelves"], "properties": {
    "picks": {"type": "array", "items": {**TITLE, "required": ["title", "year", "kind", "reason"],
                                         "properties": {**TITLE["properties"], "reason": {"type": "string"}}}},
    "shelves": {"type": "array", "items": {"type": "object", "required": ["name", "titles"], "properties": {
        "name": {"type": "string"}, "titles": {"type": "array", "items": TITLE}}}}}}


async def run_llm(persona: dict, catalog: Catalog, zai: str, signals) -> dict:
    """The model alone: the history in, picks and shelves out of its memory."""
    from backend.agents import glm_loop
    from backend.agents.subtitle_contract import cost

    began = time.time()
    prompt = (f"Today is {time.strftime('%d %B %Y')}.\n\nWhat they did:\n{_history(persona)}")
    answer, usage = await glm_loop.structured(zai, "glm-5.3", "low", LLM_SYSTEM, prompt, LLM_SCHEMA, max_tokens=12000)
    exclude = {key_of(s.media_type, s.tmdb_id) for s in signals}
    seen, missing = set(), []

    async def card(row, reason=""):
        kind = "tv" if row.get("kind") == "series" else "movie"
        path = "/search/movie" if kind == "movie" else "/search/tv"
        field = "year" if kind == "movie" else "first_air_date_year"
        found = await catalog.get(path, "search", query=row.get("title", ""), **{field: row.get("year")}, page=1)
        results = found.get("results") or []
        if not results:
            missing.append(row.get("title", ""))
            return None
        key = key_of(kind, results[0]["id"])
        if key in exclude or key in seen:
            return None
        seen.add(key)
        await catalog.title(key)
        return {"key": key, "media_type": kind, "tmdb_id": int(results[0]["id"]),
                "title": results[0].get("title") or results[0].get("name") or row.get("title", ""),
                "year": str(row.get("year", "")), "reason": reason}

    picks = [c for c in [await card(r, r.get("reason", "")) for r in answer.get("picks", [])[:14]] if c][:12]
    shelves = []
    for n, row in enumerate(answer.get("shelves", [])[:7]):
        titles = [c for c in [await card(t) for t in row.get("titles", [])[:10]] if c]
        if len(titles) >= 5:
            shelves.append({"id": f"llm:{n}", "title": row.get("name", ""), "kind": "llm", "titles": titles})
    return {"persona": persona["id"], "variant": "llm", "model": "", "source": "llm", "persona_text": "", "facts": {},
            "picks": picks, "shelves": shelves, "tone": [], "interests": [], "context": {}, "themes": [],
            "view_ms": 0, "theme_ms": 0, "profiles_written": 0, "profile_cost": 0, "exclude": sorted(exclude),
            "seconds": round(time.time() - began, 1), "cost": round(cost("glm-5.3", usage), 5), "model_calls": 1,
            "tools": [], "tool_errors": [], "catalogue_requests": 0, "message": "", "ended": [],
            "invented": missing}


async def judge(result: dict, persona: dict, catalog: Catalog, zai: str, model: str) -> dict:
    from backend.agents import glm_loop

    lines = []
    for n, p in enumerate(result["picks"], 1):
        t = catalog.cached_title(p["key"])
        kind = "series" if p["media_type"] == "tv" else "film"
        about = f"{', '.join(t.genres[:3])}. {t.overview[:220]}" if t else ""
        lines.append(f"{n}. {p['title']} ({p['year']}, {kind}). Shown reason: \"{p['reason']}\". {about}")
    history = "\n".join(f"- {what}: {name} ({year}, {'series' if kind == 'tv' else 'film'})"
                        + (f", {count} episodes" if kind == "tv" and count > 1 else "")
                        for kind, name, year, what, count, _ in persona["history"])
    prompt = (f"Today is {time.strftime('%d %B %Y')}. Titles dated up to today are released; judge recent ones "
              f"you don't know on their premise and makers, not as unreleased.\n\n"
              f"Viewer: {persona['description']}\n\nHistory:\n{history}\n\n"
              f"Persona sentence shown to them: \"{result['persona_text'] or '(none)'}\"\n\n"
              f"Recommended set:\n" + "\n".join(lines))
    count = len(result["picks"])
    for attempt in range(4):
        try:
            answer, usage = await glm_loop.structured(zai, model, "high", JUDGE_SYSTEM, prompt, JUDGE_SCHEMA,
                                                      max_tokens=12000)
        except (glm_loop.GLMStatusError, ValueError):
            if attempt == 3:
                raise
            await asyncio.sleep(5 * (attempt + 1))
            continue
        # Exactly the picks shown, once each, by number.
        rated = {}
        for p in answer["picks"]:
            if isinstance(p.get("n"), int) and 1 <= p["n"] <= count and p["n"] not in rated:
                rated[p["n"]] = p
        if len(rated) == count:
            break
        if attempt == 3:
            raise ValueError(f"The judge rated {len(rated)} of {count} picks.")
    answer["picks"] = [{**rated[n], "id": result["picks"][n - 1]["key"]} for n in range(1, count + 1)]
    fits = [max(1, min(5, int(p["fit"]))) for p in answer["picks"]]
    return {
        **answer, "mean_fit": round(statistics.mean(fits), 2) if fits else 0,
        "share_good": round(sum(f >= 4 for f in fits) / len(fits), 2) if fits else 0,
        "share_bad": round(sum(f <= 2 for f in fits) / len(fits), 2) if fits else 0,
        "share_obvious": round(sum(bool(p.get("obvious")) for p in answer["picks"]) / len(fits), 2) if fits else 0,
        "judge_usage": usage,
    }


def _about(catalog: Catalog, card: dict) -> str:
    t = catalog.cached_title(card["key"])
    kind = "series" if card["media_type"] == "tv" else "film"
    genres = f", {', '.join(t.genres[:2]).lower()}" if t and t.genres else ""
    language = f", {t.language}" if t and t.language not in ("en", "") else ""
    return f"{card['title']} ({card['year']}, {kind}{genres}{language})"


def _history(persona: dict) -> str:
    return "\n".join(f"- {what}: {name} ({year}, {'series' if kind == 'tv' else 'film'})"
                     + (f", {count} episodes" if kind == "tv" and count > 1 else "")
                     for kind, name, year, what, count, _ in persona["history"])


async def judge_theme(result: dict, persona: dict, catalog: Catalog, zai: str, model: str) -> dict:
    """The first theme page, its rows judged as shelves under its top picks."""
    theme = result["themes"][0]
    top, rows = theme["rows"][0], theme["rows"][1:]
    pseudo = {"picks": [{"title": c["title"]} for c in top["titles"]], "shelves": rows}
    context = (f"These rows are a theme page the viewer opened from a row called \"{theme['title']}\" "
               f"({theme['about']}): their top picks for it, then rows grouping more of it. Judge each row for this "
               f"viewer and for whether its titles belong under its name and the theme.\n\n")
    answer = await judge_shelves(pseudo, persona, catalog, zai, model, context=context)
    answer["theme"] = theme["title"]
    return answer


async def judge_shelves(result: dict, persona: dict, catalog: Catalog, zai: str, model: str,
                        context: str = "") -> dict:
    from backend.agents import glm_loop

    shelves = result["shelves"]
    lines = []
    for n, shelf in enumerate(shelves, 1):
        lines.append(f"{n}. \"{shelf['title']}\": " + "; ".join(_about(catalog, c) for c in shelf["titles"]))
    prompt = (f"Today is {time.strftime('%d %B %Y')}. Titles dated up to today are released.\n\n{context}"
              f"Viewer: {persona['description']}\n\nHistory:\n{_history(persona)}\n\n"
              f"Top picks above the shelves: {'; '.join(p['title'] for p in result['picks'])}\n\n"
              f"Shelves:\n" + "\n".join(lines))
    for attempt in range(4):
        try:
            answer, usage = await glm_loop.structured(zai, model, "high", SHELF_SYSTEM, prompt, SHELF_SCHEMA,
                                                      max_tokens=12000)
        except (glm_loop.GLMStatusError, ValueError):
            if attempt == 3:
                raise
            await asyncio.sleep(5 * (attempt + 1))
            continue
        rated = {}
        for row in answer["shelves"]:
            if isinstance(row.get("n"), int) and 1 <= row["n"] <= len(shelves) and row["n"] not in rated:
                rated[row["n"]] = row
        if len(rated) == len(shelves):
            break
        if attempt == 3:
            raise ValueError(f"The judge rated {len(rated)} of {len(shelves)} shelves.")
    rows = []
    for n, shelf in enumerate(shelves, 1):
        row = rated[n]
        names = {c["title"].casefold() for c in shelf["titles"]}
        misfits = [m for m in row.get("misfits") or [] if str(m).split(" (")[0].casefold() in names]
        rows.append({**row, "id": shelf["id"], "kind": shelf["kind"], "size": len(shelf["titles"]),
                     "misfits": misfits, "fit": max(1, min(5, int(row["fit"]))),
                     "coherent": max(1, min(5, int(row["coherent"])))})
    total = sum(r["size"] for r in rows) or 1
    broad = [r["fit"] for r in rows if r["kind"] in ("different", "world", "gems", "popular")]

    def fit_of(kind):
        got = [r["fit"] for r in rows if r["kind"] == kind]
        return round(statistics.mean(got), 2) if got else None

    return {
        **answer, "shelves": rows,
        "mean_fit": round(statistics.mean(r["fit"] for r in rows), 2),
        "mean_coherent": round(statistics.mean(r["coherent"] for r in rows), 2),
        "share_misfit": round(sum(len(r["misfits"]) for r in rows) / total, 3),
        "broad_fit": round(statistics.mean(broad), 2) if broad else None,
        "fresh_fit": fit_of("fresh"), "wild_fit": fit_of("wild"),
        "judge_usage": usage,
    }


BROAD_KINDS = S.BROAD | {"gems", "fresh", "wild"}


def check(result: dict, persona: dict, catalog: Catalog) -> list[dict]:
    """The persona's expect block, and what every run must do, read by code."""
    out = []

    def rule(name, passed, detail=""):
        out.append({"rule": name, "passed": bool(passed), "detail": detail})

    picks = result["picks"]
    titles = {p["key"]: catalog.cached_title(p["key"]) for p in picks}
    shelf_titles = [c for s in result.get("shelves", []) for c in s["titles"]]
    for c in shelf_titles:
        titles.setdefault(c["key"], catalog.cached_title(c["key"]))
    page = [p["key"] for p in picks] + [c["key"] for c in shelf_titles]
    n = max(1, len(picks))

    def share(test, cards=picks):
        cards = [c for c in cards if titles.get(c["key"])]
        return sum(1 for c in cards if test(titles[c["key"]])) / max(1, len(cards))

    rule("picks", len(picks) >= 10, f"{len(picks)} picks")
    rule("nothing they know", not set(page) & set(result.get("exclude", [])))
    rule("each title once", len(page) == len(set(page)))
    alone = result["variant"] == "llm"
    if alone:
        rule("no invented titles", not result.get("invented"), ", ".join(result.get("invented", [])[:4]))
    else:
        rule("page reads fast", result.get("view_ms", 999) < 100, f"{result.get('view_ms')} ms")
    if result.get("themes"):
        rule("theme page reads fast", result.get("theme_ms", 999) < 100, f"{result.get('theme_ms')} ms")
    expect = persona.get("expect") or {}
    if persona["id"] != "new-user" and not alone:
        rule("a row past their usual", any(s["kind"] in BROAD_KINDS for s in result.get("shelves", [])),
             ", ".join(s["kind"] for s in result.get("shelves", [])))
        rule("theme pages", len(result.get("themes", [])) >= 2, f"{len(result.get('themes', []))} pages")
        rows = {s["kind"]: s for s in result.get("shelves", [])}
        rule("new releases", "fresh" in rows, ", ".join(rows))
        rule("wildcards", "wild" in rows, ", ".join(rows))
        if "wild" in rows:
            # Wildcards from outside what they watch: few in their two main genres.
            main = set((result.get("facts") or {}).get("genres", [])[:2])
            cards = [c for c in rows["wild"]["titles"] if titles.get(c["key"])]
            inside = sum(1 for c in cards if set(titles[c["key"]].genres[:1]) & main) / max(1, len(cards))
            rule("wildcards outside their genres", inside <= 0.2, f"{inside:.0%} in {sorted(main)}")
    tone = result.get("tone", [])
    if alone:
        expect = {k: v for k, v in expect.items() if not k.startswith("moods")}
    if "moods_any" in expect:
        rule("moods", set(tone) & set(expect["moods_any"]), f"{tone} vs {expect['moods_any']}")
    if "moods_none" in expect:
        rule("not these moods", not set(tone) & set(expect["moods_none"]), f"{tone}")
    if "series_share_min" in expect:
        got = sum(p["media_type"] == "tv" for p in picks) / n
        rule("series share", got >= expect["series_share_min"], f"{got:.0%}")
    if "films_share_min" in expect:
        got = sum(p["media_type"] == "movie" for p in picks) / n
        rule("film share", got >= expect["films_share_min"], f"{got:.0%}")
    for code, least in (expect.get("language_share") or {}).items():
        got = share(lambda t: t.language not in ("en", "") if code == "other" else t.language == code)
        rule(f"language {code}", got >= least, f"{got:.0%}")
    for code, least in (expect.get("country_share") or {}).items():
        got = share(lambda t: code in t.countries)
        rule(f"country {code}", got >= least, f"{got:.0%}")
    for genre, least in (expect.get("genre_share") or {}).items():
        got = share(lambda t: genre in t.genres)
        rule(f"genre {genre}", got >= least, f"{got:.0%}")
    for genre, most in (expect.get("genre_share_max") or {}).items():
        got = share(lambda t: genre in t.genres)
        rule(f"not all {genre}", got <= most, f"{got:.0%}")
    if "median_year_max" in expect:
        years = sorted(int(p["year"]) for p in picks if str(p.get("year", "")).isdigit())
        middle = years[len(years) // 2] if years else 9999
        rule("era", middle <= expect["median_year_max"], f"median {middle}")
    if "mature_share_max" in expect:
        got = share(lambda t: t.certification in ("R", "NC-17", "TV-MA"))
        rule("adult-rated share", got <= expect["mature_share_max"], f"{got:.0%}")
    if "no_certs" in expect:
        bad = [titles[k].title for k in page if titles.get(k) and titles[k].certification in expect["no_certs"]]
        rule("age ratings", not bad, ", ".join(bad[:4]))
    if "row_words_any" in expect:
        names = [s["title"] for s in result.get("shelves", [])]
        rule("row names", any(re.search(expect["row_words_any"], name, re.I) for name in names), "; ".join(names))
    if result.get("model") and persona["id"] != "new-user":
        rule("next interests", len(result.get("interests", [])) >= 2, f"{len(result.get('interests', []))}")
    return out


def report(results: list[dict], personas: dict) -> str:
    variants = list(dict.fromkeys(r["variant"] for r in results))
    out = ["# For you evaluation", "", f"{len(personas)} personas × {len(variants)} variants. "
           "Fit is the judge's 1–5 per pick; good = share of picks rated 4–5, bad = 1–2.", ""]
    out += ["| Variant | Mean fit | Good | Bad | Obvious | Diversity | Novelty | Reasons | Persona | Cost/run | Seconds |",
            "|---|---|---|---|---|---|---|---|---|---|---|"]
    for v in variants:
        rows = [r for r in results if r["variant"] == v and r.get("judge")]
        if not rows:
            continue

        def avg(f, places=2):
            return round(statistics.mean(f(r) for r in rows), places)

        out.append(f"| {v} | {avg(lambda r: r['judge']['mean_fit'])} | {avg(lambda r: r['judge']['share_good']):.0%} | "
                   f"{avg(lambda r: r['judge']['share_bad']):.0%} | {avg(lambda r: r['judge']['share_obvious']):.0%} | "
                   f"{avg(lambda r: r['judge']['diversity'])} | {avg(lambda r: r['judge']['novelty'])} | "
                   f"{avg(lambda r: r['judge']['reasons'])} | {avg(lambda r: r['judge']['persona'])} | "
                   f"${avg(lambda r: r['cost'], 4):.4f} | {avg(lambda r: r['seconds'], 1)} |")
    shelved = [r for r in results if r.get("shelf_judge")]
    if shelved:
        out += ["", "Shelves: fit and coherent are the judge's 1–5 per shelf; misfits = share of shelf titles it "
                "called wrong for the person; broad fit = fit of the shelves meant to reach past their taste; "
                "New releases and Wildcards rated as a change.", "",
                "| Variant | Shelves/set | Titles/set | Shelf fit | Coherent | Misfits | Broad fit | New releases | "
                "Wildcards | Breadth | Discovery |",
                "|---|---|---|---|---|---|---|---|---|---|---|"]
        for v in variants:
            rows = [r for r in shelved if r["variant"] == v]
            if not rows:
                continue
            broad = [r["shelf_judge"]["broad_fit"] for r in rows if r["shelf_judge"]["broad_fit"] is not None]
            broad_text = f"{statistics.mean(broad):.2f}" if broad else "–"

            def mean_of(field):
                got = [r["shelf_judge"].get(field) for r in rows if r["shelf_judge"].get(field) is not None]
                return f"{statistics.mean(got):.2f}" if got else "–"

            out.append(
                f"| {v} | {statistics.mean(len(r['shelves']) for r in rows):.1f} | "
                f"{statistics.mean(sum(len(s['titles']) for s in r['shelves']) for r in rows):.0f} | "
                f"{statistics.mean(r['shelf_judge']['mean_fit'] for r in rows):.2f} | "
                f"{statistics.mean(r['shelf_judge']['mean_coherent'] for r in rows):.2f} | "
                f"{statistics.mean(r['shelf_judge']['share_misfit'] for r in rows):.0%} | {broad_text} | "
                f"{mean_of('fresh_fit')} | {mean_of('wild_fit')} | "
                f"{statistics.mean(r['shelf_judge']['breadth'] for r in rows):.2f} | "
                f"{statistics.mean(r['shelf_judge']['discovery'] for r in rows):.2f} |")
    checked = [r for r in results if r.get("checks")]
    if checked:
        out += ["", "Checks: each persona's expect block and the rules every run must pass, read by code.", "",
                "| Variant | Checks passed | Runs passing all | Set cost | Profiles cost | Profiles written | Seconds | "
                "Page read | Theme read | Theme fit | Theme misfits |", "|---|---|---|---|---|---|---|---|---|---|---|"]
        for v in variants:
            rows = [r for r in checked if r["variant"] == v]
            if not rows:
                continue
            total = sum(len(r["checks"]) for r in rows)
            passed = sum(c["passed"] for r in rows for c in r["checks"])
            whole = sum(all(c["passed"] for c in r["checks"]) for r in rows)
            themed = [r["theme_judge"] for r in rows if r.get("theme_judge")]
            out.append(
                f"| {v} | {passed}/{total} ({passed / max(1, total):.0%}) | {whole}/{len(rows)} | "
                f"${statistics.mean(r['cost'] for r in rows):.4f} | ${statistics.mean(r.get('profile_cost', 0) for r in rows):.4f} | "
                f"{statistics.mean(r.get('profiles_written', 0) for r in rows):.0f} | "
                f"{statistics.mean(r['seconds'] for r in rows):.0f} | "
                f"{max(r.get('view_ms', 0) for r in rows):.0f} ms | {max(r.get('theme_ms', 0) for r in rows):.0f} ms | "
                + (f"{statistics.mean(t['mean_fit'] for t in themed):.2f} | {statistics.mean(t['share_misfit'] for t in themed):.0%} |"
                   if themed else "– | – |"))
        failures = [(r["persona"], r["variant"], c) for r in checked for c in r["checks"] if not c["passed"]]
        if failures:
            out += ["", "Checks that failed:", ""]
            out += [f"- {pid} ({v}): {c['rule']}: {c['detail']}" for pid, v, c in failures]
    for pid, persona in personas.items():
        out += ["", f"## {persona['name']}", "", persona["description"], ""]
        for r in results:
            if r["persona"] != pid:
                continue
            j = r.get("judge") or {}
            out.append(f"**{r['variant']}** ({r['source']}): fit {j.get('mean_fit', '–')}, "
                       f"good {j.get('share_good', 0):.0%}, diversity {j.get('diversity', '–')}, "
                       f"novelty {j.get('novelty', '–')}, ${r['cost']:.4f}, {r['seconds']}s")
            if r["persona_text"]:
                out.append(f"> {r['persona_text']}")
            if r.get("tone"):
                out.append(f"Moods: {', '.join(r['tone'])}")
            if r.get("interests"):
                out.append("Next interests: " + "; ".join(f"{i['name']} ({i.get('why', '')})" for i in r["interests"]))
            fits = {p["id"]: p for p in j.get("picks", [])}
            for p in r["picks"]:
                rating = fits.get(p["key"], {})
                kind = "series" if p["media_type"] == "tv" else "film"
                out.append(f"- {p['title']} ({p['year']}, {kind}) — {p['reason']}"
                           f" · fit {rating.get('fit', '?')}{' · obvious' if rating.get('obvious') else ''}"
                           + (f" · {rating['note']}" if rating.get("note") else ""))
            if j.get("summary"):
                out.append(f"\n_Judge:_ {j['summary']}")
            sj = r.get("shelf_judge") or {}
            rated = {row["id"]: row for row in sj.get("shelves", [])}
            for shelf in r.get("shelves", []):
                row = rated.get(shelf["id"], {})
                out.append(f"\n**Shelf: {shelf['title']}** ({shelf['kind']}) · fit {row.get('fit', '?')} · coherent "
                           f"{row.get('coherent', '?')}" + (f" · misfits: {', '.join(row['misfits'])}" if row.get("misfits") else "")
                           + (f" · {row['note']}" if row.get("note") else ""))
                out.append("  " + "; ".join(c["title"] for c in shelf["titles"]))
            if sj.get("summary"):
                out.append(f"\n_Shelves judge:_ breadth {sj.get('breadth')}, discovery {sj.get('discovery')}. {sj['summary']}")
            tj = r.get("theme_judge") or {}
            if r.get("themes"):
                theme = r["themes"][0]
                rated = {row["id"]: row for row in tj.get("shelves", [])}
                out.append(f"\n**Theme page: {theme['title']}** ({theme['about']}) · fit {tj.get('mean_fit', '?')}")
                for row in theme["rows"]:
                    judged = rated.get(row["id"], {})
                    out.append(f"- {row['title']} · fit {judged.get('fit', '?')}"
                               + (f" · misfits: {', '.join(judged['misfits'])}" if judged.get("misfits") else "")
                               + ": " + "; ".join(c["title"] for c in row["titles"][:8]))
                if tj.get("summary"):
                    out.append(f"\n_Theme judge:_ {tj['summary']}")
                out.append(f"Other theme pages: {', '.join(t['title'] for t in r['themes'][1:])}")
            if r["tool_errors"]:
                out.append(f"\n_Tool refusals:_ {len(r['tool_errors'])}")
            out.append("")
    return "\n".join(out)


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--variants", default="scored,flash")
    parser.add_argument("--out", required=True)
    parser.add_argument("--config", default="")
    parser.add_argument("--personas", default="")
    parser.add_argument("--judge", default="glm-5.3")
    parser.add_argument("--no-judge", action="store_true")
    parser.add_argument("--max-dollars", type=float, default=3.0)
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--rejudge", default="", help="re-judge a saved results.json into --out")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    tmdb, zai = keys_from(args.config)
    if not tmdb:
        raise SystemExit("Set TMDB_API_KEY or --config.")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    catalog = Catalog(out.parent / "catalog.sqlite3", lambda: tmdb)
    data = json.loads(PERSONAS.read_text())
    chosen = set(filter(None, args.personas.split(",")))
    personas = {p["id"]: p for p in data["personas"] if not chosen or p["id"] in chosen}
    if args.rejudge:
        saved = json.loads(Path(args.rejudge).read_text())
        saved = [r for r in saved if r["persona"] in personas and r["picks"]]

        async def again(r):
            r = {k: v for k, v in r.items() if k not in ("judge", "judge_error", "shelf_judge", "shelf_judge_error")}
            try:
                r["judge"] = await judge(r, personas[r["persona"]], catalog, zai, args.judge)
            except Exception as exc:
                r["judge_error"] = f"{type(exc).__name__}: {exc}"
            if r.get("shelves"):
                try:
                    r["shelf_judge"] = await judge_shelves(r, personas[r["persona"]], catalog, zai, args.judge)
                except Exception as exc:
                    r["shelf_judge_error"] = f"{type(exc).__name__}: {exc}"
            return r

        results = await asyncio.gather(*(again(r) for r in saved))
        (out / "results.json").write_text(json.dumps(results, indent=2))
        (out / "report.md").write_text(report(results, personas))
        print(f"Re-judged {len(results)} sets into {out / 'report.md'}")
        await catalog.close()
        return
    variants = args.variants.split(",")
    now = time.time()
    signals = {pid: await signals_for(catalog, p, now) for pid, p in personas.items()}
    spent = 0.0
    results: list[dict] = []
    gate = asyncio.Semaphore(args.concurrency)

    async def one(pid, variant):
        nonlocal spent
        async with gate:
            if variant != "scored" and spent >= args.max_dollars:
                return
            try:
                if variant == "llm":
                    r = await run_llm(personas[pid], catalog, zai, signals[pid])
                else:
                    r = await run_one(personas[pid], variant, catalog, tmdb, zai, signals[pid])
            except Exception as exc:  # a broken run is a result, not a crash
                import traceback
                r = {"persona": pid, "variant": variant, "error": f"{type(exc).__name__}: {exc}", "picks": [],
                     "traceback": traceback.format_exc()[-1500:],
                     "persona_text": "", "cost": 0, "seconds": 0, "source": "", "tool_errors": []}
            spent += r["cost"] + r.get("profile_cost", 0)
            if r["picks"]:
                r["checks"] = check(r, personas[pid], catalog)
            if r["picks"] and zai and not args.no_judge:
                try:
                    r["judge"] = await judge(r, personas[pid], catalog, zai, args.judge)
                except Exception as exc:
                    r["judge_error"] = f"{type(exc).__name__}: {exc}"
                if r.get("shelves"):
                    try:
                        r["shelf_judge"] = await judge_shelves(r, personas[pid], catalog, zai, args.judge)
                    except Exception as exc:
                        r["shelf_judge_error"] = f"{type(exc).__name__}: {exc}"
                if r.get("themes") and len(r["themes"][0]["rows"]) > 1:
                    try:
                        r["theme_judge"] = await judge_theme(r, personas[pid], catalog, zai, args.judge)
                    except Exception as exc:
                        r["theme_judge_error"] = f"{type(exc).__name__}: {exc}"
            results.append(r)
            j = r.get("judge", {})
            sj = r.get("shelf_judge", {})
            failed = [c["rule"] for c in r.get("checks", []) if not c["passed"]]
            print(f"{pid:16} {variant:8} {r.get('source', ''):7} picks={len(r['picks']):2} "
                  f"fit={j.get('mean_fit', '-')} shelves={len(r.get('shelves', []))} shelf_fit={sj.get('mean_fit', '-')} "
                  f"breadth={sj.get('breadth', '-')} theme_fit={r.get('theme_judge', {}).get('mean_fit', '-')} "
                  f"${r['cost']:.4f}+${r.get('profile_cost', 0):.4f} profiles={r.get('profiles_written', 0)} "
                  f"{r['seconds']}s failed={failed} {r.get('error', '')} {r.get('ended', '')}", flush=True)

    # Variants run one after another per persona so model calls stay modest.
    for variant in variants:
        model, effort = variant_profile(variant)
        # Profiles for every persona in a run, beyond one household's daily allowance.
        overrides = {"cataloguer": {"max_dollars": 5.0}}
        if model:
            # The reservation is three worst-case calls; the flagship needs more room.
            room = 0.2 if "flash" in model else 0.5
            overrides["recommender"] = {"model": model, "effort": effort, "max_dollars": room}
        os.environ["SPARROW_PROFILES"] = json.dumps(overrides)
        await asyncio.gather(*(one(pid, variant) for pid in personas))
        os.environ.pop("SPARROW_PROFILES", None)
    order = {v: i for i, v in enumerate(variants)}
    results.sort(key=lambda r: (list(personas).index(r["persona"]), order[r["variant"]]))
    (out / "results.json").write_text(json.dumps(results, indent=2))
    (out / "report.md").write_text(report(results, personas))
    print(f"\nWrote {out / 'report.md'}; model spend ${spent:.3f}; catalogue requests {catalog.requests}")
    await catalog.close()


if __name__ == "__main__":
    asyncio.run(main())

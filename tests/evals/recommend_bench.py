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
agent), or model=<id>[@effort]. Writes results.json and report.md. Keys are
never written.

The judge rates the top picks one by one, then (in a second call) the shelves
under them: each shelf's fit and whether its titles belong under its name,
the titles on it that are wrong for the person, and whether the shelves
together reach past more of the same (breadth) and would show them good
things they haven't found (discovery).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import AsyncMock

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.agents import taste as T  # noqa: E402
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
    "titles they haven't seen). Summary: one or two sentences on the strongest and weakest shelves. Answer as JSON."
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
    if variant == "scored":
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
        await storage.save_config(SparrowConfig(glm_api_key=zai if model else "", tmdb_api_key=tmdb))
        service = AgentService(storage, temp, AsyncMock())
        service.emit = AsyncMock()
        app = FastAPI()
        accounts = install_accounts(app, storage, lambda: service)
        user = accounts.create_user("viewer", "fixture-password-123", "Viewer", bootstrap=True)
        recs = Recommendations(accounts, storage, lambda: service, catalog)
        recs.signals = lambda u, now=None: list(signals)
        recs.household = lambda u: {}
        began, requests = time.time(), catalog.requests
        data = await recs.generate(user["id"], use_agent=bool(model))
        seconds = time.time() - began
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
    return {
        "persona": persona["id"], "variant": variant, "model": model, "source": data.get("source", ""),
        "persona_text": data.get("persona", ""), "facts": data.get("facts", {}),
        "picks": data.get("picks", []), "shelves": data.get("shelves", []),
        "seconds": round(seconds, 1), "cost": round(cost, 5),
        "model_calls": calls, "tools": tools, "tool_errors": errors,
        "catalogue_requests": catalog.requests - requests, "message": data.get("message", ""),
        "ended": ended,
    }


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


async def judge_shelves(result: dict, persona: dict, catalog: Catalog, zai: str, model: str) -> dict:
    from backend.agents import glm_loop

    shelves = result["shelves"]
    lines = []
    for n, shelf in enumerate(shelves, 1):
        lines.append(f"{n}. \"{shelf['title']}\": " + "; ".join(_about(catalog, c) for c in shelf["titles"]))
    prompt = (f"Today is {time.strftime('%d %B %Y')}. Titles dated up to today are released.\n\n"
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
    return {
        **answer, "shelves": rows,
        "mean_fit": round(statistics.mean(r["fit"] for r in rows), 2),
        "mean_coherent": round(statistics.mean(r["coherent"] for r in rows), 2),
        "share_misfit": round(sum(len(r["misfits"]) for r in rows) / total, 3),
        "broad_fit": round(statistics.mean(broad), 2) if broad else None,
        "judge_usage": usage,
    }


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
                "called wrong for the person; broad fit = fit of the shelves meant to reach past their taste.", "",
                "| Variant | Shelves/set | Titles/set | Shelf fit | Coherent | Misfits | Broad fit | Breadth | Discovery |",
                "|---|---|---|---|---|---|---|---|---|"]
        for v in variants:
            rows = [r for r in shelved if r["variant"] == v]
            if not rows:
                continue
            broad = [r["shelf_judge"]["broad_fit"] for r in rows if r["shelf_judge"]["broad_fit"] is not None]
            broad_text = f"{statistics.mean(broad):.2f}" if broad else "–"
            out.append(
                f"| {v} | {statistics.mean(len(r['shelves']) for r in rows):.1f} | "
                f"{statistics.mean(sum(len(s['titles']) for s in r['shelves']) for r in rows):.0f} | "
                f"{statistics.mean(r['shelf_judge']['mean_fit'] for r in rows):.2f} | "
                f"{statistics.mean(r['shelf_judge']['mean_coherent'] for r in rows):.2f} | "
                f"{statistics.mean(r['shelf_judge']['share_misfit'] for r in rows):.0%} | {broad_text} | "
                f"{statistics.mean(r['shelf_judge']['breadth'] for r in rows):.2f} | "
                f"{statistics.mean(r['shelf_judge']['discovery'] for r in rows):.2f} |")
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
                r = await run_one(personas[pid], variant, catalog, tmdb, zai, signals[pid])
            except Exception as exc:  # a broken run is a result, not a crash
                r = {"persona": pid, "variant": variant, "error": f"{type(exc).__name__}: {exc}", "picks": [],
                     "persona_text": "", "cost": 0, "seconds": 0, "source": "", "tool_errors": []}
            spent += r["cost"]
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
            results.append(r)
            j = r.get("judge", {})
            sj = r.get("shelf_judge", {})
            print(f"{pid:16} {variant:8} {r.get('source', ''):7} picks={len(r['picks']):2} "
                  f"fit={j.get('mean_fit', '-')} shelves={len(r.get('shelves', []))} shelf_fit={sj.get('mean_fit', '-')} "
                  f"breadth={sj.get('breadth', '-')} ${r['cost']:.4f} {r['seconds']}s {r.get('error', '')} "
                  f"{r.get('ended', '')}", flush=True)

    # Variants run one after another per persona so model calls stay modest.
    for variant in variants:
        model, effort = variant_profile(variant)
        if model:
            # The reservation is three worst-case calls; the flagship needs more room.
            room = 0.2 if "flash" in model else 0.5
            os.environ["SPARROW_PROFILES"] = json.dumps({"recommender": {"model": model, "effort": effort,
                                                                         "max_dollars": room}})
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

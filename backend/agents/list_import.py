"""Bringing a list over: titles someone loves, has seen or wants to watch,
from a Letterboxd or IMDb export or pasted one per line. Nothing downloads:
each title becomes a mark on their taste (Loved, Seen, Didn't like, To
watch), the same as marking it on its page.

Plumbing, no model call: rows are read here and matched against the
catalogue (an IMDb id exactly; otherwise its search, by title and year).
"""

from __future__ import annotations

import asyncio
import csv
import io
import re
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

MOST = 5000  # rows read from one list
VERDICTS = ("liked", "seen", "disliked", "want")
STRENGTH = {"disliked": 3, "liked": 3, "seen": 1, "want": 0}  # which mark wins when a title is listed twice


@dataclass
class Row:
    title: str
    year: int = 0
    kind: str = ""  # movie | tv | "" (either)
    imdb: str = ""  # tt1234567
    verdict: str = "seen"
    at: float = 0.0  # when they watched or rated it, when the list says


def _when(text: str) -> float:
    text = (text or "").strip()[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").timestamp()
    except ValueError:
        return 0.0


def _year(text) -> int:
    match = re.search(r"\b(18|19|20)\d{2}\b", str(text or ""))
    return int(match.group()) if match else 0


def _stars(rating: str, scale: float) -> str:
    """A rating as a mark: the top of the scale is Loved, the bottom Didn't like."""
    try:
        value = float(rating) / scale
    except (TypeError, ValueError):
        return "seen"
    if value <= 0:
        return "seen"
    return "liked" if value >= 0.8 else "disliked" if value <= 0.4 else "seen"


def read(text: str, filename: str = "", verdict: str = "liked") -> list[Row]:
    """Rows from an export or a pasted list. ``verdict``: what pasted lines
    are (Loved, Seen or To watch); exports say for themselves."""
    text = (text or "").lstrip("﻿")
    name = (filename or "").lower()
    first = text.splitlines()[0] if text.strip() else ""
    header = {h.strip().lower() for h in next(csv.reader([first]), [])} if first else set()
    rows: list[Row] = []
    if {"name", "year"} <= header:  # Letterboxd: watched, ratings, diary, watchlist
        for r in csv.DictReader(io.StringIO(text)):
            r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
            if not r.get("name"):
                continue
            mark = "want" if "watchlist" in name else _stars(r.get("rating", ""), 5) if r.get("rating") else "seen"
            rows.append(Row(r["name"], _year(r.get("year")), "movie", "", mark,
                            _when(r.get("watched date") or r.get("date"))))
    elif "const" in header:  # IMDb: ratings, watchlist, a list
        for r in csv.DictReader(io.StringIO(text)):
            r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
            imdb = r.get("const", "")
            if not imdb.startswith("tt"):
                continue
            kind_text = r.get("title type", "").lower()
            if "episode" in kind_text or "game" in kind_text:
                continue  # an episode or a game isn't a title for For you
            kind = "tv" if "series" in kind_text or ("tv" in kind_text and "movie" not in kind_text) else \
                "movie" if kind_text else ""
            if "your rating" in r and r["your rating"]:
                mark = _stars(r["your rating"], 10)
            else:
                mark = "want" if "watchlist" in name or "position" in r else verdict
            rows.append(Row(r.get("title", ""), _year(r.get("year")), kind, imdb, mark,
                            _when(r.get("date rated") or r.get("created"))))
    else:  # one per line: "Heat (1995)", "Heat 1995", "Heat"
        for line in text.splitlines():
            line = line.strip().strip("-*•").strip()
            if not line or len(line) > 200:
                continue
            year = 0
            match = re.match(r"^(.*?)[\s,]*([(\[])?\b((?:18|19|20)\d{2})\b[)\]]?\s*$", line)
            # A trailing year, unless it's part of the name ("Blade Runner 2049").
            if match and match.group(1).strip() and (match.group(2) or int(match.group(3)) <= datetime.now().year + 1):
                line, year = match.group(1).strip(), int(match.group(3))
            rows.append(Row(line, year, "", "", verdict if verdict in VERDICTS else "liked"))
    return rows[:MOST]


def _close(name: str, wanted: str) -> bool:
    plain = lambda s: re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()  # noqa: E731
    a, b = plain(name), plain(wanted)
    return bool(a) and (a == b or a.startswith(b) or b.startswith(a))


async def match(catalog, row: Row) -> Optional[str]:
    """The catalogue key for a row: by IMDb id exactly, else the best search
    result of the right kind whose title and year agree."""
    if row.imdb:
        data = await catalog.get(f"/find/{row.imdb}", "search", external_source="imdb_id")
        for kind, field in (("movie", "movie_results"), ("tv", "tv_results")):
            if row.kind in ("", kind) and data.get(field):
                return f"{kind}:{data[field][0]['id']}"
        if not row.title:
            return None
    kinds = [row.kind] if row.kind else ["movie", "tv"]
    best = None
    for kind in kinds:
        params = {"query": row.title, "page": 1}
        if row.year:
            params["year" if kind == "movie" else "first_air_date_year"] = row.year
        data = await catalog.get(f"/search/{kind}", "search", **params)
        results = data.get("results") or []
        if not results and row.year:  # the list's year can be off by one (festival or local release)
            params.pop("year", None)
            params.pop("first_air_date_year", None)
            data = await catalog.get(f"/search/{kind}", "search", **params)
            results = [r for r in data.get("results") or []
                       if abs(_year(r.get("release_date") or r.get("first_air_date")) - row.year) <= 1]
        for r in results[:5]:
            name = r.get("title") or r.get("name") or ""
            if _close(name, row.title) or _close(r.get("original_title") or r.get("original_name") or "", row.title):
                votes = r.get("vote_count") or 0
                if best is None or votes > best[1]:
                    best = (f"{kind}:{r['id']}", votes)
                break
    return best[0] if best else None


async def match_all(catalog, rows: list[Row], progress=None, concurrency: int = 6) -> dict[str, Row]:
    """Every row matched, a few at a time: key -> the row (the strongest mark
    when a title is listed twice). ``progress(done, matched, missed)``."""
    limit = asyncio.Semaphore(concurrency)
    found: dict[str, Row] = {}
    missed: list[str] = []
    done = 0

    async def one(row):
        nonlocal done
        async with limit:
            try:
                key = await match(catalog, row)
            except Exception:  # one failed lookup isn't the list
                key = None
        done += 1
        if key:
            had = found.get(key)
            if had is None or STRENGTH[row.verdict] > STRENGTH[had.verdict]:
                found[key] = row
        else:
            missed.append(f"{row.title} ({row.year})" if row.year else row.title)
        if progress and done % 25 == 0:
            progress(done, len(found), missed)

    await asyncio.gather(*(one(r) for r in rows))
    if progress:
        progress(done, len(found), missed)
    return found


def default_time(now: Optional[float] = None) -> float:
    """When a list doesn't say: a while ago, so a long history doesn't count
    as this week's watching."""
    return (now or time.time()) - 120 * 86400

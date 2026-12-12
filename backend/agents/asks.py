"""Requests that wait for an administrator's OK.

Someone who can request but isn't an administrator (a requester) asks for a
film, or episodes of a series: nothing downloads until an administrator
approves it. Approving starts the request as theirs, with what they chose
(episodes, storage, quality, following new episodes); declining tells them,
with a reason if one is given. They can withdraw an ask while it waits, and
asking again for more episodes of the same series adds to the waiting ask.
An administrator's own requests start at once.

Following a series (collection care) is an administrator's to change, since
it downloads by itself; a requester's choice to follow comes with their ask.
"""

import asyncio
import json
import secrets
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .account_api import administrator

SHOWN = 30 * 86400  # Decided asks stay on the list this long.


def episodes_label(wanted):
    """S1 E1–E3, E5 · S2 E1: a short line for what episodes were asked for."""
    if not wanted:
        return ""
    parts = []
    for season in sorted(wanted, key=int):
        numbers = sorted(set(int(n) for n in wanted[season]))
        runs, start = [], None
        for i, n in enumerate(numbers):
            if start is None:
                start = n
            if i + 1 == len(numbers) or numbers[i + 1] != n + 1:
                runs.append(f"E{start}" if start == n else f"E{start}–E{n}")
                start = None
        parts.append(f"S{season} " + ", ".join(runs))
    return " · ".join(parts)


class Asks:
    def __init__(self, accounts):
        self.accounts = accounts
        self.lock = asyncio.Lock()
        with accounts.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS asks(id TEXT PRIMARY KEY, user_id TEXT NOT NULL,"
                " media_type TEXT NOT NULL, tmdb_id INTEGER NOT NULL, state TEXT NOT NULL,"
                " at REAL NOT NULL, data TEXT NOT NULL)"
            )

    def public(self, row):
        data = json.loads(row["data"])
        person = self.accounts.user(row["user_id"])
        request = data.get("request") or {}
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "by": person["name"] if person else "Someone",
            "media_type": row["media_type"],
            "tmdb_id": row["tmdb_id"],
            "state": row["state"],
            "at": row["at"],
            "title": data.get("title", ""),
            "year": data.get("year", ""),
            "poster_url": data.get("poster_url"),
            "episodes": episodes_label(request.get("wanted_episodes")),
            "wanted_episodes": request.get("wanted_episodes") or None,
            "following": request.get("monitoring") or "",
            "decided_at": data.get("decided_at"),
            "decided_by": data.get("decided_by", ""),
            "note": data.get("note", ""),
            "job_id": data.get("job_id", ""),
        }

    def get(self, ask_id):
        with self.accounts.connect() as db:
            return db.execute("SELECT * FROM asks WHERE id=?", (ask_id,)).fetchone()

    def ask(self, user, request, details):
        """Ask for a title (``request``: the request sheet's choices). More
        episodes of a series already waiting join that ask."""
        media_type, tmdb_id = request["media_type"], request["tmdb_id"]
        with self.accounts.connect() as db:
            rows = db.execute(
                "SELECT * FROM asks WHERE user_id=? AND media_type=? AND tmdb_id=? AND state='waiting'",
                (user["id"], media_type, tmdb_id),
            ).fetchall()
            same = next(
                (
                    r for r in rows
                    if (json.loads(r["data"])["request"].get("storage") or None)
                    == (request.get("storage") or None)
                ),
                None,
            )
            if same:
                data = json.loads(same["data"])
                merged = dict(data["request"])
                if media_type == "tv":
                    wanted = {s: set(e) for s, e in (merged.get("wanted_episodes") or {}).items()}
                    for season, episodes in (request.get("wanted_episodes") or {}).items():
                        wanted.setdefault(season, set()).update(episodes)
                    merged["wanted_episodes"] = {s: sorted(e) for s, e in wanted.items()}
                    # The latest sheet's choices (quality, following) stand.
                    for key in ("preferences", "monitoring"):
                        if request.get(key):
                            merged[key] = request[key]
                data["request"] = merged
                db.execute(
                    "UPDATE asks SET data=?, at=? WHERE id=?",
                    (json.dumps(data), time.time(), same["id"]),
                )
                ask_id = same["id"]
            else:
                ask_id = self._insert(db, user, request, details)
        return self.public(self.get(ask_id))

    def _insert(self, db, user, request, details):
        media_type, tmdb_id = request["media_type"], request["tmdb_id"]
        ask_id = secrets.token_hex(8)
        data = {
            "request": request,
            "title": details.get("title") or details.get("name") or "",
            "year": (details.get("release_date") or details.get("first_air_date") or "")[:4],
            "poster_url": details.get("poster_url"),
        }
        db.execute(
            "INSERT INTO asks VALUES (?, ?, ?, ?, 'waiting', ?, ?)",
            (ask_id, user["id"], media_type, tmdb_id, time.time(), json.dumps(data)),
        )
        return ask_id

    def visible(self, user):
        """Asks this person sees: an administrator every waiting ask and the
        recently decided; anyone else their own."""
        if user["role"] == "viewer":
            return []
        since = time.time() - SHOWN
        with self.accounts.connect() as db:
            if user["role"] == "admin":
                rows = db.execute(
                    "SELECT * FROM asks WHERE state='waiting' OR at>? ORDER BY at DESC",
                    (since,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM asks WHERE user_id=? AND (state='waiting' OR at>?) ORDER BY at DESC",
                    (user["id"], since),
                ).fetchall()
        return [self.public(r) for r in rows if r["state"] != "withdrawn"]

    def waiting_for(self, user, media_type, tmdb_id):
        return [
            a for a in self.visible(user)
            if a["state"] == "waiting" and a["media_type"] == media_type and a["tmdb_id"] == tmdb_id
        ]

    def decide(self, ask_id, state, by="", note="", job_id=""):
        with self.accounts.connect() as db:
            row = db.execute("SELECT data FROM asks WHERE id=?", (ask_id,)).fetchone()
            data = json.loads(row["data"])
            data.update(decided_at=time.time(), decided_by=by, note=note, job_id=job_id)
            db.execute(
                "UPDATE asks SET state=?, at=?, data=? WHERE id=?",
                (state, time.time(), json.dumps(data), ask_id),
            )
        return self.public(self.get(ask_id))


def install_asks(app, accounts, start):
    """``start(user, request)`` starts a request as that person (the same
    path an administrator's own request takes) and returns the job."""
    asks = Asks(accounts)
    app.state.asks = asks
    router = APIRouter(prefix="/api/v1")

    class Decline(BaseModel):
        model_config = ConfigDict(extra="forbid")
        note: str = Field(default="", max_length=300)

    def waiting(ask_id):
        row = asks.get(ask_id)
        if not row:
            raise HTTPException(404, "This request isn't here any more.")
        if row["state"] != "waiting":
            raise HTTPException(409, "This request was already answered.")
        return row

    @router.get("/asks")
    def listed(request: Request):
        user = request.state.user
        shown = asks.visible(user)
        return {"asks": shown, "waiting": sum(a["state"] == "waiting" for a in shown)}

    @router.post("/asks/{ask_id}/approve")
    async def approve(ask_id: str, request: Request):
        admin = administrator(request)
        async with asks.lock:
            row = waiting(ask_id)
            person = accounts.user(row["user_id"])
            if not person or person["disabled"]:
                raise HTTPException(409, "This person's account is off. Decline it instead.")
            body = json.loads(row["data"])["request"]
            try:
                job = await start(person, body)
            except HTTPException:
                raise
            except Exception as exc:  # The request couldn't start: say why, keep it waiting.
                raise HTTPException(422, str(exc)) from exc
            return asks.decide(ask_id, "approved", admin["name"], job_id=job.id)

    @router.post("/asks/{ask_id}/decline")
    async def decline(ask_id: str, body: Decline, request: Request):
        admin = administrator(request)
        async with asks.lock:
            waiting(ask_id)
            return asks.decide(ask_id, "declined", admin["name"], note=body.note.strip())

    @router.delete("/asks/{ask_id}")
    async def withdraw(ask_id: str, request: Request):
        user = request.state.user
        async with asks.lock:
            row = waiting(ask_id)
            if row["user_id"] != user["id"] and user["role"] != "admin":
                raise HTTPException(404, "This request isn't here any more.")
            return asks.decide(ask_id, "withdrawn", user["name"])

    app.include_router(router)
    return asks

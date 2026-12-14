"""Asking for a title.

Someone who can only watch (a child, say) asks for a film or series that
isn't here. The people who can request see the ask on the Guide, under
Coming up, and request it or say not now. Asking puts the title on the
asker's own list to watch, so it counts for their taste like the bookmark.
An ask closes by itself once the title is coming (anyone requested it) or
stored; nothing downloads until someone who can request asks for it.

Someone who sees only the titles an administrator allows (``approved_only``)
is answered differently: their ask stays open until the title is allowed to
them. A title that's stored or coming gets Allow; one that isn't, Request,
and an administrator's request made after they asked allows it to them.
"""

import logging
import time
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

log = logging.getLogger(__name__)

DECLINED_SHOWN = 30 * 86400  # how long the asker sees "Not now"


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    media_type: Literal["movie", "tv"]
    tmdb_id: int


class Answer(Ask):
    user_id: str  # who asked


class Asks:
    def __init__(self, accounts, storage, get_service, recs):
        self.accounts, self.storage, self.get_service, self.recs = accounts, storage, get_service, recs
        with accounts.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS asks(user_id TEXT NOT NULL, media_type TEXT NOT NULL,"
                " tmdb_id INTEGER NOT NULL, title TEXT NOT NULL, year TEXT NOT NULL DEFAULT '',"
                " poster_path TEXT NOT NULL DEFAULT '', state TEXT NOT NULL, at REAL NOT NULL,"
                " answered_by TEXT NOT NULL DEFAULT '', answered_at REAL NOT NULL DEFAULT 0,"
                " PRIMARY KEY(user_id, media_type, tmdb_id))"
            )

    # Answered by itself --------------------------------------------------------

    def settle(self):
        """Close open asks whose title is now stored where the asker can watch
        it, or requested (after they asked) into storage they can reach. For
        someone who sees only allowed titles: once it's allowed, or requested
        after they asked by an administrator (which allows it)."""
        with self.accounts.connect() as db:
            rows = db.execute("SELECT user_id, media_type, tmdb_id, at FROM asks WHERE state='open'").fetchall()
        if not rows:
            return
        users = {u["id"]: u for u in self.accounts.users()}
        service = self.get_service()
        jobs = [j for j in (service.store.get_jobs() if service else []) if j.tmdb_id]
        here: dict[str, dict] = {}
        done = []
        for row in rows:
            user = users.get(row["user_id"])
            if not user:
                continue
            if user["id"] not in here:
                here[user["id"]] = self.recs.household(user)
            key = f'{row["media_type"]}:{row["tmdb_id"]}'
            if key in here[user["id"]]:
                done.append((row["user_id"], row["media_type"], row["tmdb_id"]))
                continue
            after = [j for j in jobs if f"{j.media_type}:{j.tmdb_id}" == key and j.created_at >= row["at"]
                     and self.accounts.can_access(user, j.library_id)]
            if user.get("approved_only"):
                # Requested from their ask by an administrator: theirs once it lands.
                by = next((j.user_id for j in after if users.get(j.user_id, {}).get("role") == "admin"), None)
                if by:
                    self.accounts.allow(user["id"], [key], by)
                    done.append((row["user_id"], row["media_type"], row["tmdb_id"]))
            elif after:
                done.append((row["user_id"], row["media_type"], row["tmdb_id"]))
        if done:
            with self.accounts.connect() as db:
                db.executemany("UPDATE asks SET state='done', answered_at=? WHERE user_id=? AND media_type=? AND "
                               "tmdb_id=? AND state='open'", [(time.time(), *d) for d in done])

    # Reading -----------------------------------------------------------------

    def open_keys(self, user_id: str) -> set[str]:
        with self.accounts.connect() as db:
            rows = db.execute("SELECT media_type, tmdb_id FROM asks WHERE user_id=? AND state='open'",
                              (user_id,)).fetchall()
        return {f'{r["media_type"]}:{r["tmdb_id"]}' for r in rows}

    def visible(self, user: dict) -> list[dict]:
        """People who can request: everyone's open asks. Someone who can only
        watch: their own, open or turned down lately."""
        self.settle()
        names = {u["id"]: (u.get("name") or u.get("username") or "Someone") for u in self.accounts.users()}
        with self.accounts.connect() as db:
            if user["role"] == "viewer":
                rows = db.execute("SELECT * FROM asks WHERE user_id=? AND (state='open' OR (state='declined' AND "
                                  "answered_at>?)) ORDER BY at DESC", (user["id"], time.time() - DECLINED_SHOWN))
            else:
                rows = db.execute("SELECT * FROM asks WHERE state='open' ORDER BY at DESC")
            rows = rows.fetchall()
        from .recommendations import poster

        # An administrator answers asks from people who see only allowed
        # titles with Allow when the title is stored or coming.
        approved = {u["id"]: u for u in self.accounts.users() if u.get("approved_only")} \
            if user["role"] == "admin" else {}
        where = {uid: self.where(person) for uid, person in approved.items()
                 if any(r["user_id"] == uid for r in rows)}
        return [{
            "key": f'{r["media_type"]}:{r["tmdb_id"]}', "media_type": r["media_type"], "tmdb_id": r["tmdb_id"],
            "title": r["title"], "year": r["year"], "poster_url": poster(r["poster_path"]) if r["poster_path"] else None,
            "state": r["state"], "at": r["at"], "user_id": r["user_id"], "by": names.get(r["user_id"], "Someone"),
            "mine": r["user_id"] == user["id"],
            "allow": f'{r["media_type"]}:{r["tmdb_id"]}' in where.get(r["user_id"], set()),
        } for r in rows if r["user_id"] in names]

    def where(self, person: dict) -> set[str]:
        """Titles stored or coming in storage this person can reach, allowed
        to them or not (what an administrator could allow)."""
        try:
            with self.accounts.connect() as db:
                with_assets = {r["item_id"] for r in db.execute("SELECT DISTINCT item_id FROM assets")}
        except Exception:
            with_assets = set()
        out = {f"{i.media_type.value}:{i.tmdb_id}" for i in self.storage.get_library()
               if i.tmdb_id and i.id in with_assets
               and self.accounts.can_access(person, i.metadata.get("library_id", "local"))}
        from .models import JobStatus

        service = self.get_service()
        for j in service.store.get_jobs() if service else []:
            if j.tmdb_id and j.status in (JobStatus.ACTIVE, JobStatus.PAUSED) \
                    and self.accounts.can_access(person, j.library_id):
                out.add(f"{j.media_type}:{j.tmdb_id}")
        return out

    def close(self, user_id: str, keys, by: str):
        """Asks for these titles answered (an administrator allowed them)."""
        rows = []
        for key in keys:
            kind, _, number = key.partition(":")
            if kind in ("movie", "tv") and number.isdigit():
                rows.append((by, time.time(), user_id, kind, int(number)))
        if rows:
            with self.accounts.connect() as db:
                db.executemany("UPDATE asks SET state='done', answered_by=?, answered_at=? WHERE user_id=? AND "
                               "media_type=? AND tmdb_id=? AND state='open'", rows)

    # Changing ----------------------------------------------------------------

    async def ask(self, user: dict, body: Ask) -> dict:
        key = f"{body.media_type}:{body.tmdb_id}"
        if key in self.recs.household(user):
            raise HTTPException(409, "It's here already.")
        if key in self.recs.requested(user):
            raise HTTPException(409, "It's coming already.")
        t = self.recs.catalog.cached_title(key)
        if not t and self.recs._tmdb_key():
            t = await self.recs.catalog.title(key)
        if not t:
            raise HTTPException(404, "Sparrow couldn't find that title.")
        now = time.time()
        with self.accounts.connect() as db:
            db.execute(
                "INSERT INTO asks(user_id, media_type, tmdb_id, title, year, poster_path, state, at) "
                "VALUES (?,?,?,?,?,?,'open',?) ON CONFLICT(user_id, media_type, tmdb_id) DO UPDATE SET "
                "state='open', at=excluded.at, answered_by='', answered_at=0, title=excluded.title",
                (user["id"], body.media_type, body.tmdb_id, t.title, str(t.year or ""), t.poster_path or "", now))
            # On their list to watch, unless they've said where they are with it
            # already (a rating stays as it is).
            mark = db.execute("SELECT verdict, at, rating, rated_at FROM recommendation_feedback WHERE user_id=? "
                              "AND media_type=? AND tmdb_id=?", (user["id"], body.media_type, body.tmdb_id)).fetchone()
            from .recommendations import put_mark, split_mark

            status = split_mark(mark)[0] if mark else ""
            if status in ("", "removed", "dismiss"):
                put_mark(db, user["id"], body.media_type, body.tmdb_id, "want", at=now)
        log.info("Title asked for", extra={"user": user["id"], "title": key})
        return {"asked": True}

    def cancel(self, user: dict, body: Ask) -> bool:
        with self.accounts.connect() as db:
            gone = db.execute("DELETE FROM asks WHERE user_id=? AND media_type=? AND tmdb_id=? AND state!='done'",
                              (user["id"], body.media_type, body.tmdb_id)).rowcount
        return bool(gone)

    def decline(self, user: dict, body: Answer) -> bool:
        with self.accounts.connect() as db:
            changed = db.execute("UPDATE asks SET state='declined', answered_by=?, answered_at=? WHERE user_id=? AND "
                                 "media_type=? AND tmdb_id=? AND state='open'",
                                 (user["id"], time.time(), body.user_id, body.media_type, body.tmdb_id)).rowcount
        return bool(changed)


def install_asks(app, accounts, storage, get_service, recs, broadcast):
    asks = Asks(accounts, storage, get_service, recs)
    recs.asks = asks
    app.state.asks = asks
    router = APIRouter(prefix="/api/v1/asks")

    async def changed():
        await broadcast({"type": "asks_update", "data": {}})

    @router.get("")
    def list_asks(request: Request):
        return {"asks": asks.visible(request.state.user)}

    @router.post("")
    async def ask(body: Ask, request: Request):
        user = request.state.user
        if user["role"] != "viewer":
            raise HTTPException(403, "You can request it yourself.")
        result = await asks.ask(user, body)
        await changed()
        return {**result, "asks": asks.visible(user)}

    @router.post("/cancel")
    async def cancel(body: Ask, request: Request):
        if not asks.cancel(request.state.user, body):
            raise HTTPException(404, "You haven't asked for this.")
        await changed()
        return {"asks": asks.visible(request.state.user)}

    @router.post("/decline")
    async def decline(body: Answer, request: Request):
        user = request.state.user
        if user["role"] == "viewer":
            raise HTTPException(403, "Only people who can request answer these.")
        if not asks.decline(user, body):
            raise HTTPException(404, "That ask was answered already.")
        await changed()
        return {"asks": asks.visible(user)}

    app.include_router(router)
    return asks

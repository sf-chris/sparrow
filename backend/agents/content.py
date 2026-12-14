"""Saved titles, and what is stored for them.

Anything downloaded is saved. An administrator can remove a title's files
(all of it, or one season of a series) to free space: each file, the subtitle
files named after it and the playback copies made from it go, on the computer
holding them. The title stays saved, "not stored", until it is requested
again: a title with nothing left is kept here (kept_titles, per library) and
leaves the collection, so everything that reads the collection treats it as
not there, and a new request starts it afresh. Watch progress is kept.

Saved titles are the household's, not anyone's list: the Guide's collection
shows them as stored (the default), coming (a request is under way, by
anyone) or not stored (for people who can request). Each person's own list
(what they watch, rate and save) is recommendations.diary.
"""

import json
import logging
import sqlite3
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .account_api import administrator
from .moves import ACTIVE as MOVING
from .node_executor import NodeError

log = logging.getLogger(__name__)

def forget_asset(accounts, asset_id):
    """A removed copy leaves the catalogue. Watch progress is kept."""
    with accounts.connect() as db:
        db.execute("DELETE FROM assets WHERE id=?", (asset_id,))
        try:
            # Anyone watching it now: their stream ends.
            db.execute("UPDATE playback_sessions SET closed=1 WHERE asset_id=?", (asset_id,))
        except sqlite3.OperationalError:
            pass  # Playback not installed (tests): no streams to end.


class Kept:
    """Saved titles with nothing stored (see the module notes)."""

    def __init__(self, accounts):
        self.accounts = accounts
        with accounts.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS kept_titles(library_id TEXT NOT NULL,"
                " media_type TEXT NOT NULL, tmdb_id INTEGER NOT NULL, data TEXT NOT NULL,"
                " at REAL NOT NULL, PRIMARY KEY(library_id, media_type, tmdb_id))"
            )

    def keep(self, item, removed_by, size_bytes):
        record = {
            "title": item.title,
            "year": item.year,
            "poster_path": item.poster_path,
            "removed_at": time.time(),
            "removed_by": removed_by,
            "size_bytes": size_bytes,
        }
        with self.accounts.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO kept_titles VALUES (?, ?, ?, ?, ?)",
                (
                    item.metadata.get("library_id", "local"),
                    item.media_type.value,
                    item.tmdb_id,
                    json.dumps(record),
                    record["removed_at"],
                ),
            )

    def all(self, user):
        """Kept titles this person can see: key -> record (with ``at``)."""
        with self.accounts.connect() as db:
            rows = db.execute(
                "SELECT library_id,media_type,tmdb_id,data,at FROM kept_titles ORDER BY at DESC"
            ).fetchall()
        out = {}
        for row in rows:
            if not self.accounts.can_access(user, row["library_id"]):
                continue
            key = f'{row["media_type"]}:{row["tmdb_id"]}'
            out.setdefault(
                key,
                {
                    **json.loads(row["data"]),
                    "media_type": row["media_type"],
                    "tmdb_id": row["tmdb_id"],
                    "at": row["at"],
                },
            )
        return out

    def forget(self, user, media_type, tmdb_id):
        """Take a kept title off the list, in the libraries this person sees."""
        with self.accounts.connect() as db:
            rows = db.execute(
                "SELECT library_id FROM kept_titles WHERE media_type=? AND tmdb_id=?",
                (media_type, tmdb_id),
            ).fetchall()
            gone = 0
            for row in rows:
                if self.accounts.can_access(user, row["library_id"]):
                    db.execute(
                        "DELETE FROM kept_titles WHERE library_id=? AND media_type=? AND tmdb_id=?",
                        (row["library_id"], media_type, tmdb_id),
                    )
                    gone += 1
        return gone


def install_content(app, storage, accounts, nodes, catalogue, broadcast, get_service=None):
    kept = Kept(accounts)
    app.state.kept = kept
    router = APIRouter(prefix="/api/v1")

    class Remove(BaseModel):
        model_config = ConfigDict(extra="forbid")
        season: int | None = Field(default=None, ge=0, le=1000)

    @router.post("/items/{item_id}/remove-files")
    async def remove_files(item_id: str, body: Remove, request: Request):
        user = administrator(request)
        item = catalogue.item(user, item_id)
        if not item:
            raise HTTPException(404, "This title is not available to your account.")
        everything = catalogue.assets(None, item_id)
        chosen = [
            a for a in everything
            if body.season is None or (a.get("season") if a.get("season") is not None else 1) == body.season
        ]
        if not chosen:
            raise HTTPException(404, "Nothing is stored for this.")
        moves = getattr(request.app.state, "moves", None)
        if moves and any(m["state"] in MOVING for m in moves.list(item_id)):
            raise HTTPException(409, "This title is being moved. Remove its files once that's done.")
        computers = {n["id"]: n for n in nodes.list()}
        for asset in chosen:
            computer = computers.get(asset["node_id"])
            name = (computer or {}).get("name") or "The computer holding it"
            if not computer or not computer["online"]:
                raise HTTPException(409, f"{name} is off, so its files can't be removed now.")
            if not computer["capabilities"].get("media_remove"):
                raise HTTPException(
                    409, f"{name} needs Sparrow's latest update first. It updates itself within a few minutes."
                )
        removed, freed, failure = [], 0, None
        for asset in chosen:
            try:
                result = await nodes.execute(
                    asset["node_id"],
                    "remove_media",
                    {"root_id": asset["root_id"], "path": asset["path"], "version": asset["facts"]["version"]},
                    timeout=120,
                )
            except NodeError as exc:
                failure = str(exc)
                break
            forget_asset(accounts, asset["id"])
            removed.append(asset)
            freed += result.get("bytes") or asset["facts"].get("size_bytes", 0)
        left = catalogue.assets(None, item_id)
        if removed and not left:
            if item.tmdb_id:
                kept.keep(item, user["name"], freed)
            await storage.delete_library_item(item.id)
            await broadcast({"type": "library_removed", "data": {"id": item.id}})
        elif removed:
            # A series keeps its other seasons; the request agent's inventory
            # forgets the episodes that went, so they can be requested again.
            episodes = {k: dict(v) for k, v in (item.episodes or {}).items()}
            for asset in removed:
                season = episodes.get(str(asset.get("season")))
                if season is not None and asset.get("episode") is not None:
                    season.pop(str(asset["episode"]), None)
            await storage.update_library_item(
                item.id,
                episodes={k: v for k, v in episodes.items() if v},
                size_bytes=sum(a["facts"].get("size_bytes", 0) for a in left),
            )
            updated = storage.get_library_item(item.id)
            await broadcast({"type": "library_update", "data": updated.to_dict() if updated else {"id": item.id}})
        log.info(
            "Files removed",
            extra={
                "item": item.id,
                "removed": len(removed),
                "of": len(chosen),
                "freed": freed,
                "by": user["id"],
                **({"error": failure[:300]} if failure else {}),
            },
        )
        if failure:
            done = f" {len(removed)} of {len(chosen)} were removed before that." if removed else ""
            raise HTTPException(409, failure + done)
        return {"removed": len(removed), "freed_bytes": freed, "stored": len(left)}

    @router.get("/shelf")
    def shelf(request: Request):
        """The household's titles with nothing stored, beside the collection:
        coming (a request under way or paused, by anyone, in storage this
        person can see) and, for people who can request, not stored (their
        files were removed; request one to download it again)."""
        from .models import JobStatus
        from .recommendations import poster

        user = request.state.user
        try:
            with accounts.connect() as db:
                with_assets = {r["item_id"] for r in db.execute("SELECT DISTINCT item_id FROM assets")}
        except sqlite3.OperationalError:
            with_assets = set()
        stored = {f"{i.media_type.value}:{i.tmdb_id}" for i in storage.get_library()
                  if i.tmdb_id and i.id in with_assets and catalogue.visible_item(user, i)}
        service = get_service() if get_service else None
        coming, seen = [], set(stored)
        jobs = sorted(service.store.get_jobs() if service else [], key=lambda j: -j.updated_at)
        for job in jobs:
            key = f"{job.media_type}:{job.tmdb_id}"
            if job.status not in (JobStatus.ACTIVE, JobStatus.PAUSED) or not job.tmdb_id or key in seen \
                    or not accounts.can_see(user, job.library_id, key):
                continue
            seen.add(key)
            coming.append({"key": key, "media_type": job.media_type, "tmdb_id": job.tmdb_id, "title": job.title,
                           "year": str(job.year or ""), "poster_url": poster(job.poster_path) if job.poster_path else None,
                           "at": job.updated_at})
        not_stored = []
        if user["role"] != "viewer":
            for key, record in kept.all(user).items():
                if key in seen:
                    continue
                not_stored.append({"key": key, "media_type": record["media_type"], "tmdb_id": record["tmdb_id"],
                                   "title": record.get("title") or "", "year": str(record.get("year") or ""),
                                   "poster_url": poster(record["poster_path"]) if record.get("poster_path") else None,
                                   "at": record["at"]})
        return {"coming": coming, "not_stored": not_stored}

    @router.delete("/kept/{media_type}/{tmdb_id}")
    def take_off(media_type: str, tmdb_id: int, request: Request):
        """A saved title with nothing stored, off the list."""
        user = request.state.user
        if user["role"] == "viewer":
            raise HTTPException(403, "Ask someone who can request titles.")
        if not kept.forget(user, media_type, tmdb_id):
            raise HTTPException(404, "This title isn't saved.")
        return {"removed": True}

    app.include_router(router)
    return kept

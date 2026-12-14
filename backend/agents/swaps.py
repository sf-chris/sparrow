"""Swapping a stored film for a smaller copy.

An administrator asks for a smaller copy of a stored film, optionally naming
the copy they want. A request fetches it like any other, with a size limit
the stored copy fails and a minimum of the stored copy's picture quality, so
it is only complete once a smaller copy is verified and recorded. The Media
Agent publishes it beside the stored copy (the job's contract says which).

Once it is recorded, everyone's place carries over to it (scaled when the
running times differ slightly), then the stored copy goes the way "Remove
files" removes one: the file, the subtitle files named after it and its
playback copies. Never while someone is watching it (an open stream that
started or saved its place in the last 20 minutes): that waits until they
stop. A stored copy that isn't larger than the new one, or is of better
picture, is kept; so is one that changed since it was checked. Nothing is
removed before the new copy is verified.

The swap's own record lives in copy_swaps; what it replaces travels with the
request in its preference contract (job.preferences["replacing"]), which
older releases ignore, so rolling back leaves a plain request.
"""

import asyncio
import json
import logging
import secrets
import sqlite3
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .account_api import administrator
from .content import forget_asset
from .errors import ToolError
from .moves import ACTIVE as MOVING
from .node_executor import NodeError
from .tools import quality_rank

log = logging.getLogger(__name__)
WATCHING = 20 * 60  # A stream this recent means someone is watching now.
OPEN = ("fetching", "retiring")


def gigabytes(size):
    return f"{size / 1e9:.1f} GB"


class Swaps:
    def __init__(self, accounts, nodes, storage, catalogue, get_service, broadcast=None, moves=None):
        self.accounts, self.nodes, self.storage = accounts, nodes, storage
        self.catalogue, self.get_service, self.broadcast = catalogue, get_service, broadcast
        self.moves = moves
        self.wake = asyncio.Event()
        with accounts.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS copy_swaps(id TEXT PRIMARY KEY, item_id TEXT NOT NULL,"
                " job_id TEXT NOT NULL, state TEXT NOT NULL, data TEXT NOT NULL,"
                " created REAL NOT NULL, updated REAL NOT NULL)"
            )

    def attach(self, service):
        # The Media Agent's inventory tool reports each recorded copy here.
        service.toolbox.swaps = self

    def list(self, item_id):
        with self.accounts.connect() as db:
            rows = db.execute(
                "SELECT * FROM copy_swaps WHERE item_id=? ORDER BY created DESC LIMIT 20", (item_id,)
            ).fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(row):
        return {**json.loads(row["data"]), "id": row["id"], "item_id": row["item_id"],
                "job_id": row["job_id"], "state": row["state"], "updated": row["updated"]}

    def _save(self, swap_id, state, data):
        data = {k: v for k, v in data.items() if k not in ("id", "item_id", "job_id", "state", "updated")}
        with self.accounts.connect() as db:
            db.execute(
                "UPDATE copy_swaps SET state=?, data=?, updated=? WHERE id=?",
                (state, json.dumps(data), time.time(), swap_id),
            )

    async def start(self, user, item, release="", max_size_gb=None):
        if item.media_type.value != "movie":
            raise HTTPException(422, "Smaller copies are for films for now.")
        stored = [a for a in self.catalogue.assets(None, item.id) if a["state"] == "ready"]
        if not stored:
            raise HTTPException(409, "Nothing stored for this can be read right now.")
        if any(s["state"] in OPEN for s in self.list(item.id)):
            raise HTTPException(409, "A smaller copy is already on its way.")
        if self.moves and any(m["state"] in MOVING for m in self.moves.list(item.id)):
            raise HTTPException(409, "This title is being moved. Ask again once that's done.")
        service = self.get_service()
        from .models import JobStatus

        if any(
            j.tmdb_id == item.tmdb_id and j.media_type == "movie"
            and j.status in (JobStatus.ACTIVE, JobStatus.PAUSED)
            for j in service.store.get_jobs()
        ):
            raise HTTPException(409, "A request for this title is under way. Ask again once it's done.")
        for node_id in {a["node_id"] for a in stored}:
            node = next((n for n in self.nodes.list() if n["id"] == node_id), None)
            if node_id != "local" and not (node or {}).get("capabilities", {}).get("media_remove"):
                raise HTTPException(
                    409, "The computer holding it needs Sparrow's latest update first. It updates itself within a few minutes."
                )
        largest = max(stored, key=lambda a: a["facts"].get("size_bytes", 0))
        size = largest["facts"].get("size_bytes", 0)
        quality = largest["facts"].get("quality") or "720p"
        # Half the stored size unless they say; never 0, which means no limit.
        limit = max_size_gb or max(round(size / 2e9, 3), 0.001)
        if limit * 1e9 >= size:
            raise HTTPException(422, f"Choose a limit under the stored copy's {gigabytes(size)}.")
        library_id = item.metadata.get("library_id", "local")
        replacing = {
            "asset_ids": [a["id"] for a in stored],
            "paths": [a["path"] for a in stored],
            "size_bytes": size,
            "quality": quality,
            "release": release.strip()[:300],
        }
        if not any(
            (r["tmdb_id"], r["media_type"], r["node_id"]) == (item.tmdb_id, "movie", library_id)
            for r in service.curation.rows(user["id"])
        ):
            # A film found on disk was never requested: asking for a smaller
            # copy of it is that request (with their own settings, not this swap's).
            service.curation.record(
                user["id"], item.tmdb_id, "movie", library_id, {}, "", self.accounts.resolve(user["id"])
            )
        overrides = {"max_file_size_gb": limit, "prefer_smaller_files": True}
        if quality_rank(quality) >= quality_rank("480p"):
            overrides["min_quality"] = quality
        try:
            job = await service.create_job(
                item.tmdb_id,
                None,
                media_type="movie",
                origin="upgrade",
                user_id=user["id"],
                library_id=library_id,
                node_id="" if library_id == "local" else library_id,
                root_id=largest["root_id"],
                preference_overrides=overrides,
                replacing=replacing,
            )
        except (ValueError, ToolError) as exc:
            raise HTTPException(422, str(exc)) from exc
        swap_id = secrets.token_hex(8)
        data = {
            **replacing,
            "limit_gb": limit,
            "by": user["id"],
            "message": "Looking for a smaller copy.",
        }
        now = time.time()
        with self.accounts.connect() as db:
            db.execute(
                "INSERT INTO copy_swaps VALUES (?, ?, ?, ?, ?, ?, ?)",
                (swap_id, item.id, job.id, "fetching", json.dumps(data), now, now),
            )
        log.info("Smaller copy asked for", extra={"item": item.id, "job": job.id, "limit_gb": limit})
        return {**data, "id": swap_id, "job_id": job.id, "state": "fetching"}

    def arrived(self, job, asset_id):
        """The request recorded a verified copy: the stored one can go."""
        with self.accounts.connect() as db:
            row = db.execute(
                "SELECT * FROM copy_swaps WHERE job_id=? AND state='fetching'", (job.id,)
            ).fetchone()
        if not row:
            return
        data = json.loads(row["data"])
        data.update(new_asset=asset_id, message="Removing the larger copy once nobody is watching it.")
        self._save(row["id"], "retiring", data)
        self.wake.set()

    def watching(self, asset_id):
        cutoff = time.time() - WATCHING
        with self.accounts.connect() as db:
            try:
                return bool(db.execute(
                    "SELECT 1 FROM playback_sessions s WHERE s.asset_id=? AND s.closed=0 AND s.expires>? "
                    "AND (s.created>? OR EXISTS (SELECT 1 FROM watch_state w WHERE w.asset_id=s.asset_id "
                    "AND w.user_id=s.user_id AND w.updated>?))",
                    (asset_id, time.time(), cutoff, cutoff),
                ).fetchone())
            except sqlite3.OperationalError:
                return False  # Playback not installed (tests).

    def carry_progress(self, old, new):
        """Everyone's place in the old copy, in the new one."""
        ratio = 1.0
        old_length, new_length = old["facts"].get("duration") or 0, new["facts"].get("duration") or 0
        if old_length and new_length and 0.9 < new_length / old_length < 1.1:
            ratio = new_length / old_length
        with self.accounts.connect() as db:
            rows = db.execute("SELECT * FROM watch_state WHERE asset_id=?", (old["id"],)).fetchall()
            for row in rows:
                here = db.execute(
                    "SELECT updated FROM watch_state WHERE user_id=? AND asset_id=?",
                    (row["user_id"], new["id"]),
                ).fetchone()
                if here and here["updated"] >= row["updated"]:
                    continue  # They've already watched the new copy since.
                db.execute(
                    "INSERT OR REPLACE INTO watch_state VALUES (?, ?, ?, ?, ?, ?, '', 0)",
                    (row["user_id"], new["id"], row["position"] * ratio,
                     new_length or row["duration"], row["watched"], row["updated"]),
                )
        return len(rows)

    async def retire(self, row):
        data = dict(row)
        new = self.catalogue.asset(None, data["new_asset"])
        if not new:
            data["message"] = "The smaller copy is no longer stored, so the larger one was kept."
            self._save(row["id"], "kept", data)
            return
        removed = set(data.get("removed") or [])
        for asset_id in data["asset_ids"]:
            if asset_id in removed or asset_id == new["id"]:
                continue
            old = self.catalogue.asset(None, asset_id)
            if not old:
                removed.add(asset_id)
                continue
            if new["facts"].get("size_bytes", 0) >= old["facts"].get("size_bytes", 0) or quality_rank(
                new["facts"].get("quality")
            ) < quality_rank(old["facts"].get("quality")):
                data["message"] = "The new copy isn't smaller at the same picture, so the stored one was kept."
                self._save(row["id"], "kept", data)
                return
            if old["state"] != "ready":
                data["message"] = "Removes the larger copy when the computer holding it is back."
                self._save(row["id"], "retiring", data)
                return
            if self.watching(asset_id):
                data["message"] = "Removes the larger copy once nobody is watching it."
                self._save(row["id"], "retiring", data)
                return
            carried = self.carry_progress(old, new)
            try:
                result = await self.nodes.execute(
                    old["node_id"],
                    "remove_media",
                    {"root_id": old["root_id"], "path": old["path"], "version": old["facts"]["version"]},
                    timeout=120,
                )
            except NodeError as exc:
                if "changed" in str(exc):
                    data["message"] = "The larger copy changed after it was checked, so it was kept."
                    self._save(row["id"], "kept", data)
                    return
                raise
            forget_asset(self.accounts, asset_id)
            removed.add(asset_id)
            data["removed"] = sorted(removed)
            data["freed_bytes"] = data.get("freed_bytes", 0) + (
                result.get("bytes") or old["facts"].get("size_bytes", 0)
            )
            log.info("Larger copy removed", extra={"item": row["item_id"], "asset": asset_id,
                                                    "carried": carried, "freed": result.get("bytes")})
        item = self.storage.get_library_item(row["item_id"])
        if item:
            await self.storage.update_library_item(item.id, size_bytes=new["facts"].get("size_bytes", 0))
            if self.broadcast:
                updated = self.storage.get_library_item(item.id)
                await self.broadcast({"type": "library_update", "data": updated.to_dict()})
        data["message"] = f"Swapped: {gigabytes(new['facts'].get('size_bytes', 0))} now, " \
                          f"{gigabytes(data.get('freed_bytes', 0))} freed."
        self._save(row["id"], "done", data)

    async def run_pending(self):
        from .models import JobStatus

        with self.accounts.connect() as db:
            rows = db.execute(
                "SELECT * FROM copy_swaps WHERE state IN ('fetching', 'retiring') ORDER BY created"
            ).fetchall()
        service = self.get_service()
        for raw in rows:
            row = self._row(raw)
            if row["state"] == "fetching":
                job = service.store.get_job(row["job_id"]) if service else None
                if job is None or job.status not in (JobStatus.ACTIVE, JobStatus.PAUSED):
                    row["message"] = "The request ended without a smaller copy, so the stored one was kept."
                    self._save(row["id"], "ended", row)
                continue
            try:
                await self.retire(row)
            except (NodeError, OSError) as exc:
                row["message"] = f"Will try again shortly: {exc}"
                self._save(row["id"], "retiring", row)
                log.warning("copy swap %s paused: %s", row["id"], exc)

    async def loop(self):
        while True:
            self.wake.clear()
            try:
                await self.run_pending()
            except Exception:  # One swap never stops the others for good.
                log.exception("copy swaps failed")
            try:
                await asyncio.wait_for(self.wake.wait(), 60)
            except asyncio.TimeoutError:
                pass


def install_swaps(app, accounts, nodes, storage, catalogue, get_service, broadcast=None):
    swaps = Swaps(accounts, nodes, storage, catalogue, get_service, broadcast,
                  getattr(app.state, "moves", None))
    router = APIRouter(prefix="/api/v1")

    class Ask(BaseModel):
        model_config = ConfigDict(extra="forbid")
        release: str = Field(default="", max_length=300)
        max_size_gb: float | None = Field(default=None, gt=0, le=1000)

    @router.get("/items/{item_id}/smaller-copy")
    def listing(item_id: str, request: Request):
        administrator(request)
        return swaps.list(item_id)

    @router.post("/items/{item_id}/smaller-copy")
    async def start(item_id: str, body: Ask, request: Request):
        user = administrator(request)
        item = catalogue.item(user, item_id)
        if not item:
            raise HTTPException(404, "This title is not available to your account.")
        return await swaps.start(user, item, body.release, body.max_size_gb)

    app.include_router(router)
    return swaps

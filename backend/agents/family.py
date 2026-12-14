"""The family's titles: what someone who sees only allowed titles may watch.

An administrator marks a person (watch only) as seeing only the titles they
allow (``users.approved_only``). Those people see a stored title only once
it's allowed to them (``title_allowed``, keyed like ``Accounts.title_key``),
everywhere: the catalogue, title pages, playback, For you, the shelf, search.
The check itself is ``Accounts.can_see`` (and ``Catalogue.visible_item`` /
``assets`` / ``can_watch``, which use it); this module is the administrator's
side: Settings › Family lists each such person with their asks and the
home library's titles, and a title page says who can watch it.
"""

from __future__ import annotations

import logging
import sqlite3

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .account_api import administrator
from .accounts import item_key

log = logging.getLogger(__name__)


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    add: list[str] = Field(default_factory=list, max_length=5000)
    remove: list[str] = Field(default_factory=list, max_length=5000)


class Access(BaseModel):
    """One title: who of the people who see only allowed titles may watch it."""

    model_config = ConfigDict(extra="forbid")
    key: str = Field(min_length=3, max_length=80)
    people: dict[str, bool] = Field(max_length=200)


def valid_key(key: str) -> bool:
    kind, _, rest = key.partition(":")
    return (kind in ("movie", "tv") and rest.isdigit()) or (kind == "item" and 0 < len(rest) <= 64)


class Family:
    def __init__(self, accounts, storage, asks=None):
        self.accounts, self.storage, self.asks = accounts, storage, asks

    def people(self) -> list[dict]:
        """People who see only the titles an administrator allows."""
        return [u for u in self.accounts.users() if u.get("approved_only") and not u["disabled"]]

    def stored(self) -> list[dict]:
        """Every title with something stored, once a title (the household's
        view: an administrator chooses among them)."""
        from .product_api import image_url

        try:
            with self.accounts.connect() as db:
                with_assets = {r["item_id"] for r in db.execute("SELECT DISTINCT item_id FROM assets")}
        except sqlite3.OperationalError:
            with_assets = set()
        out: dict[str, dict] = {}
        for item in self.storage.get_library():
            if item.id not in with_assets:
                continue
            key = item_key(item)
            out.setdefault(key, {
                "key": key, "media_type": item.media_type.value, "tmdb_id": item.tmdb_id,
                "item_id": item.id, "title": item.title, "year": item.year,
                "poster_url": image_url(item.poster_path),
                "library_id": item.metadata.get("library_id", "local"), "added_at": item.added_at,
            })
        return sorted(out.values(), key=lambda t: t["title"].casefold())

    def overview(self, admin: dict) -> dict:
        asks = [a for a in (self.asks.visible(admin) if self.asks else []) if a["state"] == "open"]
        return {
            "people": [{
                "id": u["id"], "name": u.get("name") or u["username"], "username": u["username"],
                "library_scope": u["library_scope"],
                "allowed": self.accounts.allowed_titles(u["id"]),
                "asks": [a for a in asks if a["user_id"] == u["id"]],
            } for u in self.people()],
            "titles": self.stored(),
        }

    def person(self, user_id: str) -> dict:
        user = self.accounts.user(user_id)
        if not user or not user.get("approved_only"):
            raise HTTPException(404, "This person sees everything their storage holds. Change that in People.")
        return user

    def change(self, admin: dict, user_id: str, add: list[str], remove: list[str]) -> dict:
        self.person(user_id)
        add = [k for k in add if valid_key(k)]
        remove = [k for k in remove if valid_key(k) and k not in add]
        if add:
            self.accounts.allow(user_id, add, admin["id"])
            if self.asks:
                self.asks.close(user_id, add, admin["id"])
        if remove:
            self.accounts.disallow(user_id, remove)
        log.info("Allowed titles changed", extra={"user": user_id, "added": len(add), "removed": len(remove)})
        return {"allowed": self.accounts.allowed_titles(user_id)}

    def access(self, key: str) -> list[dict]:
        return [{
            "id": u["id"], "name": u.get("name") or u["username"],
            "allowed": key in self.accounts.allowed_titles(u["id"]),
        } for u in self.people()]


def install_family(app, accounts, storage, broadcast, asks=None):
    family = Family(accounts, storage, asks)
    app.state.family = family
    router = APIRouter(prefix="/api/v1/admin")

    async def changed():
        await broadcast({"type": "asks_update", "data": {}})
        await broadcast({"type": "library_update", "data": {}})

    @router.get("/family")
    def overview(request: Request):
        return family.overview(administrator(request))

    @router.put("/family/{user_id}")
    async def change(user_id: str, body: Change, request: Request):
        result = family.change(administrator(request), user_id, body.add, body.remove)
        await changed()
        return result

    @router.get("/access")
    def access(request: Request, key: str):
        administrator(request)
        if not valid_key(key):
            raise HTTPException(422, "Choose a title.")
        return {"people": family.access(key)}

    @router.put("/access")
    async def set_access(body: Access, request: Request):
        admin = administrator(request)
        if not valid_key(body.key):
            raise HTTPException(422, "Choose a title.")
        known = {u["id"] for u in family.people()}
        for user_id, allowed in body.people.items():
            if user_id not in known:
                raise HTTPException(404, "That person sees everything their storage holds.")
            family.change(admin, user_id, [body.key] if allowed else [], [] if allowed else [body.key])
        await changed()
        return {"people": family.access(body.key)}

    app.include_router(router)
    return family

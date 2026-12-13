"""Household-facing API: scoped catalogue, exact requests and clear recovery."""

import asyncio
import logging
from dataclasses import replace
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Query
from pydantic import BaseModel, ConfigDict, Field

from .account_api import administrator
from .catalogue import Catalogue
from .models import JobStatus, Event, SessionStatus, CaseState
from .node_executor import NodeError
from .runtime import ToolError
from ..configuration import (
    apply_config_update, public_config, settle_media_folders, suggested_media_folders,
)
from ..models import DownloadStatus, SparrowConfig
from ..services.library_view import build_library_view

log = logging.getLogger(__name__)


def transfer_summary(downloads):
    """A request's downloads as one plain reading for the app (no names,
    hashes or peer counts): downloading, paused, checking (landed and being
    verified) or done. None while there is nothing downloading yet."""
    current = [d for d in downloads if d.status != DownloadStatus.ERROR]
    if not current:
        return None
    unfinished = [d for d in current if d.status != DownloadStatus.ORGANIZED]
    if not unfinished:
        return {"state": "done", "progress": 1.0, "eta_seconds": -1, "speed": 0}
    moving = [
        d
        for d in unfinished
        if d.status in (DownloadStatus.QUEUED, DownloadStatus.DOWNLOADING)
    ]
    if moving:
        state = "downloading"
    elif any(d.status == DownloadStatus.PAUSED for d in unfinished):
        state = "paused"
    else:
        state = "checking"
    etas = [d.eta_seconds for d in moving if (d.eta_seconds or 0) > 0]
    return {
        "state": state,
        "progress": round(
            sum(min(1.0, max(0.0, d.progress or 0.0)) for d in unfinished)
            / len(unfinished),
            3,
        ),
        "eta_seconds": max(etas) if etas else -1,
        "speed": sum(d.download_speed or 0 for d in moving),
    }

def image_url(path, size="w500"):
    if not path:
        return None
    if path.startswith(("https://", "http://", "/art/")):
        return path
    return f"https://image.tmdb.org/t/p/{size}{path}" if path.startswith("/") else None


def install_product(app, storage, accounts, nodes, get_service):
    from .operations import install_operations

    install_operations(app, storage)
    from .onboarding import install_onboarding

    install_onboarding(app, storage, nodes)
    from .downloader_setup import install_downloader_setup

    install_downloader_setup(app, storage)
    catalogue = Catalogue(storage, nodes)
    from . import title_index
    from ..configuration import effective_tmdb_key

    titles = title_index.install(
        title_index.TitleSearch(storage.data_dir, lambda: effective_tmdb_key(storage.get_config()))
    )
    router = APIRouter(prefix="/api/v1")
    job_lock = asyncio.Lock()

    def jobs(user):
        service = get_service()
        if not service:
            return []
        return [
            j
            for j in service.store.get_jobs()
            if (user["role"] == "admin" or j.user_id == user["id"])
            and accounts.can_access(user, j.library_id)
        ]

    def job_for(user, job_id):
        job = next((j for j in jobs(user) if j.id == job_id), None)
        if not job:
            raise HTTPException(404, "Request not found.")
        return job

    async def credits(media_type, tmdb_id, details):
        """Cast and crew, fetched once per title and kept with its details.
        A series uses its whole-run cast (plain credits list only the latest
        season's)."""
        if (details.get("credits") or {}).get("v") == 3 or details.get("cached"):
            return details
        path = "aggregate_credits" if media_type == "tv" else "credits"
        try:
            found = await get_service().toolbox.tmdb_get(f"/{media_type}/{tmdb_id}/{path}")
        except (ToolError, AttributeError):
            return details
        current = catalogue.cached_title(media_type, tmdb_id) or details
        current["credits"] = {
            "v": 3,
            "cast": [
                {
                    "name": c.get("name", ""),
                    "character": c.get("character")
                    or ((c.get("roles") or [{}])[0].get("character") or ""),
                    "photo": c.get("profile_path") or "",
                }
                for c in found.get("cast", [])[:16]
            ],
            "directors": [
                c.get("name", "") for c in found.get("crew", []) if c.get("job") == "Director"
            ][:3],
        }
        return catalogue.cache_title(media_type, tmdb_id, current)

    async def title(media_type, tmdb_id):
        if media_type not in ("movie", "tv"):
            raise HTTPException(422, "Choose a movie or TV show.")
        cached = catalogue.cached_title(media_type, tmdb_id)
        if cached:
            return await credits(media_type, tmdb_id, cached)
        service = get_service()
        if not service:
            raise HTTPException(503, "Sparrow is still starting. Try again shortly.")
        try:
            details = await service.toolbox.tmdb_get(f"/{media_type}/{tmdb_id}")
            return await credits(
                media_type, tmdb_id, catalogue.cache_title(media_type, tmdb_id, details)
            )
        except ToolError as exc:
            # Existing local metadata is sufficient to browse and watch during an outage.
            item = next(
                (
                    i
                    for i in storage.get_library()
                    if i.tmdb_id == tmdb_id and i.media_type.value == media_type
                ),
                None,
            )
            if item:
                return {
                    "id": tmdb_id,
                    "title": item.title,
                    "name": item.title,
                    "overview": item.overview,
                    "poster_path": item.poster_path,
                    "backdrop_path": item.backdrop_path,
                    "seasons": [
                        {
                            "season_number": int(s),
                            "episode_count": max(map(int, eps), default=0),
                        }
                        for s, eps in item.episodes.items()
                    ],
                    "cached": True,
                }
            raise HTTPException(
                503,
                "Title information is unavailable. Check the catalogue connection in Server settings.",
            ) from exc

    def serialize_item(user, item):
        assets = catalogue.assets(user, item.id)
        ready = [a for a in assets if a["state"] == "ready"]
        subtitles = getattr(app.state, "subtitles", None)
        preferences = accounts.resolve(user["id"])["values"]
        subtitle_pending = bool(
            ready
            and preferences["require_subtitles"]
            and (
                not subtitles
                or any(
                    not subtitles.satisfies(user, a["id"], preferences) for a in ready
                )
            )
        )
        return {
            "id": item.id,
            "title": item.title,
            "media_type": item.media_type.value,
            "tmdb_id": item.tmdb_id,
            "year": item.year,
            "overview": item.overview,
            "poster_url": image_url(item.poster_path),
            "backdrop_url": image_url(item.backdrop_path, "w1280"),
            "library_id": item.metadata.get("library_id", "local"),
            "state": (
                "subtitles_pending"
                if subtitle_pending
                else "ready" if ready else "unavailable" if assets else "verifying"
            ),
            "ready_count": len(ready),
            "assets": assets,
            "size_bytes": item.size_bytes,
        }

    @router.get("/suggest")
    async def suggest(
        request: Request, q: str = Query(min_length=1, max_length=500), wide: bool = False
    ):
        """Find's titles: the title index at every keystroke; ``more`` asks for
        a ``wide`` follow-up that adds the live catalogue's matches."""
        if not titles.tmdb_key():
            raise HTTPException(
                503, "Connect TMDB in Server settings to search for titles."
            )
        try:
            return await titles.suggest(q, wide=wide, user=request.state.user)
        except Exception as exc:
            raise HTTPException(
                503,
                "Title search is unavailable. Check the catalogue connection and try again.",
            ) from exc

    class Within(BaseModel):
        q: str = Field(min_length=1, max_length=200)
        keys: list[str] = Field(max_length=5000)

    @router.post("/suggest/within")
    async def suggest_within(body: Within):
        """The Library's search: which of its titles the words find, by Find's
        own matching (names with typos and spacing, then people, studios, film
        series, genres and years). Without the title index, nothing: the page
        keeps its own plain match."""
        keys = []
        for key in body.keys:
            kind, _, number = key.partition(":")
            if kind in ("movie", "tv") and number.isdigit():
                keys.append((kind, int(number)))
        try:
            return await asyncio.to_thread(titles.within, body.q, keys)
        except Exception as exc:
            log.info("Library search unavailable: %s", exc)
            return {"keys": [], "why": {}}

    @router.get("/suggest/section")
    async def suggest_section(
        request: Request, key: str = Query(min_length=1, max_length=300),
        sort: str = Query("", pattern="^(|for_you|popular|rating|newest)$"),
    ):
        """One of Find's sections (a person, a studio, "80s sci-fi") in full."""
        found = await asyncio.to_thread(titles.section, key, sort, request.state.user)
        if not found:
            raise HTTPException(404, "Nothing to show for that.")
        return found

    @router.get("/catalogue")
    def library(request: Request, q: str = "", media_type: str = "", state: str = ""):
        user = request.state.user
        items = [
            serialize_item(user, i)
            for i in storage.get_library()
            if catalogue.visible_item(user, i)
        ]
        return [
            i
            for i in items
            if (not q or q.casefold() in i["title"].casefold())
            and (not media_type or media_type == i["media_type"])
            and (not state or state == i["state"])
        ]

    @router.get("/items/{item_id}")
    def item_detail(item_id: str, request: Request):
        item = catalogue.item(request.state.user, item_id)
        if not item:
            raise HTTPException(404, "This title is not available to your account.")
        return serialize_item(request.state.user, item)

    @router.get("/titles/{media_type}/{tmdb_id}")
    async def title_detail(
        media_type: Literal["movie", "tv"], tmdb_id: int, request: Request
    ):
        details = await title(media_type, tmdb_id)
        user = request.state.user
        items = [
            serialize_item(user, i)
            for i in storage.get_library()
            if i.tmdb_id == tmdb_id
            and i.media_type.value == media_type
            and catalogue.visible_item(user, i)
        ]
        by_job = {}
        for download in storage.get_all_downloads():
            by_job.setdefault(download.metadata.get("job_id"), []).append(download)
        if media_type == "tv":
            # Episode names for the seasons here, fetched once and kept.
            known = details.get("episodes_by_season") or {}
            owned = {
                a["season"]
                for i in items
                for a in i["assets"]
                if a.get("season") is not None and str(a["season"]) not in known
            }
            for season in sorted(owned)[:4]:
                try:
                    await season_detail(tmdb_id, season, request)
                except HTTPException:
                    break
            if owned:
                details = catalogue.cached_title("tv", tmdb_id) or details
        return {
            "tmdb_id": tmdb_id,
            "media_type": media_type,
            "title": details.get("title") or details.get("name"),
            "year": (
                details.get("release_date") or details.get("first_air_date") or ""
            )[:4],
            "overview": details.get("overview", ""),
            "poster_url": image_url(details.get("poster_path")),
            "backdrop_url": image_url(details.get("backdrop_path"), "w1280"),
            "seasons": [
                s for s in details.get("seasons", []) if s.get("season_number", 0) >= 0
            ],
            "runtime": details.get("runtime"),
            "genres": [g.get("name", "") for g in details.get("genres", [])][:3],
            "cast": [
                {
                    "name": c["name"],
                    "character": c.get("character", ""),
                    "photo_url": image_url(c.get("photo"), "w185"),
                }
                for c in (details.get("credits") or {}).get("cast", [])
            ][:16],
            # Series list their creators; films their directors.
            "makers": [c.get("name", "") for c in details.get("created_by", [])][:3]
            or (details.get("credits") or {}).get("directors", []),
            "episode_names": {
                f"{season}:{e.get('episode_number')}": e.get("name", "")
                for season, episodes in (details.get("episodes_by_season") or {}).items()
                for e in episodes
                if e.get("name")
            },
            "items": items,
            # Saved, with nothing stored (its files were removed): when, and how much.
            "kept": (
                None
                if items or not getattr(request.app.state, "kept", None)
                else request.app.state.kept.all(user).get(f"{media_type}:{tmdb_id}")
            ),
            "jobs": [
                {**public_job(j, by_job.get(j.id, [])), "requested_by": requester(j)}
                for j in jobs(user)
                if j.tmdb_id == tmdb_id and j.media_type == media_type
            ],
            "preferences": accounts.resolve(user["id"]),
        }

    @router.get("/titles/tv/{tmdb_id}/seasons/{season}")
    async def season_detail(tmdb_id: int, season: int, request: Request):
        details = await title("tv", tmdb_id)
        cached = details.get("episodes_by_season", {}).get(str(season))
        if cached:
            return cached
        try:
            result = await get_service().toolbox.tmdb_get(
                f"/tv/{tmdb_id}/season/{season}"
            )
            # Re-read before merging so another season response cannot be overwritten.
            details = catalogue.cached_title("tv", tmdb_id) or details
            details.setdefault("episodes_by_season", {})[str(season)] = result.get(
                "episodes", []
            )
            catalogue.cache_title("tv", tmdb_id, details)
            return result.get("episodes", [])
        except ToolError as exc:
            raise HTTPException(
                503,
                "Episode information is unavailable. Existing episodes remain playable.",
            ) from exc

    def requester(job):
        person = accounts.user(job.user_id) if job.user_id else None
        return person["name"] if person else ""

    def picked(download):
        """What a request's download is fetching, for its info panel: the copy's
        name and the files chosen from it (not a primary surface)."""
        selection = download.metadata.get("selection") or {}
        return {
            "id": download.id,
            "name": download.name,
            "quality": download.quality,
            "status": download.status.value,
            "progress": download.progress,
            "size_bytes": download.size_bytes,
            "added_at": download.added_at,
            "files": [f.rsplit("/", 1)[-1] for f in selection.get("files", [])][:20],
            "skipped": selection.get("skipped", 0),
            "selected_bytes": selection.get("bytes", 0),
            "reused": bool(download.metadata.get("previous_job_id")),
        }

    def public_job(job, downloads):
        value = job.to_dict()
        value["transfer"] = transfer_summary(downloads)
        session = get_service().store.get_session(job.session_id)
        if (
            job.status == JobStatus.ACTIVE
            and session
            and session.status == SessionStatus.HIBERNATING
            and (
                session.outcome
                in (
                    CaseState.NEEDS_INPUT,
                    CaseState.BUDGET_LIMITED,
                    CaseState.FAILED,
                )
                or any(
                    word in session.wake_reason.lower()
                    for word in ("limit", "budget", "reasoning service", "error")
                )
            )
        ):
            value["state_line"] = session.wake_reason
            value["needs_attention"] = True
        return value

    @router.get("/jobs")
    def list_jobs(request: Request):
        by_job = {}
        for download in storage.get_all_downloads():
            by_job.setdefault(download.metadata.get("job_id"), []).append(download)
        return [
            public_job(job, by_job.get(job.id, []))
            for job in jobs(request.state.user)
        ]

    @router.get("/jobs/{job_id}")
    def job_detail(job_id: str, request: Request):
        job = job_for(request.state.user, job_id)
        own = [
            d for d in storage.get_all_downloads() if d.metadata.get("job_id") == job.id
        ]
        return {
            "job": {**public_job(job, own), "requested_by": requester(job)},
            "journal": [j.to_dict() for j in get_service().store.get_journal(job.id)],
            "downloads": [
                {**picked(d), "error": d.error_message, "updated": d.stats_updated_at}
                for d in own
            ],
        }

    class Input(BaseModel):
        model_config = ConfigDict(extra="forbid")

    class NewJob(Input):
        tmdb_id: int = Field(gt=0)
        media_type: Literal["movie", "tv"]
        wanted_episodes: dict[str, list[int]] | None = None
        preferences: dict = Field(default_factory=dict)
        # A computer (older clients); storage also takes auto, a pool or a disk.
        node_id: str | None = None
        storage: str | None = Field(default=None, max_length=100)
        monitoring: Literal["", "exact", "keep_current", "seasons", "backfill"] = ""

    @router.post("/jobs")
    async def create_job(body: NewJob, request: Request):
        user = request.state.user
        if user["role"] not in ("admin", "requester"):
            raise HTTPException(
                403, "Your account can watch; ask an administrator for request access."
            )
        storage_choice = body.storage or body.node_id
        computer = (storage_choice or "").partition("/")[0]
        if storage_choice and ":" not in storage_choice and computer not in ("auto", "ask"):
            if not accounts.can_access(user, computer):
                raise HTTPException(
                    403, "This storage destination is not available to your account."
                )
            node = nodes.info(computer)
            if not node or node["disabled"]:
                raise HTTPException(422, "Choose a paired storage destination.")
        overrides = dict(body.preferences)
        if storage_choice:
            overrides["storage"] = storage_choice
        async with job_lock:
            try:
                job = await get_service().create_job(
                    body.tmdb_id,
                    body.wanted_episodes,
                    media_type=body.media_type,
                    user_id=user["id"],
                    preference_overrides=overrides,
                    monitoring=body.monitoring,
                    library_id=None,
                )
            except (ValueError, ToolError) as exc:
                raise HTTPException(422, str(exc)) from exc
        return job.to_dict()

    @router.post("/jobs/{job_id}/{action}")
    async def control(
        job_id: str,
        action: Literal["pause", "resume", "cancel", "retry"],
        request: Request,
    ):
        job = job_for(request.state.user, job_id)
        if request.state.user["role"] not in ("admin", "requester"):
            raise HTTPException(403, "Request access is required.")
        service = get_service()
        method = {
            "pause": service.pause_job,
            "resume": service.resume_job,
            "cancel": service.cancel_job,
            "retry": service.resume_job,
        }[action]
        return (await method(job.id)).to_dict()

    class Restore(Input):
        storage: str = Field(min_length=1, max_length=100)

    @router.post("/jobs/{job_id}/storage")
    async def restore(job_id: str, body: Restore, request: Request):
        """Another disk on the same computer: its downloads stay usable there."""
        job = job_for(request.state.user, job_id)
        if request.state.user["role"] not in ("admin", "requester"):
            raise HTTPException(403, "Request access is required.")
        node_id, _, root_id = body.storage.partition("/")
        service = get_service()
        disk = next(
            (d for d in service.placement.disks() if d["key"] == body.storage), None
        )
        if not disk or node_id != (job.node_id or "local"):
            raise HTTPException(
                422, "Choose another disk on the computer already downloading this."
            )
        if job.status not in (JobStatus.ACTIVE, JobStatus.PAUSED):
            raise HTTPException(422, "This request has finished.")
        was_paused = job.status == JobStatus.PAUSED
        job = await service.pause_job(job.id)
        job.root_id = "" if root_id == "library" else root_id
        job.placement = f"On {disk['name']}, as chosen."
        job.state_line = "Storage changed."
        service.store.save_job(job)
        return (job if was_paused else await service.resume_job(job.id)).to_dict()

    class Scan(Input):
        node_id: str = "local"
        root_id: str = Field(default="library", pattern=r"^library(-\d{1,2})?$")
        path: str = ""

    class Selection(Input):
        id: str
        title: str = Field(default="", max_length=300)
        tmdb_id: int | None = Field(default=None, gt=0)
        media_type: Literal["movie", "tv"]
        season: int | None = Field(default=None, ge=0)
        episode: int | None = Field(default=None, ge=1)

    class Confirm(Input):
        selections: list[Selection] = Field(min_length=1, max_length=100)

    @router.post("/admin/imports/preview")
    async def preview(body: Scan, request: Request):
        administrator(request)
        try:
            return await catalogue.scan(body.node_id, body.root_id, body.path)
        except NodeError as exc:
            storage.operations.record("import_failed", library_id=body.node_id)
            raise HTTPException(422, str(exc)) from exc

    @router.post("/admin/imports/{scan_id}/confirm")
    async def confirm(scan_id: str, body: Confirm, request: Request):
        administrator(request)

        async def episode_facts(tmdb_id, season):
            return await get_service().toolbox.tmdb_get(
                f"/tv/{tmdb_id}/season/{season}"
            )

        try:
            result = await catalogue.confirm_import(
                scan_id, [s.model_dump() for s in body.selections], title, episode_facts
            )
            subtitles = getattr(request.app.state, "subtitles", None)
            prefs = accounts.resolve(request.state.user["id"])
            if (
                subtitles
                and (
                    prefs["values"].get("subtitle_auto_prepare", True)
                    or prefs["values"].get("require_subtitles", False)
                )
                and prefs["values"]["subtitle_mode"] != "off"
            ):
                for imported in result["imported"]:
                    try:
                        imported["subtitles"] = await subtitles.enqueue(
                            request.state.user, imported["asset_id"], preferences=prefs
                        )
                    except (ToolError, ValueError) as exc:
                        imported["subtitle_error"] = str(exc)
            return result
        except NodeError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/admin/storage/suggestions")
    def folder_suggestions(request: Request):
        administrator(request)
        return suggested_media_folders()

    @router.get("/admin/playback-copies")
    def playback_copies(request: Request):
        """Computers → Playback copies: on or off, and the space they take."""
        administrator(request)
        copies = getattr(request.app.state, "playable", None)
        if not copies:
            return {"available": False, "on": False, "count": 0, "size_bytes": 0, "waiting": 0}
        return {"available": True, **copies.usage()}

    @router.get("/admin/config")
    def config(request: Request):
        administrator(request)
        return public_config(storage.get_config())

    @router.patch("/admin/config")
    async def update_config(request: Request):
        administrator(request)
        from ..main import ConfigUpdate

        try:
            body = ConfigUpdate.model_validate(await request.json())
            before = storage.get_config()
            config = SparrowConfig.from_dict(before.to_dict())
            config = apply_config_update(config, body.model_dump(exclude_unset=True))
            settle_media_folders(config, before)
            await storage.save_config(config)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
        copies = getattr(request.app.state, "playable", None)
        if copies and config.universal_copies != before.universal_copies:
            copies.wake.set()  # Start making, or removing, copies now.
        return public_config(config)

    app.include_router(router)
    return catalogue

"""Real app/UI/media with isolated catalogue fixtures and no model or acquisition traffic."""

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
STATE = Path(os.environ.get("SPARROW_BROWSER_STATE", "/tmp/sparrow-browser-check"))
os.environ["SPARROW_DATA_DIR"] = str(STATE)
# The fixture's folders live in its state directory; offer it in the folder picker.
os.environ["SPARROW_FOLDER_ROOTS"] = str(STATE)
os.environ.setdefault("SPARROW_FOUND_SETTLE", "0")
os.environ.setdefault("SPARROW_FOUND_TICK", "1")
# Blank rather than unset: main's load_dotenv() would refill unset keys from .env.
for _key in ("ZAI_API_KEY", "TMDB_API_KEY"):
    os.environ[_key] = ""
from backend import main as m
from backend.agents.service import AgentService
from backend.agents.models import Job, JobStatus, AgentSession, AgentKind, SessionStatus
from backend.models import SparrowConfig, LibraryItem, MediaType
from backend.agents.node_executor import probe_file
from tests.test_playback import make_video

TITLES = {
    101: ("Harbour Lights", "tv"),
    102: ("The Quiet Planet", "movie"),
    103: ("A Long Way Home", "movie"),
    104: ("Northern Signal", "tv"),
    105: ("Tomorrow Bay", "movie"),
    106: ("The Last Evening", "movie"),
}
PALETTES = [("#243f56", "#afd6cf", "#f1e7c9"), ("#675c94", "#d6cce9", "#f8e5a7"), ("#e6b5a5", "#7e443f", "#fff2d8"), ("#283c46", "#c7dfaa", "#729d9a"), ("#aec5d1", "#375e7e", "#f5d8b5"), ("#8a4163", "#ecc7db", "#dab291")]


def fixture_art(identity, title, wide=False):
    # Original geometric covers for fictional browser fixtures, not catalogue data.
    bg, ink, accent = PALETTES[(identity - 101) % len(PALETTES)]
    width, height = (1000, 560) if wide else (400, 600)
    midpoint = (len(title.split()) + 1) // 2
    lines = [" ".join(title.split()[:midpoint]), " ".join(title.split()[midpoint:])]
    motifs = [
        '<path d="M30 310c90-100 160 100 290-20M0 350c140-100 180 100 370-20M-30 390c160-100 240 100 430-20" fill="none" stroke="{ink}" stroke-width="8"/><path d="m185 60 70 190H115Z" fill="{accent}"/><path d="M190 58v196" stroke="{bg}" stroke-width="5"/>',
        '<circle cx="207" cy="228" r="107" fill="{ink}"/><ellipse cx="207" cy="228" rx="177" ry="34" transform="rotate(-32 207 228)" fill="none" stroke="{accent}" stroke-width="9"/><circle cx="75" cy="86" r="6" fill="{accent}"/><circle cx="338" cy="322" r="9" fill="{accent}"/>',
        '<path d="M0 370 170 45 395 370Z" fill="{ink}"/><path d="M160 360c230-10-140-124 90-208" fill="none" stroke="{accent}" stroke-width="23"/>',
        '<g fill="none" stroke="{ink}" stroke-width="9"><circle cx="200" cy="230" r="52"/><circle cx="200" cy="230" r="87"/><circle cx="200" cy="230" r="122"/><path d="M200 65v330M35 230h330" stroke-width="3"/></g><circle cx="200" cy="230" r="16" fill="{accent}"/>',
        '<path d="M50 335V175a150 150 0 0 1 300 0v160Z" fill="{ink}"/><path d="M96 335V185a104 104 0 0 1 208 0v150Z" fill="{accent}"/><path d="M140 335V194a60 60 0 0 1 120 0v141Z" fill="{bg}"/>',
        '<path d="M300 60c-135 10-196 104-191 189 6 114 146 145 209 37-101 20-191-113-18-226Z" fill="{ink}"/><path d="m318 142 8 25 26 7-26 8-8 25-8-25-25-8 25-7 8-25Z" fill="{accent}"/>'
    ]
    motif = motifs[(identity - 101) % len(motifs)].format(bg=bg, ink=ink, accent=accent)
    art = f'<g transform="translate({width * .3 if wide else 0},0)">{motif}</g>'
    lettering = "" if wide else "".join(f'<text x="30" y="{465 + i * 43}" font-size="37" font-weight="700" letter-spacing="-1" fill="{ink}" font-family="Arial,sans-serif">{line.upper()}</text>' for i, line in enumerate(lines))
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="{bg}"/>{art}{lettering}<text x="30" y="{height - 28}" fill="{ink}" font-size="9" letter-spacing="2" font-family="Arial,sans-serif">SPARROW · FICTIONAL TEST COLLECTION</text></svg>'


def details(identity):
    name, kind = TITLES.get(int(identity), ("Catalogue Fixture", "movie"))
    return {
        "id": int(identity),
        "title": name,
        "name": name,
        "overview": "A close-knit coastal community follows a strange signal beyond the familiar shore. An isolated test collection for checking Sparrow’s complete viewing experience.",
        "release_date": "2024-01-01",
        "first_air_date": "2024-01-01",
        "runtime": 1,
        "original_language": "en",
        "poster_path": f"/art/{identity}.svg",
        "backdrop_path": f"/art/{identity}-backdrop.svg",
        "genres": [{"name": "Drama"}, {"name": "Mystery"}],
        "created_by": [{"name": "Petra Lind"}] if kind == "tv" else [],
        "seasons": (
            [
                {"season_number": 1, "episode_count": 3, "name": "Season 1"},
                {"season_number": 2, "episode_count": 3, "name": "Season 2"},
            ]
            if kind == "tv"
            else []
        ),
    }


async def tmdb(path, **kwargs):
    parts = path.strip("/").split("/")
    if parts[0] == "search":
        return {
            "results": [
                details(i)
                for i, (name, kind) in TITLES.items()
                if kwargs.get("query", "").lower() in name.lower()
            ]
        }
    if len(parts) > 2 and parts[2] in ("credits", "aggregate_credits"):
        # Fictional people for the fictional fixture titles.
        return {
            "cast": [
                {"name": n, "character": c}
                for n, c in (
                    ("Mara Ellison", "Ines Varga"), ("Tomas Reyes", "Keeper Hale"), ("June Okafor", "Dr. Adaeze"),
                    ("Ilse Brandt", "Marta"), ("Sam Whitlow", "Young Ben"), ("Noor Haddad", "Radio Voice"),
                )
            ],
            "crew": [{"job": "Director", "name": "Petra Lind"}],
        }
    if len(parts) > 2 and parts[2] == "season":
        return {
            "episodes": [
                {
                    "episode_number": e,
                    "name": ["The Signal", "A Small Discovery", "Back to the Shore"][
                        e - 1
                    ],
                    "air_date": "2024-01-01",
                    "runtime": 1,
                }
                for e in range(1, 4)
            ]
        }
    return details(parts[1])


async def suggest(query, *args, **kwargs):
    return [
        {
            "tmdb_id": i,
            "media_type": kind,
            "title": name,
            "year": "2024",
            "poster_url": f"/art/{i}.svg",
        }
        for i, (name, kind) in TITLES.items()
        if query.lower() in name.lower()
    ]


# A fictional catalogue for For you: titles beyond the collection, with
# genres, themes and people, so taste and picks run for real offline.
PICKS = {
    201: ("Salt and Iron", "movie", ["Drama", "Mystery"], ["lighthouse", "island"]),
    202: ("The Glass Orchard", "movie", ["Drama"], ["family", "grief"]),
    203: ("Low Tide Club", "tv", ["Comedy", "Drama"], ["seaside", "friendship"]),
    204: ("Signal Fire", "movie", ["Science Fiction", "Mystery"], ["radio", "first contact"]),
    205: ("Paper Lanterns", "movie", ["Romance", "Drama"], ["festival", "letters"]),
    206: ("Night Ferry", "tv", ["Crime", "Mystery"], ["island", "detective"]),
    207: ("Borrowed Light", "movie", ["Drama"], ["lighthouse", "grief"]),
    208: ("The Cartographer", "movie", ["Adventure", "Drama"], ["maps", "island"]),
    209: ("Small Hours", "tv", ["Drama", "Mystery"], ["radio", "night"]),
    210: ("Driftwood Kings", "movie", ["Comedy"], ["seaside", "friendship"]),
    211: ("The Ninth Wave", "movie", ["Thriller", "Mystery"], ["storm", "island"]),
    212: ("Copper Sky", "tv", ["Science Fiction", "Drama"], ["first contact", "family"]),
    213: ("Hollow Pines", "movie", ["Mystery"], ["forest", "detective"]),
    214: ("Afterglow", "movie", ["Romance"], ["letters", "seaside"]),
    # Enough beyond the top picks for shelves.
    215: ("The Lamplighter", "movie", ["Drama", "Romance"], ["lighthouse", "letters"]),
    216: ("The Quiet Coast", "tv", ["Drama", "Mystery"], ["island", "grief"]),
    217: ("Saltmarsh", "movie", ["Mystery", "Thriller"], ["storm", "detective"]),
    218: ("Northern Static", "movie", ["Science Fiction", "Thriller"], ["radio", "night"]),
    219: ("The Long Field", "movie", ["Drama"], ["family", "farm"]),
    220: ("Kite Season", "movie", ["Comedy", "Romance"], ["seaside", "festival"]),
    221: ("Bellwether", "tv", ["Crime", "Drama"], ["detective", "island"]),
    222: ("Ember Road", "movie", ["Adventure", "Drama"], ["maps", "journey"]),
    223: ("Undertow", "movie", ["Thriller"], ["storm", "island"]),
    224: ("The Stargazers", "tv", ["Science Fiction", "Drama"], ["first contact", "night"]),
    225: ("Glasshouse", "movie", ["Drama", "Mystery"], ["family", "secrets"]),
    226: ("Pier Pressure", "tv", ["Comedy"], ["seaside", "friendship"]),
    227: ("The Map Room", "movie", ["Adventure", "Mystery"], ["maps", "island"]),
    228: ("Winter Letters", "movie", ["Romance", "Drama"], ["letters", "grief"]),
    229: ("Fogbound", "movie", ["Mystery", "Thriller"], ["lighthouse", "storm"]),
    230: ("Radio Nowhere", "tv", ["Mystery", "Science Fiction"], ["radio", "night"]),
    231: ("The Orchard Keeper", "movie", ["Drama"], ["family", "farm"]),
    232: ("Tidewater", "tv", ["Drama"], ["island", "family"]),
    233: ("Lantern Bay", "movie", ["Comedy", "Drama"], ["festival", "seaside"]),
    234: ("The Signalman", "movie", ["Thriller", "Mystery"], ["radio", "detective"]),
    235: ("Second Sunrise", "movie", ["Romance"], ["letters", "journey"]),
    236: ("Shipwright", "tv", ["Drama", "Adventure"], ["island", "maps"]),
    237: ("Moth Hour", "movie", ["Mystery"], ["night", "forest"]),
    238: ("Brightwater", "movie", ["Comedy"], ["friendship", "seaside"]),
    239: ("Cold Meridian", "movie", ["Science Fiction", "Adventure"], ["first contact", "maps"]),
    240: ("The Keeper's Daughter", "movie", ["Drama", "Mystery"], ["lighthouse", "family"]),
    241: ("The Surveyors", "movie", ["History", "Adventure"], ["maps", "journey"]),
    242: ("Dust and Lanterns", "movie", ["Western"], ["festival", "lighthouse"]),
    243: ("Islanders", "movie", ["Documentary"], ["island", "family"]),
    244: ("The Wireless War", "movie", ["History", "War"], ["radio", "letters"]),
}
GENRE_IDS = {"Drama": 18, "Mystery": 9648, "Comedy": 35, "Science Fiction": 878, "Romance": 10749,
             "Crime": 80, "Adventure": 12, "Thriller": 53, "History": 36, "Western": 37, "Documentary": 99,
             "War": 10752}


def pick_details(identity):
    name, kind, genres, themes = PICKS[identity]
    people = [{"id": 900 + identity % 4, "name": ["Petra Lind", "Arno Vale", "Ines Moreau", "Kofi Mensah"][identity % 4],
               "job": "Director", "order": 0}]
    return {
        "id": identity, "title": name, "name": name, "media_type": kind,
        "overview": "An original title from Sparrow's fictional test catalogue.",
        "release_date": f"20{10 + identity % 15}-03-01", "first_air_date": f"20{10 + identity % 15}-03-01",
        "original_language": "en", "poster_path": f"/art/{identity}.svg", "vote_average": 7.6 - identity % 5 / 10,
        "vote_count": 800 + identity * 3, "popularity": 30.0, "genres": [{"name": g} for g in genres],
        "genre_ids": [GENRE_IDS[g] for g in genres],
        "keywords": {"keywords" if kind == "movie" else "results": [{"id": 3000 + i, "name": t} for i, t in enumerate(themes)]},
        "credits": {"cast": [{"id": 950, "name": "Mara Ellison", "order": 0}], "crew": people},
        "aggregate_credits": {"cast": [{"id": 950, "name": "Mara Ellison", "order": 0}]},
        "created_by": people if kind == "tv" else [],
        "runtime": 95 if identity % 2 else 125, "episode_run_time": [28], "number_of_seasons": 2,
    }


async def fixture_catalogue(path, params):
    parts = path.strip("/").split("/")
    listing = [pick_details(i) for i in PICKS]
    # Each question gets its own twenty (the catalogue lists twenty a page).
    turn = sum(map(ord, path + repr(sorted(params.items())))) % len(listing)
    listing = listing[turn:] + listing[:turn]
    if parts[0] == "search" and parts[1] in ("movie", "tv"):
        wanted = str(params.get("query", "")).lower()
        return {"results": [pick_details(i) for i, (name, kind, _, _) in PICKS.items()
                            if kind == parts[1] and name.lower() == wanted]}
    if parts[0] == "find":
        return {"movie_results": [], "tv_results": []}
    if parts[0] == "discover" and "without_genres" in params:
        # Their themes outside their genres.
        skip = {int(g) for g in params["without_genres"].split(",")}
        return {"results": [d for d in listing if not skip & set(d["genre_ids"])]}
    if parts[0] in ("trending", "discover") or (len(parts) > 2 and parts[2] in ("recommendations", "combined_credits")) \
            or parts[-1] == "top_rated":
        return {"results": listing, "cast": listing, "crew": []}
    identity = int(parts[1])
    if identity in PICKS:
        return pick_details(identity)
    base = details(identity)
    base["keywords"] = {"keywords": [{"id": 3000, "name": "lighthouse"}, {"id": 3001, "name": "island"}]}
    base["credits"] = {"cast": [{"id": 950, "name": "Mara Ellison", "order": 0}],
                       "crew": [{"id": 900, "name": "Petra Lind", "job": "Director"}]}
    base["aggregate_credits"] = base["credits"]
    base["vote_average"], base["vote_count"] = 7.4, 900
    return base


m.recommendations.catalog.fetch = fixture_catalogue


# Title profiles without a model: the Cataloguer's batches answered from the
# fixture's genres and themes, so moods, mood rows and theme pages run.
from backend.agents import taste as T  # noqa: E402
from backend.agents import title_profiles as P  # noqa: E402


async def fixture_profiles(system, prompt, schema):
    rows = []
    for line in prompt.splitlines()[1:]:
        key = line.split(" | ")[0]
        kind, number = key.split(":")
        name, _, genres, themes = PICKS.get(int(number), ("", kind, ["Drama", "Mystery"], ["lighthouse", "island"]))
        guess = P.estimate(T.Title(kind, int(number), name, genres=genres, keywords=themes))
        dials = [round(guess.dials[n]) for n in P.NAMES]
        dials[0] = 2 + int(number) % 4  # how dark varies, for the theme page's slider
        rows.append({"id": key, "d": dials, "vibe": ["quiet"], "subjects": themes, "setting": [],
                     "best_for": "a quiet evening", "feel": f"{name or 'This one'} feels like the sea at night.",
                     "known": True})
    return {"titles": rows}, {"input_tokens": 100, "output_tokens": 50}


m.recommendations.cataloguer = lambda: P.Cataloguer(m.recommendations.profiles, fixture_profiles, "fixture",
                                                    allowance=1.0)
m.meta_svc.tmdb_quick_suggest = suggest


# The Taste guide without a model: its replies scripted from what the person
# said, through its real tools (taste, find, ask, propose), so Your taste can
# be talked through offline. No other agent calls a model here.
import uuid  # noqa: E402
from types import SimpleNamespace  # noqa: E402


class _Use:
    type = "tool_use"

    def __init__(self, name, args):
        self.name, self.input, self.id = name, args, uuid.uuid4().hex

    def to_dict(self):
        return {"type": self.type, "id": self.id, "name": self.name, "input": self.input}


def _words(message):
    content = message["content"]
    if isinstance(content, str):
        return content
    return " ".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")


def _named(numbers):
    return [{"title": PICKS[n][0], "kind": "series" if PICKS[n][1] == "tv" else "film"} for n in numbers]


def _keys(numbers):
    return [f"{PICKS[n][1]}:{n}" for n in numbers]


async def fixture_guide(session, system, tools):
    if session.agent.value != "taste":
        raise RuntimeError("No model in the browser fixture.")
    wakes = [i for i, m in enumerate(session.messages) if m["role"] == "user" and "[wake]" in _words(m)]
    said = _words(session.messages[wakes[-1]])
    called = [b["name"] for m in session.messages[wakes[-1] + 1:] if m["role"] == "assistant"
              for b in m["content"] if b.get("type") == "tool_use"]

    def use(name, args):
        return SimpleNamespace(content=[_Use(name, args)], usage=None)

    if len(wakes) == 1 and "taste" not in called:
        return use("taste", {})
    if "None of these" in said:
        if "find" not in called:
            return use("find", {"named": _named([205, 220, 214])})
        return use("ask", {"message": "Lighter, then? Any of these?", "titles": _keys([205, 220, 214])})
    if "picked these" in said:
        return use("ask", {"message": "Films, series, or both?", "choices": ["Films", "Series", "Both"]})
    if "They said: Films" in said or "They said: Series" in said or "They said: Both" in said:
        return use("propose", {"message": "Here’s what I’d change. Leave out anything that’s not right.",
                               "shelves": ["Island mysteries with a slow burn"], "more": ["Mystery"],
                               "moods": ["Gripping"], "keep_out": ["gore"], "save": _keys([229, 217])})
    if "find" not in called:
        return use("find", {"named": _named([229, 217, 213, 234])})
    return use("ask", {"message": "Which of these appeal? Each is a different side of it.",
                       "titles": _keys([229, 217, 213, 234])})
# Find searches the title index; the fixture's titles are the whole catalogue,
# with their covers served locally and no live catalogue search.
from backend.agents import title_index

title_index.POSTER = ""


@asynccontextmanager
async def lifespan(app):
    await m.storage.load_all()
    library = STATE / "library"
    library.mkdir(parents=True, exist_ok=True)
    incoming = STATE / "incoming"
    incoming.mkdir(exist_ok=True)
    await m.storage.save_config(
        SparrowConfig(
            library_dir=str(library),
            staging_dir=str(incoming),
            tmdb_api_key="fixture-only",
        )
    )
    m.agent_service = AgentService(m.storage, str(STATE), m.broadcast)
    m.agent_service.toolbox.tmdb_get = tmdb
    m.agent_service.emit = AsyncMock()
    m.agent_service.runtime._call_api = fixture_guide
    m.recommendations.guide.ready = lambda: (True, "")
    m.subtitles.attach(m.agent_service)
    m.discovery.register()
    found_task = asyncio.create_task(m.found.loop())
    # A generated video with two actual audio tracks and three embedded captions.
    source = library / "fixture.mp4"
    if not source.exists():
        await make_video(library)
    facts = await probe_file(source)
    for identity, (title, kind) in TITLES.items():
        m.catalogue.cache_title(kind, identity, details(identity))
        item = LibraryItem(
            id=str(identity),
            title=title,
            tmdb_id=identity,
            media_type=MediaType(kind),
            path=str(source),
            year=2024,
            overview=details(identity)["overview"],
            poster_path=f"/art/{identity}.svg",
            backdrop_path=details(identity)["backdrop_path"],
        )
        await m.storage.add_library_item(item)
        copy = library / f"{identity}.mp4"
        if not copy.exists():
            os.link(source, copy)
        m.catalogue.save_asset(
            item.id,
            "local",
            "library",
            copy.name,
            facts,
            season=1 if kind == "tv" else None,
            episode=1 if kind == "tv" else None,
        )
        art_dir = STATE / "art"
        art_dir.mkdir(exist_ok=True)
        (art_dir / f"{identity}.svg").write_text(fixture_art(identity, title))
        (art_dir / f"{identity}-backdrop.svg").write_text(fixture_art(identity, title, wide=True))
    for identity, (title, *_rest) in PICKS.items():
        (STATE / "art" / f"{identity}.svg").write_text(fixture_art(101 + identity % 6, title))
    titles = title_index.current()
    titles.store(
        (kind, identity, title, "", "2024", 10.0 - identity / 100, 100, 7.0, f"/art/{identity}.svg")
        for identity, (title, kind) in [*TITLES.items(), *((i, (p[0], p[1])) for i, p in PICKS.items())]
    )  # and the fictional catalogue, so a search finds titles that aren't here
    titles.rebuild()
    titles.live = AsyncMock(return_value=[])
    yield
    found_task.cancel()
    if m.nodes.local()._hls_cache:
        for identity in list(m.nodes.local()._hls_cache.jobs):
            await m.nodes.local()._hls_cache.stop(identity)


m.app.router.lifespan_context = lifespan
if __name__ == "__main__":
    import uvicorn

    uvicorn.run(m.app, host="127.0.0.1", port=int(os.environ.get("SPARROW_BROWSER_PORT", "8891")))

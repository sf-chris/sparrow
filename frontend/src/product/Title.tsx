import { PreferenceFields, qualityName } from "./Preferences";
import CollectionCare from "./CollectionCare";
import { SubtitleRepair } from "./SubtitleRepair";
import { Still, Tick } from "./Brand";
import { useWebSocket } from "../hooks/useWebSocket";
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useLocation } from "react-router-dom";
import { Play } from "lucide-react";
import {
  api,
  post,
  type Title as TitleData,
  type Item,
  type User,
  type Asset,
  type Preferences,
} from "./api";
import {
  BackLink,
  Bar,
  Cover,
  Dialog,
  Empty,
  ErrorNote,
  Field,
  Flag,
  Loading,
  Meter,
  Page,
  RequestProgress,
  bytes,
  duration,
  episodeCode,
  inProgress,
  languageName,
  progress,
  useResource,
} from "./ui";
import { scope, type Asked } from "./Collection";
import { WhoCanWatch } from "./Family";
import { CastRow, SeasonEpisodes, TitleInfo } from "./TitleParts";
import { Liked } from "./ForYou";
import { decodes } from "./decodes";
import {
  StorageOptions,
  places,
  usualPlace,
  useDestinations,
  type Destinations,
} from "./StoragePicker";

type Placed = { reason?: string; error?: string; name?: string };

/** An air date the way a listings page prints it: "Airs 5 Oct". */
const airs = (date: string) =>
  new Date(date + "T00:00").toLocaleDateString([], {
    day: "numeric",
    month: "short",
  });

export default function Title({ user }: { user: User }) {
  const { mediaType, tmdbId, itemId } = useParams();
  const location = useLocation();
  const from = { from: location.pathname + location.search };
  const resource = useResource(async () => {
    if (itemId) {
      const item = await api<Item>(`/items/${itemId}`);
      if (item.tmdb_id)
        return api<TitleData>(`/titles/${item.media_type}/${item.tmdb_id}`);
      return {
        title: item.title,
        year: String(item.year || ""),
        overview: item.overview,
        poster_url: item.poster_url,
        backdrop_url: item.backdrop_url,
        items: [item],
        jobs: [],
        seasons: [],
        media_type: item.media_type,
        tmdb_id: item.tmdb_id,
      } as TitleData;
    }
    return api<TitleData>(`/titles/${mediaType}/${tmdbId}`);
  }, [mediaType, tmdbId, itemId]);
  useWebSocket(() => void resource.refresh());
  const [requestOpen, setRequestOpen] = useState(false);
  const [moving, setMoving] = useState<Item | null>(null);
  const [removing, setRemoving] = useState(false);
  const navigate = useNavigate();
  const destinations = useDestinations();
  const moves = useResource(
    async () =>
      user.role === "admin" && resource.data?.items.length
        ? (
            await Promise.all(
              resource.data.items.map((i) =>
                api<Move[]>(`/admin/moves?item_id=${i.id}`),
              ),
            )
          ).flat()
        : [],
    [resource.data],
  );
  const movingNow = moves.data?.find((m) =>
    ["copying", "switching", "cleaning"].includes(m.state),
  );
  useEffect(() => {
    if (!movingNow) return;
    const timer = setInterval(() => void moves.refresh(), 3000);
    return () => clearInterval(timer);
  }, [movingNow?.id]);
  const [subtitleAsset, setSubtitleAsset] = useState<Asset | null>(null);
  const title = resource.data;
  useEffect(() => {
    if (title) document.title = `${title.title} · Sparrow`;
  }, [title?.title]);
  const assets = title?.items.flatMap((i) => i.assets) || [];
  const next =
    assets.find((a) => a.state === "ready" && inProgress(a)) ||
    assets.find((a) => a.state === "ready" && !a.watch?.watched) ||
    assets.find((a) => a.state === "ready");
  // What Play would start gets ready now: its drive woken and its opening
  // read, so pressing Play doesn't wait on them.
  useEffect(() => {
    if (!next) return;
    post(`/assets/${next.id}/warm`, { supported_video: decodes() }).catch(() => {});
  }, [next?.id]);
  const active = title?.jobs.find((j) =>
    ["active", "paused"].includes(j.status),
  );
  // Asks for this title: someone who can only watch asks; people who can request see who did.
  const asks = useResource(
    () => api<{ asks: Asked[] }>("/asks").catch(() => ({ asks: [] as Asked[] })),
    [mediaType, tmdbId, itemId],
  );
  const asked = (asks.data?.asks || []).filter(
    (a) => title && a.media_type === title.media_type && a.tmdb_id === title.tmdb_id && a.state !== "done",
  );
  const mine = asked.find((a) => a.mine);
  const [asking, setAsking] = useState(false);
  function ask() {
    if (!title?.tmdb_id) return;
    setAsking(true);
    post(mine?.state === "open" ? "/asks/cancel" : "/asks", {
      media_type: title.media_type,
      tmdb_id: title.tmdb_id,
    })
      .catch(() => undefined)
      .finally(() => {
        setAsking(false);
        void asks.refresh();
      });
  }
  // From an ask on the Guide: Request opens straight away.
  useEffect(() => {
    if (!title?.tmdb_id || user.role === "viewer") return;
    const params = new URLSearchParams(location.search);
    if (params.get("request") !== "1") return;
    setRequestOpen(true);
    params.delete("request");
    navigate(
      { pathname: location.pathname, search: params.toString() ? `?${params}` : "" },
      { replace: true, state: location.state },
    );
  }, [title?.tmdb_id]);
  const back = <BackLink from={location.state?.from} />;
  if (!title)
    return (
      <Page title="" className="title-page">
        {back}
        <ErrorNote error={resource.error} retry={resource.refresh} />
        {resource.loading && <Loading page label="Opening this title" />}
      </Page>
    );
  const tv = title.media_type === "tv";
  const shown = [...assets]
    .sort(
      (a, b) =>
        (a.season || 0) - (b.season || 0) ||
        (a.episode || 0) - (b.episode || 0),
    );
  const seasonCount = title.seasons.filter((s) => s.season_number > 0).length;
  return (
    <Page title="" className="title-page">
      <ErrorNote error={resource.error} retry={resource.refresh} />
      <article className={`hero ${title.backdrop_url ? "" : "hero-poster"}`}>
        <div className="hero-art" aria-hidden="true">
          <Still src={title.backdrop_url || title.poster_url} />
        </div>
        <div className="hero-copy">
          {back}
          <div className="hero-main">
            <h1 className="display">{title.title}</h1>
            <p className="hero-meta num">
              {[
                title.year,
                tv ? "Series" : "Film",
                tv && seasonCount
                  ? `${seasonCount} season${seasonCount === 1 ? "" : "s"}`
                  : "",
                title.runtime ? duration(title.runtime * 60) : "",
                (title.genres || []).slice(0, 2).join(", "),
              ]
                .filter(Boolean)
                .join(" · ")}
            </p>
            {title.overview && <p className="hero-blurb">{title.overview}</p>}
            {!!title.cast?.length && (
              <p className="hero-cast">
                <span>Starring</span>{" "}
                {title.cast
                  .slice(0, 3)
                  .map((person) => person.name)
                  .join(", ")}
              </p>
            )}
            <div className="actions hero-actions">
              {next && (
                <Link
                  className="btn primary big"
                  data-nav
                  to={`/watch/${next.id}`}
                >
                  <Play size={18} fill="currentColor" strokeWidth={0} />
                  {inProgress(next) ? "Resume" : "Play"}
                  {next.episode ? ` ${episodeCode(next)}` : ""}
                </Link>
              )}
              {user.role !== "viewer" && title.tmdb_id && (
                <button
                  className={`btn ${next ? "" : "primary"} big`}
                  data-nav
                  onClick={() => setRequestOpen(true)}
                >
                  {tv ? "Request episodes" : "Request"}
                </button>
              )}
              {user.role === "viewer" && !!title.tmdb_id && !assets.length && !active && (
                <button
                  className={`btn ${mine?.state === "open" ? "" : "primary"} big`}
                  data-nav
                  aria-pressed={mine?.state === "open"}
                  disabled={asking || !asks.data}
                  title={mine?.state === "open" ? "Asked. Press to take it back." : undefined}
                  onClick={ask}
                >
                  {mine?.state === "open" ? "Asked" : mine ? "Ask again" : "Ask for it"}
                </button>
              )}
              <span className="hero-icons">
                {title.tmdb_id && (
                  <Liked
                    mediaType={title.media_type}
                    tmdbId={title.tmdb_id}
                    title={title.title}
                  />
                )}
                {user.role !== "viewer" && title.tmdb_id && (
                  <CollectionCare
                    mediaType={title.media_type}
                    tmdbId={title.tmdb_id}
                    title={title.title}
                  />
                )}
                <TitleInfo
                  title={title}
                  assets={assets}
                  places={title.items.map((item) => ({
                    id: item.id,
                    label:
                      movingNow?.item_id === item.id
                        ? `Moving to ${movingNow.to} · ${movingNow.copied} of ${movingNow.files} files`
                        : storedOn(destinations.data, item),
                    move:
                      user.role === "admin" &&
                      places(destinations.data).count > 1 &&
                      movingNow?.item_id !== item.id
                        ? () => setMoving(item)
                        : undefined,
                  }))}
                  onRemove={user.role === "admin" && !movingNow ? () => setRemoving(true) : undefined}
                  onTakeOff={
                    user.role !== "viewer"
                      ? () =>
                          void api(`/kept/${title.media_type}/${title.tmdb_id}`, { method: "DELETE" })
                            .then(() => resource.refresh())
                            .catch(() => resource.refresh())
                      : undefined
                  }
                />
              </span>
            </div>
            {user.role === "admin" && (title.items.length > 0 || active) && (
              <WhoCanWatch
                titleKey={
                  title.tmdb_id ? `${title.media_type}:${title.tmdb_id}` : `item:${title.items[0]?.id}`
                }
                name={title.title}
              />
            )}
            {active && (
              <div className="hero-status">
                <p>
                  <strong>
                    {active.status === "paused" ? "Paused" : "Coming up"}
                  </strong>{" "}
                  {tv && scope(active)}
                  <Link className="link" to={`/request/${active.id}`} state={from}>
                    Details
                  </Link>
                </p>
                <RequestProgress job={active} />
              </div>
            )}
            {movingNow && (
              <p className="hero-note">
                Moving to {movingNow.to} · {movingNow.copied} of{" "}
                {movingNow.files} files
              </p>
            )}
            {user.role !== "viewer" && asked.length > 0 && !assets.length && !active && (
              <p className="hero-note">
                {[...new Set(asked.map((a) => a.by))].join(" and ")} asked for this.
              </p>
            )}
            {mine?.state === "declined" && <p className="hero-note">Not now.</p>}
            {title.kept && !assets.length && !active && (
              <p className="hero-note">
                Saved, not stored. Its files were removed{" "}
                {new Date(title.kept.removed_at * 1000).toLocaleDateString(undefined, {
                  day: "numeric",
                  month: "short",
                })}
                .
              </p>
            )}
            {assets.some((a) => a.state === "unavailable") && (
              <p className="hero-note">
                {tv
                  ? "Some episodes are on storage that’s offline."
                  : "This film is on storage that’s offline."}
              </p>
            )}
          </div>
        </div>
      </article>
      {tv && title.seasons.some((season) => season.episode_count > 0) ? (
        <SeasonEpisodes
          title={title}
          assets={assets}
          start={next?.season}
          onSubtitles={setSubtitleAsset}
          canRequest={user.role !== "viewer"}
          onRequested={() => void resource.refresh()}
        />
      ) : assets.length > 0 ? (
        <section className="episodes" aria-labelledby="episodes">
          <Bar id="episodes" title={tv ? "Episodes" : "Copies"} />
          <ol>
            {shown.map((asset, index) => (
              <Episode
                key={asset.id}
                asset={asset}
                onSubtitles={() => setSubtitleAsset(asset)}
                number={index + 1}
                tv={tv}
                name={title.episode_names?.[`${asset.season ?? 1}:${asset.episode}`]}
              />
            ))}
          </ol>
        </section>
      ) : (
        <Empty
          title={active ? "Coming up." : title.kept ? "Saved, not stored." : "Not in your collection."}
          action={
            active ? (
              <Link className="btn" to={`/request/${active.id}`} state={from}>
                Details
              </Link>
            ) : undefined
          }
        >
          {!active && title.kept && user.role !== "viewer"
            ? "Its files were removed. Request it to download it again."
            : !active &&
            (user.role === "viewer"
              ? mine?.state === "open"
                ? "You asked for it. It’ll show here once it’s coming."
                : "Ask for it, and whoever requests titles will see."
              : user.role === "admin"
                ? "Request it, or import your own copy in Computers."
                : undefined)}
        </Empty>
      )}
      <CastRow cast={title.cast || []} />
      {subtitleAsset && (
        <Dialog
          title={`Subtitles${subtitleAsset.episode ? ` · ${episodeCode(subtitleAsset)}` : ""}`}
          onClose={() => setSubtitleAsset(null)}
        >
          <SubtitleRepair
            key={subtitleAsset.id}
            assetId={subtitleAsset.id}
            audio={null}
            expanded
            hasSubtitles={subtitleAsset.facts.subtitle_tracks.length > 0}
            onReady={() => {}}
            onOffset={() => {}}
          />
        </Dialog>
      )}
      {removing && (
        <RemoveDialog
          title={title}
          assets={assets}
          onClose={() => setRemoving(false)}
          onRemoved={(left) => {
            setRemoving(false);
            // Nothing left: the collection's entry is gone, the title isn't.
            if (!left && itemId) navigate(`/title/${title.media_type}/${title.tmdb_id}`, { replace: true });
            else void resource.refresh();
          }}
        />
      )}
      {moving && (
        <MoveDialog
          item={moving}
          destinations={destinations.data}
          onClose={() => setMoving(null)}
          onMoved={() => {
            setMoving(null);
            void moves.refresh();
          }}
        />
      )}
      {requestOpen && (
        <RequestSheet
          title={title}
          onClose={() => setRequestOpen(false)}
          onRequested={() => {
            setRequestOpen(false);
            void resource.refresh();
          }}
        />
      )}
    </Page>
  );
}
type Move = {
  id: string;
  item_id: string;
  state: string;
  to: string;
  message: string;
  files: number;
  copied: number;
};

/** Where a title's files are, by name: "antivac" or "antivac, medivac". */
function storedOn(d: Destinations | null, item: Item) {
  const keys = [...new Set(item.assets.map((a) => `${a.node_id}/${a.root_id}`))];
  const disks = d?.computers.flatMap((c) => c.disks) || [];
  return keys
    .map((key) => disks.find((x) => x.value === key)?.name || "storage that’s gone")
    .join(", ");
}

function MoveDialog({
  item,
  destinations,
  onClose,
  onMoved,
}: {
  item: Item;
  destinations: Destinations | null;
  onClose: () => void;
  onMoved: () => void;
}) {
  const [storage, setStorage] = useState("auto");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function move() {
    setBusy(true);
    setError("");
    try {
      await post("/admin/moves", { item_id: item.id, storage });
      onMoved();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog
      title={`Move ${item.title}`}
      onClose={onClose}
      footer={
        <button className="btn primary" disabled={busy} onClick={move}>
          {busy ? "Starting…" : "Move"}
        </button>
      }
    >
      <div className="form">
        <ErrorNote error={error} />
        <Field
          label="To"
          hint="Copied and checked first. The old copy goes after."
        >
          <select value={storage} onChange={(e) => setStorage(e.target.value)}>
            <StorageOptions destinations={destinations} />
          </select>
        </Field>
        <p className="meta">
          Now on {storedOn(destinations, item)} ·{" "}
          {bytes(item.assets.reduce((sum, a) => sum + a.facts.size_bytes, 0))}
        </p>
      </div>
    </Dialog>
  );
}

/** Remove a title's stored files (or one season's) to free space. It stays
 * saved, not stored, and can be requested again. */
function RemoveDialog({
  title,
  assets,
  onClose,
  onRemoved,
}: {
  title: TitleData;
  assets: Asset[];
  onClose: () => void;
  /** With how many files are still stored for the title. */
  onRemoved: (left: number) => void;
}) {
  const tv = title.media_type === "tv";
  const seasonOf = (a: Asset) => a.season ?? 1;
  const seasons = [...new Set(assets.map(seasonOf))].sort((a, b) => a - b);
  const [season, setSeason] = useState("all");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const chosen = season === "all" ? assets : assets.filter((a) => String(seasonOf(a)) === season);
  const size = (list: Asset[]) => bytes(list.reduce((sum, a) => sum + (a.facts.size_bytes || 0), 0));
  const count = (list: Asset[]) =>
    `${list.length} ${tv ? (list.length === 1 ? "episode" : "episodes") : list.length === 1 ? "file" : "files"}`;
  async function remove() {
    setBusy(true);
    setError("");
    try {
      const left = assets.length - chosen.length;
      for (const itemId of new Set(chosen.map((a) => a.item_id))) {
        await post(`/items/${itemId}/remove-files`, season === "all" ? {} : { season: Number(season) });
      }
      onRemoved(Math.max(0, left));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Dialog
      title={`Remove files · ${title.title}`}
      onClose={onClose}
      footer={
        <button className="btn danger" disabled={busy || !chosen.length} onClick={remove}>
          {busy ? "Removing…" : `Remove ${size(chosen)}`}
        </button>
      }
    >
      <div className="form">
        <ErrorNote error={error} />
        {tv && seasons.length > 1 && (
          <Field label="Remove">
            <select value={season} onChange={(e) => setSeason(e.target.value)}>
              <option value="all">
                Every season · {count(assets)} · {size(assets)}
              </option>
              {seasons.map((n) => {
                const these = assets.filter((a) => seasonOf(a) === n);
                return (
                  <option key={n} value={String(n)}>
                    {n === 0 ? "Specials" : `Season ${n}`} · {count(these)} · {size(these)}
                  </option>
                );
              })}
            </select>
          </Field>
        )}
        <p>
          {chosen.length === 1
            ? `This ${tv ? "episode" : "file"} and its copies are deleted from storage.`
            : `${count(chosen)} and their copies are deleted from storage.`}{" "}
          {season === "all" || seasons.length === 1
            ? `${title.title} stays saved, as not stored, and can be requested again.`
            : "The other seasons stay as they are; these can be requested again."}{" "}
          Watch progress is kept.
        </p>
      </div>
    </Dialog>
  );
}

function Episode({
  asset,
  number,
  tv,
  name,
  onSubtitles,
}: {
  asset: Asset;
  number: number;
  tv: boolean;
  name?: string;
  onSubtitles: () => void;
}) {
  const watching = inProgress(asset);
  return (
    <li className={`episode ${asset.watch?.watched ? "watched" : ""}`}>
      <span className="episode-no num" aria-hidden="true">
        {tv ? asset.episode || "–" : number}
      </span>
      <span className="episode-body">
        <span className="entry-line">
          <span className="episode-title">
            {tv
              ? asset.episode
                ? name || `Season ${asset.season ?? 1}, episode ${asset.episode}`
                : "Extra"
              : qualityName(asset.facts.quality) || `Copy ${number}`}
          </span>
          <span className="leader" aria-hidden="true" />
          <span className="num entry-meta">
            {[
              tv && name && asset.episode ? episodeCode(asset) : "",
              duration(asset.facts.duration),
              tv ? "" : bytes(asset.facts.size_bytes),
            ]
              .filter(Boolean)
              .join(" · ")}
          </span>
        </span>
        <span className="entry-notes">
          {!!asset.watch?.watched && (
            <span className="done-note">
              <Tick /> Watched
            </span>
          )}
          {watching && (
            <>
              <Meter value={progress(asset)} label="Watch progress" />
              <span className="meta">{progress(asset)}%</span>
            </>
          )}
          <Flag value={asset.state} />
        </span>
      </span>
      {asset.state === "ready" && (
        <span className="episode-actions">
          <button
            className="btn quiet"
            onClick={onSubtitles}
            aria-label={`Subtitles${asset.episode ? ` for ${episodeCode(asset)}` : ""}`}
          >
            Subtitles
          </button>
          <Link className="btn" data-nav to={`/watch/${asset.id}`}>
            <Play size={15} fill="currentColor" strokeWidth={0} />
            {watching ? "Resume" : "Play"}
            <span className="sr-only">
              {tv && asset.episode ? ` ${episodeCode(asset)}` : ""}
            </span>
          </Link>
        </span>
      )}
    </li>
  );
}
function RequestSheet({
  title,
  onClose,
  onRequested,
}: {
  title: TitleData;
  onClose: () => void;
  onRequested: () => void;
}) {
  const destinations = useDestinations();
  const usual = usualPlace(destinations.data, title.preferences);
  const [storage, setStorage] = useState("");
  const [placed, setPlaced] = useState<Placed | null>(null);
  const [overrides, setOverrides] = useState<Partial<Preferences>>({});
  const [season, setSeason] = useState(
    title.seasons.find((s) => s.season_number > 0)?.season_number || 1,
  );
  const [episodes, setEpisodes] = useState<
    { episode_number: number; name: string; air_date: string }[]
  >([]);
  const [selected, setSelected] = useState<number[]>([]);
  const [monitoring, setMonitoring] = useState(
    title.preferences?.values.monitoring || "exact",
  );
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const today = new Date().toISOString().slice(0, 10);
  useEffect(() => {
    if (title.media_type !== "tv") return;
    let cancelled = false;
    setLoading(true);
    setSelected([]);
    api<typeof episodes>(`/titles/tv/${title.tmdb_id}/seasons/${season}`)
      .then((value) => {
        if (!cancelled) {
          setEpisodes(value);
          setError("");
        }
      })
      .catch((e) => {
        if (!cancelled) setError(e.message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [season, title.tmdb_id, title.media_type]);
  const chosen = storage || usual.value;
  const count = title.media_type === "tv" ? selected.length || 1 : 1;
  useEffect(() => {
    let cancelled = false;
    if (chosen === "ask") return setPlaced(null);
    post<Placed>("/storage/preview", {
      tmdb_id: title.tmdb_id,
      media_type: title.media_type,
      count,
      storage: storage || undefined,
    })
      .then((value) => !cancelled && setPlaced(value))
      .catch(() => !cancelled && setPlaced(null));
    return () => {
      cancelled = true;
    };
  }, [chosen, count, title.tmdb_id, title.media_type]);
  async function submit() {
    setBusy(true);
    setError("");
    try {
      await post("/jobs", {
        tmdb_id: title.tmdb_id,
        media_type: title.media_type,
        wanted_episodes:
          title.media_type === "tv" ? { [season]: selected } : null,
        storage: storage || undefined,
        monitoring,
        preferences: overrides,
      });
      onRequested();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const values = title.preferences?.values
    ? { ...title.preferences.values, ...overrides }
    : undefined;
  // Episodes already here or already asked for show ticked, and aren't asked again.
  const have = new Set(
    title.items
      .flatMap((i) => i.assets)
      .filter((a) => (a.season ?? 1) === season && a.episode)
      .map((a) => a.episode!),
  );
  const asked = new Set(
    title.jobs
      .filter((j) => ["active", "paused"].includes(j.status))
      .flatMap((j) => j.wanted_episodes[String(season)] || []),
  );
  const aired = episodes.filter(
    (e) =>
      e.air_date &&
      e.air_date <= today &&
      !have.has(e.episode_number) &&
      !asked.has(e.episode_number),
  );
  return (
    <Dialog
      title={title.media_type === "tv" ? "Request episodes" : "Request"}
      coupon
      onClose={onClose}
      footer={
        <button
          className="btn primary"
          disabled={
            busy ||
            chosen === "ask" ||
            (title.media_type === "tv" && !selected.length)
          }
          onClick={submit}
        >
          {busy
            ? "Requesting…"
            : title.media_type === "movie"
              ? "Request film"
              : selected.length
                ? `Request ${selected.length} episode${selected.length === 1 ? "" : "s"}`
                : "Choose episodes"}
        </button>
      }
    >
      <div className="form">
        <div className="order-head">
          <Cover title={title.title} src={title.poster_url} />
          <div>
            <h3>{title.title}</h3>
            <p className="meta">
              {[title.year, title.media_type === "tv" ? "Series" : "Film"]
                .filter(Boolean)
                .join(" · ")}
            </p>
          </div>
        </div>
        <ErrorNote error={error || destinations.error} />
        {title.jobs.some((j) => ["active", "paused"].includes(j.status)) && (
          <p className="muted">Adds to the open request.</p>
        )}
        {title.media_type === "tv" && (
          <>
            <Field label="Season">
              <select
                value={season}
                onChange={(e) => setSeason(Number(e.target.value))}
              >
                {title.seasons
                  .filter((s) => s.episode_count > 0)
                  .map((s) => (
                    <option value={s.season_number} key={s.season_number}>
                      {s.name || `Season ${s.season_number}`} ·{" "}
                      {s.episode_count} episodes
                    </option>
                  ))}
              </select>
            </Field>
            {loading ? (
              <Loading label="Loading episodes" />
            ) : (
              <fieldset className="checklist">
                <legend className="checklist-head">
                  <span>Episodes</span>
                  <span className="meta num">{selected.length} chosen</span>
                </legend>
                <button
                  type="button"
                  className="btn quiet checklist-all"
                  disabled={!aired.length}
                  onClick={() =>
                    setSelected(aired.map((e) => e.episode_number))
                  }
                >
                  All aired
                </button>
                <div className="checklist-rows">
                  {episodes.map((ep) => (
                    <label
                      className={`check checklist-row ${have.has(ep.episode_number) || asked.has(ep.episode_number) ? "settled" : ""}`}
                      key={ep.episode_number}
                    >
                      <input
                        type="checkbox"
                        disabled={have.has(ep.episode_number) || asked.has(ep.episode_number)}
                        checked={
                          have.has(ep.episode_number) ||
                          asked.has(ep.episode_number) ||
                          selected.includes(ep.episode_number)
                        }
                        onChange={(e) =>
                          setSelected(
                            e.target.checked
                              ? [...selected, ep.episode_number]
                              : selected.filter((n) => n !== ep.episode_number),
                          )
                        }
                      />
                      <span className="num checklist-no">
                        {ep.episode_number}
                      </span>
                      <span>{ep.name}</span>
                      {have.has(ep.episode_number) ? (
                        <span className="meta">In your collection</span>
                      ) : asked.has(ep.episode_number) ? (
                        <span className="meta">Requested</span>
                      ) : (
                        ep.air_date > today && (
                          <span className="meta num">
                            Airs {airs(ep.air_date)}
                          </span>
                        )
                      )}
                    </label>
                  ))}
                </div>
              </fieldset>
            )}
            <Field label="New episodes">
              <select
                value={monitoring}
                onChange={(e) => setMonitoring(e.target.value)}
              >
                <option value="exact">Just the ones I chose</option>
                <option value="keep_current">Add them as they air</option>
              </select>
            </Field>
          </>
        )}
        {(places(destinations.data).count > 1 || chosen === "ask") && (
          <Field label="Store on">
            <select
              value={chosen}
              onChange={(e) =>
                setStorage(e.target.value === usual.value ? "" : e.target.value)
              }
            >
              {chosen === "ask" && (
                <option value="ask" disabled>
                  Choose…
                </option>
              )}
              <StorageOptions destinations={destinations.data} />
            </select>
          </Field>
        )}
        {placed && places(destinations.data).count > 1 && (
          <p className={`meta ${placed.error ? "problem-text" : ""}`}>
            {placed.error || placed.reason}
          </p>
        )}
        {values && (
          <details className="disclosure order-prefs">
            <summary>
              For this request:{" "}
              {[
                values.preferred_quality,
                values.max_file_size_gb
                  ? `up to ${values.max_file_size_gb} GB`
                  : values.prefer_smaller_files
                    ? "smaller files"
                    : "",
                values.audio_pref === "original"
                  ? "original audio"
                  : values.audio_pref === "any"
                    ? "any audio"
                    : `${languageName(values.audio_pref)} audio`,
                values.subtitle_languages.length
                  ? `${values.subtitle_languages.map(languageName).join(", ")} subtitles`
                  : "no subtitles",
              ]
                .filter(Boolean)
                .join(" · ")}
            </summary>
            <PreferenceFields
              request
              policy={title.preferences?.policy}
              values={values}
              onChange={(key, value) =>
                setOverrides({ ...overrides, [key]: value })
              }
            />
          </details>
        )}
      </div>
    </Dialog>
  );
}

import { useWebSocket } from "../hooks/useWebSocket";
import { useMemo, useEffect, useRef, useState, type ReactNode } from "react";
import {
  Link,
  useLocation,
  useOutletContext,
  useSearchParams,
} from "react-router-dom";
import { ArrowRight, Home, LayoutGrid, List, Play, Search, X } from "lucide-react";
import { Dropdown } from "./Dropdown";
import {
  STATUSES,
  restoreMarks,
  sendMarks,
  unrateMarks,
  verdictOf,
  type Entry,
  type Status,
} from "./marks";
import { useUndo } from "./Undo";
import { Bring, ImportNote, type Import } from "./BringList";
import MarkControls from "./Marks";
import { useWithin } from "./search";
import { Circled, Still } from "./Brand";
import { api, post, type Item, type Job, type User } from "./api";
import { PickCard, Row, type Pick as Suggestion, type Reason, type Verdict } from "./ForYou";
import {
  Bar,
  Cover,
  Page,
  Empty,
  ErrorNote,
  Flag,
  Loading,
  RequestProgress,
  Meter,
  duration,
  episodeCode,
  inProgress,
  itemLink,
  progress,
  useRememberedState,
  useResource,
} from "./ui";

const sortKey = (title: string) => title.replace(/^(the|a|an)\s+/i, "");
const kind = (item: { media_type: string }) =>
  item.media_type === "tv" ? "Series" : "Film";

/** How long since a request last changed: honest age, not a broadcast time. */
export const ago = (seconds: number) => {
  const age = Math.max(0, Date.now() / 1000 - seconds);
  return age < 60
    ? "now"
    : age < 3600
      ? `${Math.floor(age / 60)}m`
      : age < 86400
        ? `${Math.floor(age / 3600)}h`
        : `${Math.floor(age / 86400)}d`;
};
export function Age({ seconds }: { seconds: number }) {
  const value = ago(seconds);
  return (
    <time
      className="slot-time"
      dateTime={new Date(seconds * 1000).toISOString()}
      title={`Updated ${new Date(seconds * 1000).toLocaleString()}`}
    >
      <span aria-hidden="true">{value}</span>
      <span className="sr-only">
        Updated {value === "now" ? "just now" : `${value} ago`}
      </span>
    </time>
  );
}

export const clock = (seconds: number) => {
  const date = new Date(seconds * 1000);
  return new Date().toDateString() === date.toDateString()
    ? date.toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        hourCycle: "h23",
      })
    : date.toLocaleDateString([], { day: "numeric", month: "short" });
};

/** "1–3, 5": episode numbers with runs joined. */
export const episodeRuns = (numbers: number[]) => {
  const sorted = [...new Set(numbers)].sort((a, b) => a - b);
  const runs: string[] = [];
  for (let i = 0; i < sorted.length; i++) {
    let j = i;
    while (j + 1 < sorted.length && sorted[j + 1] === sorted[j] + 1) j++;
    runs.push(j > i ? `${sorted[i]}–${sorted[j]}` : String(sorted[i]));
    i = j;
  }
  return runs.join(", ");
};

/** What a request covers, naming its episodes: "Season 1 · episode 2". */
export const scope = (job: Pick<Job, "media_type" | "wanted_episodes">) =>
  job.media_type === "movie"
    ? "Film"
    : Object.entries(job.wanted_episodes)
        .map(([season, episodes]) =>
          episodes.length
            ? `Season ${season} · episode${episodes.length === 1 ? "" : "s"} ${episodeRuns(episodes)}`
            : `Season ${season}`,
        )
        .join(" / ") || "Series";

function Marked({ text, query }: { text: string; query: string }) {
  const at = query ? text.toLowerCase().indexOf(query.toLowerCase()) : -1;
  if (at < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, at)}
      <mark>{text.slice(at, at + query.length)}</mark>
      {text.slice(at + query.length)}
    </>
  );
}

/** A control's value, shown at once. The address updates as a low-priority
 *  navigation, so a slow device would otherwise show the old value after a press. */
function useShown(value: string) {
  const [shown, setShown] = useState(value);
  useEffect(() => setShown(value), [value]);
  return [shown, setShown] as const;
}

function Choice({
  name,
  label,
  value,
  options,
  onChange,
  className = "",
}: {
  name: string;
  label: string;
  value: string;
  options: [string, ReactNode, string?][];
  onChange: (value: string) => void;
  className?: string;
}) {
  const [shown, setShown] = useShown(value);
  return (
    <fieldset className={`segmented ${className}`}>
      <legend className="sr-only">{label}</legend>
      {options.map(([option, text, accessible]) => (
        <label key={option} title={accessible}>
          <input
            type="radio"
            name={name}
            value={option}
            checked={shown === option}
            onChange={() => {
              setShown(option);
              onChange(option);
            }}
            aria-label={accessible}
          />
          <span>{text}</span>
        </label>
      ))}
    </fieldset>
  );
}

/** What they're part way through, most recent first. */
export const continuingOf = (library: Item[]) =>
  library
    .flatMap((item) =>
      item.assets.filter(inProgress).map((asset) => ({ item, asset })),
    )
    .sort((a, b) => b.asset.watch!.updated - a.asset.watch!.updated)
    .slice(0, 12);

/** Tonight: carry on where they left off. */
export function Tonight({
  continuing,
  limit = 4,
  all,
}: {
  continuing: ReturnType<typeof continuingOf>;
  /** How many show before "more". */
  limit?: number;
  /** Where "See all" goes; with it, no "more" button. */
  all?: string;
}) {
  const location = useLocation();
  const [more, setMore] = useState(false);
  const from = { from: location.pathname + location.search };
  return (
    <section aria-labelledby="tonight">
      <Bar id="tonight" title="Carry on">
        {all && <Link to={all}>See all</Link>}
      </Bar>
      <ol className="tonight">
        {continuing
          .slice(0, more ? 12 : limit)
          .map(({ item, asset }) => {
            const code = episodeCode(asset);
            const art = (
              <>
                <Still
                  src={item.backdrop_url || item.poster_url}
                  lazy
                />
                {asset.state === "ready" && (
                  <span className="play-dot" aria-hidden="true">
                    <Play
                      size={18}
                      fill="currentColor"
                      strokeWidth={0}
                    />
                  </span>
                )}
              </>
            );
            return (
              <li className="tonight-item" key={asset.id}>
                {asset.state === "ready" ? (
                  <Link
                    className="tonight-art"
                    data-nav
                    to={`/watch/${asset.id}`}
                    aria-label={`Resume ${item.title}${code ? " " + code : ""}`}
                  >
                    {art}
                  </Link>
                ) : (
                  <span className="tonight-art">{art}</span>
                )}
                <div className="tonight-text">
                  <h3>
                    <Link to={itemLink(item)} state={from}>
                      {item.title}
                    </Link>
                  </h3>
                  <p className="leader-line">
                    <span>{code || kind(item)}</span>
                    <span className="leader" aria-hidden="true" />
                    <span className="num">
                      {duration(
                        Math.max(
                          0,
                          asset.facts.duration -
                            asset.watch!.position,
                        ),
                      )}{" "}
                      left
                    </span>
                  </p>
                  <Meter
                    value={progress(asset)}
                    label={`Watch progress for ${item.title}`}
                  />
                  {asset.state !== "ready" && (
                    <p className="meta">
                      <Flag value="unavailable" />
                    </p>
                  )}
                </div>
              </li>
            );
          })}
      </ol>
      {!all && continuing.length > limit && (
        <button
          className="btn quiet more"
          aria-expanded={more}
          onClick={() => setMore(!more)}
        >
          {more ? "Fewer" : `${continuing.length - limit} more`}
        </button>
      )}
    </section>
  );
}

/** A household title with nothing stored, beside the collection. */
type Elsewhere = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id: number;
  title: string;
  year: string;
  poster_url?: string | null;
};
type Shelf = { coming: Elsewhere[]; not_stored: Elsewhere[] };
/** A title someone who can only watch asked for. */
export type Asked = Elsewhere & {
  state: "open" | "declined" | "done";
  at: number;
  user_id: string;
  by: string;
  mine: boolean;
};
type Diary = { titles: Entry[]; import?: Import | null };

/** Here (stored), coming (a request under way) or not here (on their list,
 *  or the household's, with nothing stored). */
type Where = "here" | "coming" | "not_here";
type LibraryTitle = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id?: number;
  title: string;
  year?: number;
  poster?: string;
  /** Stored here: the item, with its files and watch progress. */
  item?: Item;
  where: Where;
  /** Waiting for an administrator's OK. */
  asked?: boolean;
  /** On their list: status and rating. */
  entry?: Entry;
  /** When it came (stored) or went on their list. */
  at: number;
};
/** Which titles: everything, the home library's (stored or coming, the
 *  household's), or yours (any status or rating, here or not). */
type From = "" | "home" | "yours";
type Sort = "title" | "recent" | "year" | "oldest";
const VIEW_KEY = "sparrow.library-view";
const PAGE = 200;

const titleLink = (t: LibraryTitle) =>
  t.item ? itemLink(t.item) : `/title/${t.media_type}/${t.tmdb_id}`;
const watchingOf = (t: LibraryTitle) => t.item?.assets.find(inProgress);
/** What Play starts: where they left off, else a film's own file. */
const playable = (t: LibraryTitle) => {
  const going = watchingOf(t);
  if (going?.state === "ready") return { asset: going, resume: true };
  if (t.media_type === "movie") {
    const ready = t.item?.assets.find((a) => a.state === "ready");
    if (ready) return { asset: ready, resume: false };
  }
  return null;
};
/** In the home library (stored, or coming to it): its words for the badge. */
const homeName = (t: LibraryTitle) =>
  t.where === "here" ? "In the home library" : t.where === "coming" ? "Coming to the home library" : "";
/** What a cover link says beyond the title: nothing for what's here. */
const whereWords = (t: LibraryTitle) =>
  t.where === "here" ? "" : t.where === "coming" ? " (coming)" : " (not in the home library)";
const statusOf = (t: LibraryTitle) =>
  t.entry?.status || (watchingOf(t) ? ("watching" as Status) : undefined);
function readView(): "list" | "covers" {
  try {
    return localStorage.getItem(VIEW_KEY) === "covers" ? "covers" : "list";
  } catch {
    return "list";
  }
}

/** The home library and their own titles in one place: what's here (in
 *  colour, with a house badge), what's coming, and what's theirs but not here
 *  (grey, no badge). Everything / Home library / Yours, search, filters and
 *  the List/Covers switch sit at the top; Bring your list adds to theirs. */
export default function Collection({ user }: { user: User }) {
  // Kept between visits (the keys), so coming back shows the library at once.
  const resource = useResource(() => api<Item[]>("/catalogue"), [], "/catalogue");
  const requests = useResource(() => api<Job[]>("/jobs"), [], "/jobs");
  const shelf = useResource(
    () => api<Shelf>("/shelf").catch(() => ({ coming: [], not_stored: [] }) as Shelf),
    [],
    "/shelf",
  );
  const diary = useResource(
    () => api<Diary>("/recommendations/list").catch(() => ({ titles: [] }) as Diary),
    [],
    "/recommendations/list",
  );
  const asks = useResource(
    () => api<{ asks: Asked[] }>("/asks").catch(() => ({ asks: [] as Asked[] })),
    [],
    "/asks",
  );
  const watchOnly = user.role === "viewer";
  useWebSocket(() => {
    void resource.refresh();
    void requests.refresh();
    void shelf.refresh();
    void asks.refresh();
  });
  useEffect(() => {
    const timer = window.setInterval(resource.refresh, 15000);
    return () => clearInterval(timer);
  }, [resource.refresh]);
  // While a list brought over is being matched, read theirs again every few seconds.
  const importing = diary.data?.import?.state === "running";
  // The note on a list brought over shows while it's matched and after, on
  // this visit; an import from another day isn't news (it has no date).
  const [followed, follow] = useRememberedState<boolean>("/library/import");
  useEffect(() => {
    if (importing && !followed) follow(true);
  }, [importing, followed, follow]);
  useEffect(() => {
    if (!importing) return;
    const timer = window.setInterval(diary.refresh, 2500);
    return () => clearInterval(timer);
  }, [importing, diary.refresh]);
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  // Addresses from before: ?state=unfinished|coming|not_stored.
  const old = params.get("state") || "";
  const query = params.get("q") || "";
  const type = params.get("type") || "";
  // Addresses from before: ?show=here|coming (the home library), not_here (theirs).
  const oldShow = params.get("show") || (old === "coming" ? "coming" : old === "not_stored" ? "not_here" : "");
  const whose = (params.get("from") ||
    (oldShow === "here" || oldShow === "coming" ? "home" : oldShow === "not_here" ? "yours" : "")) as From;
  const status = params.get("status") || (old === "unfinished" ? "watching" : "");
  const sort = (params.get("sort") || "title") as Sort;
  const view = params.get("view") === "covers" ? "covers" : params.get("view") === "list" ? "list" : readView();
  // Typed text stays local: syncing it back from a lagging address drops letters.
  const [search, setSearch] = useState(query);
  const [shown, setShown] = useState(PAGE);
  const [undoBar, offerUndo] = useUndo();
  // Bring your list: open from its button, or from ?bring=1 (Tonight's link).
  const [bringing, setBringing] = useState(params.get("bring") === "1");
  function filter(key: string, value: string) {
    // History updates before React finishes the navigation render. Reading it
    // here keeps a preceding change when the next arrives during that render.
    const next = new URLSearchParams(window.location.search);
    next.delete("state");
    next.delete("bring");
    if (next.has("show")) {
      if (whose && !next.has("from")) next.set("from", whose);
      next.delete("show");
    }
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
    setShown(PAGE);
  }
  function setView(next: "list" | "covers") {
    try {
      localStorage.setItem(VIEW_KEY, next);
    } catch {
      /* private browsing: the address still has it */
    }
    filter("view", next);
  }

  const library = resource.data || [];
  const titles = useMemo(() => {
    const out = new Map<string, LibraryTitle>();
    for (const item of library) {
      const key = item.tmdb_id ? `${item.media_type}:${item.tmdb_id}` : `item:${item.id}`;
      if (out.has(key)) continue;
      out.set(key, {
        key,
        media_type: item.media_type,
        tmdb_id: item.tmdb_id,
        title: item.title,
        year: item.year,
        poster: item.poster_url,
        item,
        where: "here",
        at: Math.max(0, ...item.assets.map((a) => a.verified_at || 0)),
      });
    }
    const elsewhere = (t: Elsewhere, where: Where) =>
      !out.has(t.key) &&
      out.set(t.key, {
        key: t.key,
        media_type: t.media_type,
        tmdb_id: t.tmdb_id,
        title: t.title || "Untitled",
        year: Number(t.year) || undefined,
        poster: t.poster_url || undefined,
        where,
        at: 0,
      });
    for (const t of shelf.data?.coming || []) elsewhere(t, "coming");
    if (!watchOnly) for (const t of shelf.data?.not_stored || []) elsewhere(t, "not_here");
    for (const entry of diary.data?.titles || []) {
      const known = out.get(entry.key);
      if (known) {
        known.entry = entry;
        known.at = known.at || entry.at || 0;
        known.poster = known.poster || entry.poster_url || undefined;
        continue;
      }
      out.set(entry.key, {
        key: entry.key,
        media_type: entry.media_type,
        tmdb_id: entry.tmdb_id,
        title: entry.title || "Untitled",
        year: Number(entry.year) || undefined,
        poster: entry.poster_url || undefined,
        where: entry.content === "stored" ? "here" : entry.content === "coming" ? "coming" : "not_here",
        asked: entry.content === "asked",
        entry,
        at: entry.at || 0,
      });
    }
    return [...out.values()];
  }, [library, shelf.data, diary.data, watchOnly]);

  // Searching uses Find's own matching, kept to these titles (search.ts).
  const searchKeys = useMemo(
    () => titles.filter((t) => t.tmdb_id).map((t) => t.key),
    [titles],
  );
  const { matches, why: foundBy } = useWithin(query, searchKeys);
  const why = (t: LibraryTitle) => foundBy(t.key);
  // Turned down and not here: only under Not for me.
  const everyday = useMemo(
    () => titles.filter((t) => !(t.where === "not_here" && t.entry?.status === "not_for_me")),
    [titles],
  );
  const inHome = (t: LibraryTitle) => t.where === "here" || t.where === "coming";
  // Search, type and status first; the counts on Everything/Home library/Yours follow them.
  const matching = useMemo(
    () =>
      (status === "not_for_me" ? titles : everyday).filter(
        (t) =>
          matches(t.title, t.key) &&
          (!type || t.media_type === type) &&
          (!status ||
            (status === "loved" ? t.entry?.rating === "loved" : statusOf(t) === status)),
      ),
    [titles, everyday, type, status, matches],
  );
  const counts = useMemo(
    () => ({
      "": matching.length,
      home: matching.filter(inHome).length,
      yours: matching.filter((t) => !!t.entry).length,
    }),
    [matching],
  );
  const items = useMemo(() => {
    const result = matching.filter((t) => !whose || (whose === "home" ? inHome(t) : !!t.entry));
    const az = (a: LibraryTitle, b: LibraryTitle) =>
      sortKey(a.title).localeCompare(sortKey(b.title));
    // Part way through: the last one watched first.
    const watched = (t: LibraryTitle) =>
      Math.max(0, ...(t.item?.assets.filter(inProgress).map((a) => a.watch!.updated) || []));
    if (sort === "recent") result.sort((a, b) => b.at - a.at || az(a, b));
    else if (sort === "year") result.sort((a, b) => (b.year || 0) - (a.year || 0) || az(a, b));
    else if (sort === "oldest") result.sort((a, b) => (a.year || 9999) - (b.year || 9999) || az(a, b));
    else if (status === "watching") result.sort((a, b) => watched(b) - watched(a) || az(a, b));
    else result.sort(az);
    return result;
  }, [matching, whose, sort, status]);
  const groups = useMemo(() => {
    const keyed = new Map<string, LibraryTitle[]>();
    for (const t of items.slice(0, shown)) {
      const first = sortKey(t.title)[0] || "";
      const key =
        sort === "title" && status !== "watching"
          ? /[a-z]/i.test(first)
            ? first.toUpperCase()
            : "#"
          : "";
      keyed.set(key, [...(keyed.get(key) || []), t]);
    }
    return [...keyed.entries()];
  }, [items, sort, status, shown]);
  const statusCount = (value: string) =>
    titles.filter((t) =>
      value === "loved" ? t.entry?.rating === "loved" : statusOf(t) === value,
    ).length;

  // Marks: shown at once, sent, then the list read again.
  function changeDiary(key: string, change: (entry: Entry) => Entry | null, fresh?: Entry) {
    const list = diary.data?.titles || [];
    const had = list.some((e) => e.key === key);
    const next = had
      ? list.flatMap((e) => {
          if (e.key !== key) return [e];
          const changed = change(e);
          return changed ? [changed] : [];
        })
      : fresh
        ? [...list, change(fresh)!]
        : list;
    diary.setData({ ...(diary.data || { titles: [] }), titles: next });
  }
  function blank(t: LibraryTitle): Entry {
    return {
      key: t.key,
      media_type: t.media_type,
      tmdb_id: t.tmdb_id!,
      title: t.title,
      year: t.year ? String(t.year) : "",
      poster_url: t.poster,
      status: "want",
      rating: null,
      verdict: null,
      episodes: 0,
      requested: false,
      following: false,
      content: t.where === "here" ? "stored" : t.where === "coming" ? "coming" : "not_stored",
      at: Date.now() / 1000,
    };
  }
  // Marks go one at a time, in order (an Undo follows what it undoes); the
  // list is read again once none are waiting.
  const queue = useRef(Promise.resolve());
  const waiting = useRef(0);
  function send(t: LibraryTitle, verdicts: string[]) {
    if (!t.tmdb_id) return;
    const { media_type, tmdb_id } = t;
    waiting.current++;
    const done = () => {
      if (--waiting.current === 0) void diary.refresh();
    };
    queue.current = queue.current.then(() => sendMarks(media_type, tmdb_id!, verdicts)).then(done, done);
  }
  /** Put a title back as it was before a change, here at once and on the server. */
  function restore(t: LibraryTitle, prev: Entry | undefined, removed: boolean) {
    const list = (diary.data?.titles || []).filter((e) => e.key !== t.key);
    diary.setData({ ...(diary.data || { titles: [] }), titles: prev ? [...list, prev] : list });
    send(t, restoreMarks(prev, removed));
  }
  function setStatus(t: LibraryTitle, value: Status | "remove" | "") {
    if (!value) return;
    const prev = t.entry;
    if (value === "remove") changeDiary(t.key, () => null);
    else
      changeDiary(
        t.key,
        (e) => ({
          ...e,
          status: value,
          verdict: verdictOf(value),
          rating: value === "not_for_me" ? null : e.rating,
        }),
        blank(t),
      );
    send(t, [verdictOf(value)]);
    const label = STATUSES.find((s) => s.value === value)?.label;
    offerUndo(
      value === "remove" ? (
        <>
          Took <strong>{t.title}</strong> off your list
        </>
      ) : prev ? (
        <>
          <strong>{t.title}</strong> is now {label}
        </>
      ) : (
        <>
          Added <strong>{t.title}</strong> to your list
        </>
      ),
      () => restore(t, prev, value === "remove"),
    );
  }
  function toggleLoved(t: LibraryTitle) {
    const prev = t.entry;
    if (prev?.rating === "loved") {
      // Off: it stays on their list (Watched, if the heart was all there was).
      const marks = unrateMarks(prev);
      changeDiary(t.key, (e) => ({ ...e, rating: null, verdict: marks.length > 1 ? "seen" : e.verdict }));
      send(t, marks);
      offerUndo(
        <>
          Took the heart off <strong>{t.title}</strong>
        </>,
        () => restore(t, prev, false),
      );
      return;
    }
    changeDiary(
      t.key,
      (e) => ({
        ...e,
        rating: "loved",
        status: e.status === "not_for_me" ? "watched" : e.status,
        verdict: !e.verdict || e.verdict === "dismiss" || e.verdict === "disliked" ? "liked" : e.verdict,
      }),
      { ...blank(t), status: "watched" },
    );
    send(t, ["liked"]);
  }
  /** Didn’t like (the broken heart), the same way: again takes it off, and the
   *  title stays on their list. */
  function toggleDisliked(t: LibraryTitle) {
    const prev = t.entry;
    if (prev?.rating === "disliked") {
      const marks = unrateMarks(prev);
      changeDiary(t.key, (e) => ({ ...e, rating: null, verdict: marks.length > 1 ? "seen" : e.verdict }));
      send(t, marks);
      offerUndo(
        <>
          Took Didn’t like off <strong>{t.title}</strong>
        </>,
        () => restore(t, prev, false),
      );
      return;
    }
    changeDiary(
      t.key,
      (e) => ({
        ...e,
        rating: "disliked",
        status: e.status === "not_for_me" ? "watched" : e.status,
        verdict: !e.verdict || e.verdict === "dismiss" || e.verdict === "liked" ? "disliked" : e.verdict,
      }),
      { ...blank(t), status: "watched" },
    );
    send(t, ["disliked"]);
  }

  const coming = (requests.data || [])
    .filter((job) => job.status !== "complete")
    .sort((a, b) => b.updated_at - a.updated_at);
  const from = { from: location.pathname + location.search };
  // One entry a title, however many asked for it.
  const asked = useMemo(() => {
    const byTitle = new Map<string, Asked & { people: Asked[] }>();
    for (const ask of asks.data?.asks || []) {
      if (ask.state === "done") continue;
      const group = byTitle.get(ask.key);
      if (group) {
        group.people.push(ask);
        group.at = Math.max(group.at, ask.at);
      } else byTitle.set(ask.key, { ...ask, people: [ask] });
    }
    return [...byTitle.values()];
  }, [asks.data]);
  function decline(group: (typeof asked)[number]) {
    asks.setData({ asks: (asks.data?.asks || []).filter((a) => a.key !== group.key) });
    Promise.allSettled(
      group.people.map((ask) =>
        post("/asks/decline", {
          media_type: ask.media_type,
          tmdb_id: ask.tmdb_id,
          user_id: ask.user_id,
        }),
      ),
    ).then(() => void asks.refresh());
  }
  const comingUp = (coming.length > 0 || asked.length > 0) && (
    <section aria-labelledby="coming-up">
      <Bar id="coming-up" title="Coming up" />
      <ol className="slots">
        {asked.map((ask) => (
          <li key={`ask:${ask.key}`}>
            <div className="slot ask-slot">
              <Age seconds={ask.at} />
              <span className="slot-body">
                <Circled>
                  <Link
                    className="ask-title"
                    data-nav
                    to={`/title/${ask.media_type}/${ask.tmdb_id}`}
                    state={from}
                  >
                    <strong>{ask.title}</strong>
                  </Link>
                </Circled>
                <span className="meta">
                  {ask.mine
                    ? ask.state === "declined"
                      ? "Not now"
                      : "You asked for it"
                    : `${[...new Set(ask.people.map((a) => a.by))].join(" and ")} asked for it`}
                </span>
                {!ask.mine && (
                  <span className="ask-actions">
                    <Link
                      className="btn primary"
                      to={`/title/${ask.media_type}/${ask.tmdb_id}?request=1`}
                      state={from}
                    >
                      Request
                    </Link>
                    <button type="button" className="btn" onClick={() => decline(ask)}>
                      Not now
                    </button>
                  </span>
                )}
              </span>
            </div>
          </li>
        ))}
        {coming.map((job) => (
          <li key={job.id}>
            <Link className="slot" data-nav to={`/request/${job.id}`} state={from}>
              <Age seconds={job.updated_at} />
              <span className="slot-body">
                <Circled>
                  <strong>{job.title}</strong>
                </Circled>
                <span className="meta">{scope(job)}</span>
                <RequestProgress job={job} />
              </span>
              <Flag value={job.needs_attention ? "attention" : job.status} />
            </Link>
          </li>
        ))}
      </ol>
    </section>
  );

  /** Their status (coloured ball) and a heart for Loved. */
  const mine = (t: LibraryTitle) =>
    t.tmdb_id ? (
      <MarkControls
        title={t.title}
        status={t.entry?.status}
        rating={t.entry?.rating}
        onList={!!t.entry}
        menuClassName="lib-status"
        placeholder="Add to list"
        onStatus={(value) => setStatus(t, value)}
        onLove={() => toggleLoved(t)}
        onDislike={() => toggleDisliked(t)}
      />
    ) : null;
  /** Play or Resume what's here; Request (or Ask) what isn't. */
  const action = (t: LibraryTitle) => {
    if (t.where === "here") {
      const play = playable(t);
      return play ? (
        <Link className="btn primary lib-play" to={`/watch/${play.asset.id}`} data-nav>
          <Play size={14} fill="currentColor" strokeWidth={0} aria-hidden="true" />
          {play.resume ? "Resume" : "Play"}
        </Link>
      ) : null;
    }
    if (t.where === "coming")
      return <span className="lib-quiet">{t.asked ? "Waiting for OK" : "On its way"}</span>;
    if (t.asked) return <span className="lib-quiet">Waiting for OK</span>;
    if (!t.tmdb_id) return null;
    return (
      <Link
        className="btn lib-request"
        to={`/title/${t.media_type}/${t.tmdb_id}${watchOnly ? "" : "?request=1"}`}
        state={from}
      >
        {watchOnly ? "Ask for it" : "Request"}
      </Link>
    );
  };
  const progressOf = (t: LibraryTitle) => {
    const watching = watchingOf(t);
    return watching ? (
      <span className="lib-progress">
        <Meter value={progress(watching)} label={`Watch progress for ${t.title}`} />
        <span className="meta num">
          {[episodeCode(watching), `${progress(watching)}%`].filter(Boolean).join(" ")}
        </span>
      </span>
    ) : null;
  };

  const loading = !resource.data || !diary.data;
  const nothing =
    !loading && !everyday.length && !shelf.data?.coming.length;
  const bring = (bringing || (nothing && params.get("bring") === "1")) && (
    <Bring<Diary>
      onStarted={(list) => {
        diary.setData(list);
        follow(true);
        setBringing(false);
      }}
    />
  );
  const importNote = diary.data?.import && (importing || followed || bringing) && (
    <ImportNote state={diary.data.import} />
  );
  const filtered = !!(query || type || status || whose);
  const clear = () => {
    setSearch("");
    filter("q", "");
  };
  return (
    <main id="main-content" className="page guide library">
      {/* The same band and search box as Tonight. */}
      <header className="dayband home-band">
        <div className="dayband-inner">
          <h1 className="display">Library</h1>
          {everyday.length > 0 && (
            <form className="finder" role="search" onSubmit={(event) => event.preventDefault()}>
              <label className="finder-field">
                <Search size={24} strokeWidth={2.25} aria-hidden="true" />
                <span className="finder-input">
                  <input
                    type="search"
                    data-search
                    aria-label="Search the library"
                    placeholder={`Search ${everyday.length.toLocaleString()} titles`}
                    maxLength={200}
                    autoComplete="off"
                    spellCheck={false}
                    value={search}
                    onChange={(event) => {
                      setSearch(event.target.value);
                      filter("q", event.target.value);
                    }}
                    onKeyDown={(event) => {
                      if (event.key === "Escape" && search) clear();
                    }}
                  />
                </span>
                {search && (
                  <button type="button" className="finder-clear" aria-label="Clear the search" onClick={clear}>
                    <X size={16} strokeWidth={2.75} />
                  </button>
                )}
              </label>
            </form>
          )}
        </div>
      </header>
      <ErrorNote error={resource.error} retry={resource.refresh} />
      {loading ? (
        (resource.loading || diary.loading) && <Loading page label="Loading the library" />
      ) : nothing ? (
        <>
          {comingUp && <div className="guide-coming-only">{comingUp}</div>}
          {bring}
          {importNote}
          <Empty
            title="Nothing listed yet."
            action={
              user.role === "admin" ? (
                <>
                  <Link className="btn primary" to="/settings/computers">
                    Import your files
                  </Link>
                  <Link className="btn" to="/">
                    Find a title
                  </Link>
                </>
              ) : user.role === "requester" ? (
                <Link className="btn primary" to="/">
                  Find a title
                </Link>
              ) : undefined
            }
          >
            {user.role === "viewer"
              ? "Films and series you can watch will be listed here."
              : user.role === "admin"
                ? "Import films and series you have, or request something new."
                : "Find a film or series and request it."}
          </Empty>
        </>
      ) : (
        <section className="lib" aria-label="Library">
          <div className="lib-tools">
            <div className="lib-filters">
              {/* Whose: the home library's (a house on the cover), or yours
                  (what you've marked or loved, here or not). */}
              <div className="lib-chips lib-from" role="group" aria-label="Show">
                {(
                  [
                    ["", "Everything"],
                    ["home", "Home library"],
                    ["yours", "Yours"],
                  ] as [From, string][]
                ).map(([value, label]) => (
                  <button
                    key={value || "all"}
                    type="button"
                    aria-pressed={whose === value}
                    disabled={!!value && !counts[value] && whose !== value}
                    onClick={() => filter("from", value)}
                  >
                    {value === "home" && <Home size={14} strokeWidth={2.5} aria-hidden="true" />}
                    {label}
                    <span className="num">{counts[value].toLocaleString()}</span>
                  </button>
                ))}
              </div>
              <div className="lib-dropdowns">
                <Dropdown
                  label="Type"
                  value={type}
                  onChange={(value) => filter("type", value)}
                  options={[
                    { value: "", label: "Films and series", short: "All", count: everyday.length },
                    { value: "movie", label: "Films", count: everyday.filter((t) => t.media_type === "movie").length },
                    { value: "tv", label: "Series", count: everyday.filter((t) => t.media_type === "tv").length },
                  ]}
                />
                <Dropdown
                  label="Status"
                  title="Your status"
                  value={status}
                  onChange={(value) => filter("status", value)}
                  options={[
                    { value: "", label: "Any status", short: "Any", count: everyday.length },
                    { separator: true },
                    ...STATUSES.filter((s) => s.value !== "not_for_me").map((s) => ({
                      value: s.value as string,
                      label: s.label,
                      dot: s.dot,
                      count: statusCount(s.value),
                    })),
                    { value: "loved", label: "Loved", count: statusCount("loved") },
                    // Turned down: kept out of everything else, here on its own.
                    ...STATUSES.filter((s) => s.value === "not_for_me").map((s) => ({
                      value: s.value as string,
                      label: s.label,
                      dot: s.dot,
                      count: statusCount(s.value),
                    })),
                  ]}
                />
                <Dropdown
                  label="Sort"
                  title="Sort by"
                  value={sort}
                  onChange={(value) => filter("sort", value === "title" ? "" : value)}
                  options={[
                    { value: "title", label: "A–Z" },
                    { value: "recent", label: "Recently added" },
                    { value: "year", label: "Newest first", short: "Newest" },
                    { value: "oldest", label: "Oldest first", short: "Oldest" },
                  ]}
                />
                <button
                  type="button"
                  className="btn list-bring"
                  aria-expanded={bringing}
                  onClick={() => setBringing(!bringing)}
                >
                  Bring your list
                </button>
              </div>
              <div className="lib-view" role="group" aria-label="View">
                <button
                  type="button"
                  aria-pressed={view === "list"}
                  title="List"
                  onClick={() => setView("list")}
                >
                  <List size={17} strokeWidth={2.5} aria-hidden="true" />
                  <span>List</span>
                </button>
                <button
                  type="button"
                  aria-pressed={view === "covers"}
                  title="Covers"
                  onClick={() => setView("covers")}
                >
                  <LayoutGrid size={16} strokeWidth={2.5} aria-hidden="true" />
                  <span>Covers</span>
                </button>
              </div>
            </div>
          </div>
          {bring}
          {importNote}
          {!items.length ? (
            <Empty
              title={
                whose && !query && !type && !status
                  ? whose === "home"
                    ? "Nothing in the home library yet."
                    : "Nothing of yours yet."
                  : "Nothing in the library matches."
              }
              action={
                filtered ? (
                  <button
                    className="btn"
                    onClick={() => {
                      setSearch("");
                      setParams({ ...(params.get("view") ? { view } : {}) });
                    }}
                  >
                    Clear filters
                  </button>
                ) : undefined
              }
            />
          ) : view === "covers" ? (
            <ul className="covers lib-covers">
              {items.slice(0, shown).map((t) => {
                const watching = watchingOf(t);
                return (
                  <li key={t.key} className={`lib-card ${t.where}`}>
                    <Link
                      className="cover-card"
                      data-nav
                      to={titleLink(t)}
                      state={from}
                      aria-label={`Open ${t.title}${whereWords(t)}`}
                    >
                      <span className="cover-wrap">
                        <Cover title={t.title} src={t.poster} />
                        {homeName(t) && (
                          <span
                            className={`home-badge ${t.where}`}
                            role="img"
                            aria-label={homeName(t)}
                            title={homeName(t)}
                          >
                            <Home size={14} strokeWidth={2.5} aria-hidden="true" />
                          </span>
                        )}
                        {watching && (
                          <Meter value={progress(watching)} label={`Watch progress for ${t.title}`} />
                        )}
                      </span>
                      <span className="cover-title">
                        <Marked text={t.title} query={query} />
                      </span>
                      <span className="meta">
                        {[t.year, kind(t), watching && episodeCode(watching), why(t)]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                      {t.item && t.item.state !== "ready" && <Flag value={t.item.state} />}
                    </Link>
                    <div className="lib-card-mine">{mine(t)}</div>
                    <div className="lib-card-act">{t.where !== "here" && action(t)}</div>
                  </li>
                );
              })}
            </ul>
          ) : (
            <div className="index lib-index">
              {groups.map(([key, rows]) => (
                <section key={key || "all"} className="index-group">
                  {key && <h3 className="index-tab">{key}</h3>}
                  <ul>
                    {rows.map((t) => (
                      <li key={t.key} className={`lib-entry ${t.where}`}>
                        {/* The cover opens it too; the title is the one link keys reach. */}
                        <Link
                          className="lib-cover"
                          to={titleLink(t)}
                          state={from}
                          tabIndex={-1}
                          aria-hidden="true"
                        >
                          <Cover title={t.title} src={t.poster} />
                        </Link>
                        <Link
                          className="lib-link"
                          data-nav
                          to={titleLink(t)}
                          state={from}
                          aria-label={`Open ${t.title}${whereWords(t)}`}
                        >
                          <span className="entry-line">
                            <span className="entry-title">
                              <Marked text={t.title} query={query} />
                            </span>
                            <span className="leader" aria-hidden="true" />
                            <span className="entry-meta num">
                              {[t.year, kind(t), why(t)].filter(Boolean).join(" · ")}
                            </span>
                          </span>
                        </Link>
                        <div className="lib-notes">
                          {homeName(t) && (
                            <span className={`home-tag ${t.where}`} title={homeName(t)}>
                              <Home size={13} strokeWidth={2.5} aria-hidden="true" />
                              {t.where === "here" ? "Home library" : "Coming"}
                            </span>
                          )}
                          {mine(t)}
                          {progressOf(t)}
                          {t.item && t.item.state !== "ready" && <Flag value={t.item.state} />}
                        </div>
                        <div className="lib-act">{action(t)}</div>
                      </li>
                    ))}
                  </ul>
                </section>
              ))}
            </div>
          )}
          {items.length > shown && (
            <button type="button" className="btn quiet lib-more" onClick={() => setShown(shown + PAGE)}>
              Show {Math.min(PAGE, items.length - shown).toLocaleString()} more
            </button>
          )}
          {query.trim() && (
            <Link className="lib-elsewhere" to={`/?q=${encodeURIComponent(query.trim())}`}>
              <Search size={18} strokeWidth={2.25} aria-hidden="true" />
              <span>
                <strong>Not here?</strong> Look for “{query.trim()}” in everything Sparrow can get
              </span>
              <ArrowRight size={18} strokeWidth={2.25} aria-hidden="true" />
            </Link>
          )}
        </section>
      )}
      {undoBar}
    </main>
  );
}

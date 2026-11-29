import { useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import {
  Check,
  ChevronLeft,
  ChevronRight,
  RefreshCw,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";
import { api, post } from "./api";
import { Tick } from "./Brand";
import { Bar, Cover } from "./ui";

type Pick = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id: number;
  title: string;
  year: string;
  poster_url?: string | null;
  reason: string;
  in_library: boolean;
};
type Shelf = { id: string; title: string; kind: string; titles: Pick[] };
type Watched = Omit<Pick, "reason" | "in_library"> & { item_id: string };
type Cadence = "daily" | "weekly" | "off";
type Kinds = "both" | "movie" | "tv";
type Verdict = "dismiss" | "seen" | "liked" | "disliked" | "clear";
type Picks = {
  titles: Pick[];
  shelves: Shelf[];
  rate: Watched[];
  persona: string;
  settings: { cadence: Cadence; kinds: Kinds };
  state: "new" | "running" | "ready";
  cold: boolean;
  message: string;
};

const put = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(body) });
const kindName = (pick: { year: string; media_type: string }) =>
  [pick.year, pick.media_type === "tv" ? "Series" : "Film"]
    .filter(Boolean)
    .join(" · ");

/** For you: top picks from what this person watches, shelves around their
 *  taste (and one past it), and the titles they watched lately to say
 *  whether they liked. Fresh on their schedule. */
export default function ForYou({ owned }: { owned: Set<string> }) {
  const [data, setData] = useState<Picks>();
  const [error, setError] = useState("");
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const running = data?.state === "running";

  const load = () =>
    api<Picks>("/recommendations").then(
      (next) => {
        setData(next);
        setError("");
      },
      (e) => setError((e as Error).message),
    );
  useEffect(() => {
    void load();
  }, []);
  // While new picks are being chosen, look again every few seconds.
  useEffect(() => {
    if (!running) return;
    const timer = window.setTimeout(load, 3000);
    return () => clearTimeout(timer);
  }, [data]);

  function act(promise: Promise<Picks>) {
    promise.then(
      (next) => {
        setData(next);
        setError("");
      },
      (e) => setError((e as Error).message),
    );
  }
  function settle(change: Partial<Picks["settings"]>) {
    if (!data) return;
    const settings = { ...data.settings, ...change };
    setData({ ...data, settings });
    act(put<Picks>("/recommendations/settings", settings));
  }
  function say(title: { key: string; media_type: string; tmdb_id: number }, verdict: Verdict) {
    setHidden((was) => new Set(was).add(title.key));
    act(
      post<Picks>("/recommendations/feedback", {
        media_type: title.media_type,
        tmdb_id: title.tmdb_id,
        verdict,
      }),
    );
  }

  if (!data) return error ? <p className="muted for-you-note">{error}</p> : null;
  const { cadence, kinds } = data.settings;
  const keep = (pick: Pick) =>
    !hidden.has(pick.key) && (kinds === "both" || pick.media_type === kinds);
  const titles = data.titles.filter(keep);
  const shelves = (data.shelves || [])
    .map((shelf) => ({ ...shelf, titles: shelf.titles.filter(keep) }))
    .filter((shelf) => shelf.titles.length > 0);
  const rate = (data.rate || []).filter((title) => !hidden.has(title.key));
  const note =
    cadence === "off"
      ? "Off. Choose daily or weekly for picks from what you watch."
      : error || data.message;
  const on = cadence !== "off";
  return (
    <section className="for-you" aria-labelledby="for-you" aria-busy={running}>
      <Bar id="for-you" title="For you">
        {running && <span className="bar-note">Choosing…</span>}
        {on && (
          <select
            className="bar-select"
            aria-label="Show"
            value={kinds}
            onChange={(event) => settle({ kinds: event.target.value as Kinds })}
          >
            <option value="both">All</option>
            <option value="movie">Films</option>
            <option value="tv">Series</option>
          </select>
        )}
        <select
          className="bar-select"
          aria-label="New picks"
          title="How often new picks arrive"
          value={cadence}
          onChange={(event) =>
            settle({ cadence: event.target.value as Cadence })
          }
        >
          <option value="daily">Daily</option>
          <option value="weekly">Weekly</option>
          <option value="off">Off</option>
        </select>
        {on && (
          <button
            type="button"
            className="icon-btn for-you-refresh"
            aria-label="New picks now"
            title="New picks now"
            disabled={running}
            onClick={() => act(post<Picks>("/recommendations/refresh"))}
          >
            <RefreshCw
              size={16}
              strokeWidth={2.5}
              className={running ? "spin" : undefined}
            />
          </button>
        )}
      </Bar>
      {on && (data.persona || data.cold) && (
        <p className="for-you-persona">
          {data.cold
            ? "Popular this week. Say what you’ve seen and liked, and these become yours."
            : data.persona}
        </p>
      )}
      {note && <p className="muted for-you-note">{note}</p>}
      {on && titles.length > 0 && (
        <ul className="covers for-you-picks">
          {titles.map((pick) => (
            <PickCard
              key={pick.key}
              pick={pick}
              owned={owned}
              reason
              onSay={(verdict) => say(pick, verdict)}
            />
          ))}
        </ul>
      )}
      {on && running && !titles.length && (
        <p className="muted for-you-note">Choosing your picks…</p>
      )}
      {on && rate.length > 0 && (
        <Row id="for-you-rate" title="What did you think?">
          {rate.map((title) => (
            <li key={title.key} className="rate">
              <Link
                className="cover-card"
                to={`/title/${title.media_type}/${title.tmdb_id}`}
              >
                <span className="cover-wrap">
                  <Cover title={title.title} src={title.poster_url || undefined} />
                </span>
                <span className="cover-title">{title.title}</span>
              </Link>
              <span className="rate-actions">
                <button
                  type="button"
                  className="rate-action"
                  aria-label={`Liked ${title.title}`}
                  title="Liked it"
                  onClick={() => say(title, "liked")}
                >
                  <ThumbsUp size={17} strokeWidth={2.25} />
                </button>
                <button
                  type="button"
                  className="rate-action"
                  aria-label={`Didn’t like ${title.title}`}
                  title="Didn’t like it"
                  onClick={() => say(title, "disliked")}
                >
                  <ThumbsDown size={17} strokeWidth={2.25} />
                </button>
              </span>
            </li>
          ))}
        </Row>
      )}
      {on &&
        shelves.map((shelf) => (
          <Row key={shelf.id} id={`shelf-${shelf.id}`} title={shelf.title}>
            {shelf.titles.map((pick) => (
              <PickCard
                key={pick.key}
                pick={pick}
                owned={owned}
                onSay={(verdict) => say(pick, verdict)}
              />
            ))}
          </Row>
        ))}
    </section>
  );
}

/** A named row of covers that scrolls sideways, with arrows for a mouse. */
function Row({
  id,
  title,
  children,
}: {
  id: string;
  title: string;
  children: React.ReactNode;
}) {
  const list = useRef<HTMLUListElement>(null);
  const [ends, setEnds] = useState({ start: true, end: false });
  const measure = () => {
    const el = list.current;
    if (!el) return;
    setEnds({
      start: el.scrollLeft < 8,
      end: el.scrollLeft + el.clientWidth > el.scrollWidth - 8,
    });
  };
  useEffect(() => {
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, []);
  // A page at a time: the covers in view plus the gap before the next.
  const move = (direction: number) => {
    const el = list.current;
    if (!el) return;
    const gap = parseFloat(getComputedStyle(el).columnGap) || 0;
    el.scrollBy({ left: direction * (el.clientWidth + gap), behavior: "smooth" });
  };
  return (
    <section className="shelf" aria-labelledby={id}>
      <div className="shelf-head">
        <h3 id={id}>{title}</h3>
        {!(ends.start && ends.end) && (
          <span className="shelf-arrows">
            <button
              type="button"
              className="shelf-arrow"
              aria-label={`Back: ${title}`}
              disabled={ends.start}
              onClick={() => move(-1)}
            >
              <ChevronLeft size={18} strokeWidth={2.5} />
            </button>
            <button
              type="button"
              className="shelf-arrow"
              aria-label={`More: ${title}`}
              disabled={ends.end}
              onClick={() => move(1)}
            >
              <ChevronRight size={18} strokeWidth={2.5} />
            </button>
          </span>
        )}
      </div>
      <ul className="shelf-row" ref={list} onScroll={measure}>
        {children}
      </ul>
    </section>
  );
}

/** One recommended title. Seen it asks whether they liked it; Not for me
 *  takes it away. */
function PickCard({
  pick,
  owned,
  reason = false,
  onSay,
}: {
  pick: Pick;
  owned: Set<string>;
  reason?: boolean;
  onSay: (verdict: Verdict) => void;
}) {
  const location = useLocation();
  const [asking, setAsking] = useState(false);
  const here =
    pick.in_library || owned.has(`${pick.media_type}:${pick.tmdb_id}`);
  return (
    <li className={`pick ${asking ? "asking" : ""}`}>
      <Link
        className="cover-card"
        data-nav
        to={`/title/${pick.media_type}/${pick.tmdb_id}`}
        state={{ from: location.pathname + location.search }}
        title={reason ? undefined : pick.reason}
      >
        <span className="cover-wrap">
          <Cover title={pick.title} src={pick.poster_url || undefined} />
        </span>
        <span className="cover-title">
          {pick.title}
          {here && (
            <span className="owned" title="In your collection">
              <Tick />
              <span className="sr-only">In your collection</span>
            </span>
          )}
        </span>
        <span className="meta num">{kindName(pick)}</span>
        {reason && <span className="pick-reason">{pick.reason}</span>}
      </Link>
      {asking ? (
        <span className="pick-ask" role="group" aria-label={`Did you like ${pick.title}?`}>
          <span className="pick-ask-q">Liked it?</span>
          <button
            type="button"
            className="pick-action"
            aria-label={`Liked ${pick.title}`}
            title="Liked it"
            onClick={() => onSay("liked")}
          >
            <ThumbsUp size={15} strokeWidth={2.5} />
          </button>
          <button
            type="button"
            className="pick-action"
            aria-label={`Didn’t like ${pick.title}`}
            title="Didn’t like it"
            onClick={() => onSay("disliked")}
          >
            <ThumbsDown size={15} strokeWidth={2.5} />
          </button>
          <button
            type="button"
            className="pick-skip"
            onClick={() => onSay("seen")}
          >
            Skip
          </button>
        </span>
      ) : (
        <span className="pick-actions">
          <button
            type="button"
            className="pick-action"
            aria-label={`Seen ${pick.title}`}
            title="Seen it"
            onClick={() => setAsking(true)}
          >
            <Check size={15} strokeWidth={3} />
          </button>
          <button
            type="button"
            className="pick-action"
            aria-label={`Not for me: ${pick.title}`}
            title="Not for me"
            onClick={() => onSay("dismiss")}
          >
            <X size={15} strokeWidth={3} />
          </button>
        </span>
      )}
    </li>
  );
}

/** On a title: did you like it? Two quiet thumbs beside the ⓘ; the one
 *  pressed is remembered for For you, and pressing it again forgets it. */
export function Liked({
  mediaType,
  tmdbId,
  title,
}: {
  mediaType: "movie" | "tv";
  tmdbId: number;
  title: string;
}) {
  const [verdict, setVerdict] = useState<string>();
  useEffect(() => {
    api<{ verdict: string }>(`/recommendations/verdict/${mediaType}/${tmdbId}`)
      .then((answer) => setVerdict(answer.verdict))
      .catch(() => setVerdict(""));
  }, [mediaType, tmdbId]);
  if (verdict === undefined) return null;
  function choose(next: "liked" | "disliked") {
    const was = verdict;
    const chosen = verdict === next ? "clear" : next;
    setVerdict(chosen === "clear" ? "" : chosen);
    post("/recommendations/feedback", {
      media_type: mediaType,
      tmdb_id: tmdbId,
      verdict: chosen,
    }).catch(() => setVerdict(was));
  }
  return (
    <>
      <button
        className={`icon-button liked ${verdict === "liked" ? "on" : ""}`}
        aria-pressed={verdict === "liked"}
        aria-label={`Liked ${title}`}
        title={verdict === "liked" ? "You liked this" : "Liked it"}
        onClick={() => choose("liked")}
      >
        <ThumbsUp
          size={18}
          strokeWidth={2}
          fill={verdict === "liked" ? "currentColor" : "none"}
        />
      </button>
      <button
        className={`icon-button liked ${verdict === "disliked" ? "on" : ""}`}
        aria-pressed={verdict === "disliked"}
        aria-label={`Didn’t like ${title}`}
        title={verdict === "disliked" ? "You didn’t like this" : "Didn’t like it"}
        onClick={() => choose("disliked")}
      >
        <ThumbsDown
          size={18}
          strokeWidth={2}
          fill={verdict === "disliked" ? "currentColor" : "none"}
        />
      </button>
    </>
  );
}

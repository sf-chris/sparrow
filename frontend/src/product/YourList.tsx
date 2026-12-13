import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useLocation } from "react-router-dom";
import { Search, X } from "lucide-react";
import { api, post } from "./api";
import { Cover, useRememberedState } from "./ui";
import { Dropdown } from "./Dropdown";
import { restoreMarks, sendMarks, unrateMarks } from "./marks";
import MarkControls from "./Marks";
import { useWithin } from "./search";
import { useUndo } from "./Undo";

type Mark = "liked" | "seen" | "want";
type Status = "watching" | "watched" | "want" | "dropped" | "not_for_me";
/** What is stored for it here. */
type Content = "stored" | "coming" | "asked" | "not_stored";
type Entry = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id: number;
  title: string;
  year: string;
  poster_url?: string | null;
  status: Status;
  rating: "loved" | "disliked" | null;
  /** Their own mark; none when it's here from watching, a request or following. */
  verdict: string | null;
  episodes: number;
  requested: boolean;
  following: boolean;
  content: Content;
};
type Import = {
  state: "running" | "done" | "failed";
  total: number;
  done: number;
  matched: number;
  missed: string[];
  message?: string;
};
type List = {
  titles: Entry[];
  counts: Partial<Record<Status | "loved", number>>;
  contents?: Partial<Record<Content, number>>;
  import?: Import | null;
};

const SHOWS: [Status | "loved" | "", string][] = [
  ["", "All"],
  ["watching", "Watching"],
  ["watched", "Watched"],
  ["loved", "Loved"],
  ["want", "To watch"],
  ["dropped", "Dropped"],
  ["not_for_me", "Not for me"],
];
const MARK_NAME: Record<Mark, string> = { liked: "Loved", want: "To watch", seen: "Watched" };
/** Where it is, in words, for what the cover's colour doesn't say: here is in
 *  colour and not here grey, so only coming and asked for are named. */
const CONTENT_NAME: Record<Content, string> = {
  stored: "",
  coming: "Coming",
  asked: "Asked for",
  not_stored: "",
};
/** Where they are with a title, as its menu offers it, and the mark each
 *  sends. What they thought is apart: the heart and broken heart beside it. */
const CHOICES: [Status, string, string][] = [
  ["want", "To watch", "want"],
  ["watching", "Watching", "watching"],
  ["watched", "Watched", "seen"],
  ["dropped", "Dropped", "dropped"],
  ["not_for_me", "Not for me", "dismiss"],
];
/** A rating and the mark it sends. */
const RATES: ["loved" | "disliked", string, "liked" | "disliked"][] = [
  ["loved", "Loved", "liked"],
  ["disliked", "Didn’t like", "disliked"],
];
const SHOW = 120;

/** Your list: what you watch, rate and want to watch. Watching in Sparrow
 *  adds to it by itself; you can change any title's status or take it off.
 *  For you is made from exactly this list. Nothing downloads from here. */
export default function YourList() {
  // The list as last seen shows at once while it's read again.
  const [list, setList] = useRememberedState<List>("/recommendations/list");
  const [error, setError] = useState("");
  const [show, setShow] = useState<Status | "loved" | "">("");
  const [content, setContent] = useState<"stored" | "coming" | "not_stored" | "">("");
  const [shown, setShown] = useState(SHOW);
  const [bringing, setBringing] = useState(false);
  const location = useLocation();

  function load() {
    api<List>("/recommendations/list").then(
      (next) => {
        setList(next);
        setError("");
      },
      (e) => setError((e as Error).message),
    );
  }
  useEffect(load, []);
  // While a list is being matched, look again every few seconds.
  const running = list?.import?.state === "running";
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(load, 2500);
    return () => clearInterval(timer);
  }, [running]);

  const [undoBar, offerUndo] = useUndo();
  function change(entry: Entry, value: string) {
    if (!list) return;
    const verdict = value === "remove" ? "remove" : CHOICES.find(([v]) => v === value)?.[2];
    if (!verdict) return;
    const titles =
      value === "remove"
        ? list.titles.filter((t) => t.key !== entry.key)
        : list.titles.map((t) =>
            t.key === entry.key
              ? {
                  ...t,
                  status: value as Status,
                  // Not for me and a rating don't go together.
                  rating: value === "not_for_me" ? null : t.rating,
                  verdict,
                }
              : t,
          );
    send(entry, [verdict], titles);
    const label = CHOICES.find(([v]) => v === value)?.[1];
    offerUndo(
      value === "remove" ? (
        <>
          Took <strong>{entry.title}</strong> off your list
        </>
      ) : (
        <>
          <strong>{entry.title}</strong> is now {label}
        </>
      ),
      () => restore(entry, value === "remove"),
    );
  }
  /** Loved or Didn’t like, apart from where they are with it; again takes it
   *  away, and the title stays on the list. */
  function rate(entry: Entry, rating: "loved" | "disliked") {
    if (!list) return;
    const off = entry.rating === rating;
    const marks = off ? unrateMarks(entry) : [RATES.find(([r]) => r === rating)![2]];
    const titles = list.titles.map((t) =>
      t.key === entry.key
        ? {
            ...t,
            rating: off ? null : rating,
            verdict: off && marks.length > 1 ? "seen" : t.verdict,
            // Rated: watched after all, unless they said where they are.
            status: !off && t.status === "not_for_me" ? ("watched" as Status) : t.status,
          }
        : t,
    );
    send(entry, marks, titles);
    if (off)
      offerUndo(
        <>
          Took {rating === "loved" ? "Loved" : "Didn’t like"} off <strong>{entry.title}</strong>
        </>,
        () => restore(entry, false),
      );
  }
  /** Put a title back as it was (Undo). */
  function restore(prev: Entry, removed: boolean) {
    setList((now) =>
      now && { ...now, titles: [...now.titles.filter((t) => t.key !== prev.key), prev] },
    );
    send(prev, restoreMarks(prev, removed));
  }
  // Marks go one at a time, in order; the list is read again once none wait.
  const queue = useRef(Promise.resolve());
  const waiting = useRef(0);
  function send(entry: Entry, verdicts: string[], titles?: Entry[]) {
    if (titles && list) setList({ ...list, titles });
    waiting.current++;
    const done = () => {
      if (--waiting.current === 0) load();
    };
    queue.current = queue.current
      .then(() => sendMarks(entry.media_type, entry.tmdb_id, verdicts))
      .then(done, (e) => {
        setError((e as Error).message);
        done();
      });
  }

  const [query, setQuery] = useState("");
  const searchKeys = useMemo(() => (list?.titles || []).map((t) => t.key), [list]);
  const { matches, why } = useWithin(query, searchKeys);
  const titles = useMemo(
    () =>
      (list?.titles || []).filter(
        (t) =>
          matches(t.title, t.key) &&
          (show === "loved"
            ? t.rating === "loved"
            : show
              ? t.status === show
              : t.status !== "not_for_me") &&
          (!content ||
            t.content === content ||
            (content === "not_stored" && t.content === "asked")),
      ),
    [list, show, content, matches],
  );
  const total = (list?.titles || []).filter((t) => t.status !== "not_for_me").length;
  const empty = list && !list.titles.length && !running;
  const counts = list?.counts || {};
  const contents = list?.contents || {};
  const away = (contents.not_stored || 0) + (contents.asked || 0);
  return (
    <main id="main-content" className="page guide library your-list for-you">
      {/* The same band and search box as Tonight and the Library. */}
      <header className="dayband home-band">
        <div className="dayband-inner">
          <h1 className="display">Your list</h1>
          {list && list.titles.length > 0 && (
            <form className="finder" role="search" onSubmit={(event) => event.preventDefault()}>
              <label className="finder-field">
                <Search size={24} strokeWidth={2.25} aria-hidden="true" />
                <span className="finder-input">
                  <input
                    type="search"
                    data-search
                    aria-label="Search your list"
                    placeholder={`Search ${list.titles.length.toLocaleString()} titles`}
                    maxLength={200}
                    autoComplete="off"
                    spellCheck={false}
                    value={query}
                    onChange={(event) => {
                      setQuery(event.target.value);
                      setShown(SHOW);
                    }}
                    onKeyDown={(event) => {
                      if (event.key === "Escape" && query) setQuery("");
                    }}
                  />
                </span>
                {query && (
                  <button type="button" className="finder-clear" aria-label="Clear the search" onClick={() => setQuery("")}>
                    <X size={16} strokeWidth={2.75} />
                  </button>
                )}
              </label>
            </form>
          )}
        </div>
      </header>
      <section className="lib" aria-label="Your list">
        {list && list.titles.length > 0 && (
          <div className="lib-tools">
            <div className="lib-filters">
              <div className="lib-chips" role="group" aria-label="Show">
                {SHOWS.map(([value, label]) => (
                  <button
                    key={value || "all"}
                    type="button"
                    aria-pressed={show === value}
                    disabled={!!value && !counts[value] && show !== value}
                    onClick={() => {
                      setShow(value);
                      setShown(SHOW);
                    }}
                  >
                    {label}
                    <span className="num">{(value ? counts[value] || 0 : total).toLocaleString()}</span>
                  </button>
                ))}
              </div>
              <div className="lib-dropdowns">
                <Dropdown
                  label="Where"
                  title="Where it is"
                  value={content}
                  onChange={(value) => {
                    setContent(value);
                    setShown(SHOW);
                  }}
                  options={[
                    { value: "", label: "Here or not", short: "Any" },
                    { separator: true },
                    { value: "stored", label: "Here", count: contents.stored || 0 },
                    { value: "coming", label: "Coming", count: contents.coming || 0 },
                    { value: "not_stored", label: "Not here", count: away },
                  ]}
                />
                <button
                  type="button"
                  className="btn list-bring"
                  aria-expanded={bringing || !!empty}
                  onClick={() => setBringing(!bringing)}
                >
                  Bring your list
                </button>
              </div>
            </div>
          </div>
        )}
        <p className="muted list-lede">
          {total ? `${total.toLocaleString()} titles` : "Titles"} you’ve watched, rated or saved. For you is
          made from these.
        </p>
        {(bringing || empty) && <Bring onStarted={setList} />}
        {list?.import && <ImportNote state={list.import} />}
        {error && <p className="muted for-you-note">{error}</p>}
        {list && list.titles.length > 0 && !titles.length && (
          <p className="muted for-you-note">{query ? "Nothing on your list matches." : "Nothing here yet."}</p>
        )}
        {titles.length > 0 && (
          <ul className="covers list-covers">
            {titles.slice(0, shown).map((t) => (
              // Not here: the cover is grey (as in the Library), no words.
              <li key={t.key} className={`pick level ${t.content === "stored" ? "" : "away"}`}>
                <Link
                  className="cover-card"
                  data-nav
                  to={`/title/${t.media_type}/${t.tmdb_id}`}
                  state={{ from: location.pathname }}
                >
                  <span className="cover-wrap">
                    <Cover title={t.title} src={t.poster_url || undefined} />
                  </span>
                  <span className="cover-title">{t.title || "Untitled"}</span>
                  <span className="meta num">
                    {[t.year, t.media_type === "tv" ? "Series" : "Film", why(t.key)].filter(Boolean).join(" · ")}
                  </span>
                  <span className={`content-state ${t.content}`}>
                    {[
                      CONTENT_NAME[t.content],
                      t.episodes ? `${t.episodes} episode${t.episodes === 1 ? "" : "s"}` : "",
                      !t.verdict && t.status === "want" ? (t.requested ? "Requested" : t.following ? "Following" : "") : "",
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                </Link>
                <MarkControls
                  className="list-controls"
                  menuClassName="list-status"
                  title={t.title}
                  status={t.status}
                  rating={t.rating}
                  onList
                  onStatus={(value) => change(t, value)}
                  onLove={() => rate(t, "loved")}
                  onDislike={() => rate(t, "disliked")}
                />
              </li>
            ))}
          </ul>
        )}
        {titles.length > shown && (
          <button type="button" className="btn quiet list-more" onClick={() => setShown(shown + SHOW)}>
            Show more
          </button>
        )}
      </section>
      {undoBar}
    </main>
  );
}

/** Paste titles or upload a Letterboxd or IMDb export. */
function Bring({ onStarted }: { onStarted: (list: List) => void }) {
  const [text, setText] = useState("");
  const [filename, setFilename] = useState("");
  const [verdict, setVerdict] = useState<Mark>("liked");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function read(file: File) {
    setFilename(file.name);
    setText(await file.text());
  }
  async function start(event: FormEvent) {
    event.preventDefault();
    if (!text.trim()) return;
    setBusy(true);
    setError("");
    try {
      onStarted(await post<List>("/recommendations/import", { text, filename, verdict }));
      setText("");
      setFilename("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const csv = /\.csv$/i.test(filename);
  return (
    <form className="taste-panel bring-list" onSubmit={start}>
      <div className="taste-field">
        <label htmlFor="bring-text">Titles</label>
        <textarea
          id="bring-text"
          rows={5}
          placeholder={"One per line:\nHeat (1995)\nThe Bear"}
          value={csv ? `${filename} · ${text.split("\n").length - 1} rows` : text}
          readOnly={csv}
          onChange={(event) => setText(event.target.value)}
        />
        <span />
      </div>
      <div className="taste-field">
        <label htmlFor="bring-file">Or a file</label>
        <input
          id="bring-file"
          type="file"
          accept=".csv,.txt,text/csv,text/plain"
          onChange={(event) => event.target.files?.[0] && void read(event.target.files[0])}
        />
        <span />
      </div>
      <p className="muted bring-help">
        Letterboxd: Settings → Data → Export, then ratings.csv, watched.csv or watchlist.csv from
        the zip. IMDb: Your ratings or Watchlist → Export. Ratings become Loved, Watched or Didn’t
        like; a watchlist is To watch.
      </p>
      {!csv && (
        <div className="taste-field">
          <span className="field-label">These are</span>
          <div className="segmented" role="radiogroup" aria-label="These are">
            {(["liked", "seen", "want"] as Mark[]).map((value) => (
              <label key={value}>
                <input
                  type="radio"
                  name="bring-mark"
                  checked={verdict === value}
                  onChange={() => setVerdict(value)}
                />
                <span>{MARK_NAME[value]}</span>
              </label>
            ))}
          </div>
          <span />
        </div>
      )}
      <div className="bring-go">
        <button type="submit" className="btn primary" disabled={busy || !text.trim()}>
          Add to your list
        </button>
        <span className="muted">Nothing downloads.</span>
        {error && <span className="bring-error">{error}</span>}
      </div>
    </form>
  );
}

function ImportNote({ state }: { state: Import }) {
  if (state.state === "running")
    return (
      <p className="for-you-note" aria-live="polite">
        Matching your list… {state.done.toLocaleString()} of {state.total.toLocaleString()}
      </p>
    );
  if (state.state === "failed")
    return <p className="for-you-note">Couldn’t finish your list: {state.message || "try again"}.</p>;
  if (!state.total) return null;
  return (
    <p className="for-you-note" aria-live="polite">
      Added {state.matched.toLocaleString()} of {state.total.toLocaleString()}.
      {state.missed.length > 0 && <> Couldn’t find: {state.missed.slice(0, 8).join(", ")}
        {state.total - state.matched > 8 ? ` and ${(state.total - state.matched - 8).toLocaleString()} more` : ""}.</>}
    </p>
  );
}

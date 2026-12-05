import { useEffect, useMemo, useState, type FormEvent } from "react";
import { Link, useLocation } from "react-router-dom";
import { api, post } from "./api";
import { Cover, Page } from "./ui";

type Mark = "liked" | "seen" | "want";
/** What is stored for a saved title. */
type Content = "stored" | "requested" | "not_stored";
type Saved = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id: number;
  title: string;
  year: string;
  poster_url?: string | null;
  /** Their mark; none for a title saved by being downloaded. */
  verdict: Mark | null;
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
  titles: Saved[];
  counts: Partial<Record<Mark, number>>;
  contents?: Partial<Record<Content, number>>;
  import?: Import | null;
};

const MARKS: [Mark | "", string][] = [
  ["", "All"],
  ["liked", "Loved"],
  ["want", "To watch"],
  ["seen", "Seen"],
];
const MARK_NAME: Record<Mark, string> = { liked: "Loved", want: "To watch", seen: "Seen" };
const CONTENTS: [Content | "", string][] = [
  ["", "Any"],
  ["stored", "Stored"],
  ["requested", "Requested"],
  ["not_stored", "Not stored"],
];
const CONTENT_NAME: Record<Content, string> = {
  stored: "Stored",
  requested: "Requested",
  not_stored: "Not stored",
};
const SHOW = 120;

/** Your list: everything saved. What you loved, have seen or want to watch,
 *  from title pages or a list you brought over, and everything downloaded
 *  (still saved when its files are removed). Each title says what is stored
 *  for it: stored, requested or not stored. Nothing downloads until it is
 *  requested on its page. */
export default function YourList() {
  const [list, setList] = useState<List>();
  const [error, setError] = useState("");
  const [mark, setMark] = useState<Mark | "">("");
  const [content, setContent] = useState<Content | "">("");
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

  const titles = useMemo(
    () =>
      (list?.titles || []).filter(
        (t) => (!mark || t.verdict === mark) && (!content || t.content === content),
      ),
    [list, mark, content],
  );
  const total = list?.titles.length || 0;
  const empty = list && !total && !running;
  return (
    <Page
      title="Your list"
      className="your-list for-you"
      lede={
        <>
          {total ? `${total.toLocaleString()} saved titles` : "Saved titles"}: what you love, have
          seen or want to watch, and everything downloaded. Each shows whether it’s stored; request
          one on its page when you want it.
        </>
      }
      action={
        <button
          type="button"
          className="btn"
          aria-expanded={bringing || !!empty}
          onClick={() => setBringing(!bringing)}
        >
          Bring your list
        </button>
      }
    >
      {(bringing || empty) && <Bring onStarted={setList} />}
      {list?.import && <ImportNote state={list.import} />}
      {error && <p className="muted for-you-note">{error}</p>}
      {total > 0 && (
        <div className="segmented list-marks" role="radiogroup" aria-label="Show">
          {MARKS.map(([value, label]) => (
            <label key={value || "all"}>
              <input
                type="radio"
                name="mark"
                checked={mark === value}
                onChange={() => {
                  setMark(value);
                  setShown(SHOW);
                }}
              />
              <span>
                {label}
                {value && list?.counts[value] ? ` ${list.counts[value]}` : ""}
              </span>
            </label>
          ))}
        </div>
      )}
      {total > 0 && (
        <div className="segmented list-marks" role="radiogroup" aria-label="Stored">
          {CONTENTS.map(([value, label]) => (
            <label key={value || "everything"}>
              <input
                type="radio"
                name="content"
                checked={content === value}
                onChange={() => {
                  setContent(value);
                  setShown(SHOW);
                }}
              />
              <span>
                {label}
                {value && list?.contents?.[value] ? ` ${list.contents[value]}` : ""}
              </span>
            </label>
          ))}
        </div>
      )}
      {titles.length > 0 && (
        <ul className="covers list-covers">
          {titles.slice(0, shown).map((t) => (
            <li key={t.key} className="pick">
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
                  {[t.year, t.media_type === "tv" ? "Series" : "Film", t.verdict && MARK_NAME[t.verdict]]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
                <span className={`content-state ${t.content}`}>{CONTENT_NAME[t.content]}</span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      {titles.length > shown && (
        <button type="button" className="btn quiet list-more" onClick={() => setShown(shown + SHOW)}>
          Show more
        </button>
      )}
    </Page>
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
        the zip. IMDb: Your ratings or Watchlist → Export. Ratings become Loved, Seen or Didn’t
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

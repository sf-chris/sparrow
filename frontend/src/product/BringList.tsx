import { useState, type FormEvent } from "react";
import { post } from "./api";

/** Bringing a list over (the Library's Bring your list): pasted titles or a
 *  Letterboxd or IMDb export, matched in the catalogue in the background.
 *  Nothing downloads. */

type Mark = "liked" | "seen" | "want";
/** A list being matched, as `/recommendations/list` gives it. */
export type Import = {
  state: "running" | "done" | "failed";
  total: number;
  done: number;
  matched: number;
  missed: string[];
  message?: string;
};
const MARK_NAME: Record<Mark, string> = { liked: "Loved", want: "To watch", seen: "Watched" };

/** Paste titles or upload a Letterboxd or IMDb export. */
export function Bring<T>({ onStarted }: { onStarted: (list: T) => void }) {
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
      onStarted(await post<T>("/recommendations/import", { text, filename, verdict }));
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

export function ImportNote({ state }: { state: Import }) {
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

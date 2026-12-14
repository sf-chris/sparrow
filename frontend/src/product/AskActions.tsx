import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "./api";
import type { Asked } from "./Collection";

/** An ask, with `allow` when the title is stored or coming and the asker
 *  sees only allowed titles: Allow answers it rather than Request. */
export type Answerable = Asked & { allow?: boolean };

export const put = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(body) });

/** Allow (the title is here or coming for someone who sees only allowed
 *  titles) or Request (it isn't), and Not now: the answers to an ask, on
 *  Tonight, the Library and Family. `asks` answers several people's asks for
 *  one title together. */
export function AskActions({
  ask,
  asks,
  from,
  onDecline,
  onAnswered,
}: {
  ask: Answerable;
  asks?: Answerable[];
  from?: unknown;
  onDecline: () => void;
  onAnswered: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const allowable = (asks || [ask]).filter((a) => a.allow);
  async function allow() {
    setBusy(true);
    setError("");
    try {
      await put("/admin/access", {
        key: ask.key,
        people: Object.fromEntries(allowable.map((a) => [a.user_id, true])),
      });
      onAnswered();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <span className="ask-actions">
      {allowable.length ? (
        <button type="button" className="btn primary" disabled={busy} onClick={allow}>
          Allow
        </button>
      ) : (
        <Link
          className="btn primary"
          to={`/title/${ask.media_type}/${ask.tmdb_id}?request=1`}
          state={from}
        >
          Request
        </Link>
      )}
      <button type="button" className="btn" onClick={onDecline}>
        Not now
      </button>
      {error && (
        <span className="meta problem" role="alert">
          {error}
        </span>
      )}
    </span>
  );
}


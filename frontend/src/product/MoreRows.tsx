import { useState } from "react";
import { post } from "./api";
import { PickCard, Row, track, type Pick, type Reason, type Verdict } from "./ForYou";
import { useRememberedState } from "./ui";

type MoreRow = { id: string; title: string; kind: string; titles: Pick[] };
type Answer = { rows: MoreRow[]; done: boolean; message: string };
/** What More has added this visit, kept so opening a title and coming
 *  back still shows it (forgotten on sign-out or a reload). */
type Kept = { rows: MoreRow[]; done: boolean; note: string; hidden: string[] };
const NONE: Kept = { rows: [], done: false, note: "", hidden: [] };

/** More at the bottom of Tonight: each press adds a few rows, made from
 *  their taste and what For you found (in code, no model), different each
 *  time and each bringing titles not shown yet, until nothing else suits
 *  them. Someone who can only watch gets rows from what's here. */
export default function MoreRows({
  owned,
  watchOnly = false,
}: {
  owned: Set<string>;
  watchOnly?: boolean;
}) {
  const [kept, setKept] = useRememberedState<Kept>("/recommendations/more");
  const { rows, done, note } = kept ?? NONE;
  const hidden = new Set(kept?.hidden ?? []);
  const [busy, setBusy] = useState(false);
  const change = (next: Partial<Kept> | ((was: Kept) => Partial<Kept>)) =>
    setKept((was = NONE) => ({ ...was, ...(typeof next === "function" ? next(was) : next) }));

  async function more() {
    setBusy(true);
    change({ note: "" });
    try {
      const answer = await post<Answer>("/recommendations/more", {
        rows: rows.map((row) => row.id),
        seen: rows.flatMap((row) => row.titles.map((t) => t.key)),
      });
      change((was) => ({
        rows: [...was.rows, ...answer.rows],
        ...(answer.done ? { done: true, note: answer.message } : {}),
      }));
    } catch (e) {
      change({ note: (e as Error).message || "Couldn’t find more just now. Try again." });
    } finally {
      setBusy(false);
    }
  }

  function say(pick: Pick, verdict: Verdict, reason: Reason) {
    change((was) => ({ hidden: [...was.hidden, pick.key] }));
    post("/recommendations/feedback", {
      media_type: pick.media_type,
      tmdb_id: pick.tmdb_id,
      verdict,
      reason,
    }).catch(() => undefined);
  }

  return (
    <section className="more-rows" aria-label="More to watch">
      {rows.map((row) => {
        const titles = row.titles.filter((t) => !hidden.has(t.key));
        if (!titles.length) return null;
        const where = { shelf: row.id, kind: row.kind };
        return (
          <Row
            key={row.id}
            id={`shelf-${row.id.replace(/[^a-z0-9-]/gi, "-")}`}
            title={row.title}
            track={where}
          >
            {titles.map((pick) => (
              <PickCard
                key={pick.key}
                pick={pick}
                owned={owned}
                tick={!watchOnly}
                onSay={(verdict, reason) => say(pick, verdict, reason)}
                onOpen={() => track({ ...where, action: "open" })}
              />
            ))}
          </Row>
        );
      })}
      {note && (
        <p className="muted more-note" role="status">
          {note}
        </p>
      )}
      {!done && (
        <div className="more-end">
          <button
            type="button"
            className="btn more-button"
            aria-busy={busy}
            disabled={busy}
            onClick={more}
          >
            {busy ? "Finding more…" : "More"}
          </button>
        </div>
      )}
    </section>
  );
}

import { useState } from "react";
import { post } from "./api";
import { PickCard, Row, track, type Pick, type Reason, type Verdict } from "./ForYou";

type MoreRow = { id: string; title: string; kind: string; titles: Pick[] };
type Answer = { rows: MoreRow[]; done: boolean; message: string };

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
  const [rows, setRows] = useState<MoreRow[]>([]);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [note, setNote] = useState("");
  const [hidden, setHidden] = useState<Set<string>>(new Set());

  async function more() {
    setBusy(true);
    setNote("");
    try {
      const answer = await post<Answer>("/recommendations/more", {
        rows: rows.map((row) => row.id),
        seen: rows.flatMap((row) => row.titles.map((t) => t.key)),
      });
      setRows((was) => [...was, ...answer.rows]);
      if (answer.done) {
        setDone(true);
        setNote(answer.message);
      }
    } catch (e) {
      setNote((e as Error).message || "Couldn’t find more just now. Try again.");
    } finally {
      setBusy(false);
    }
  }

  function say(pick: Pick, verdict: Verdict, reason: Reason) {
    setHidden((was) => new Set(was).add(pick.key));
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

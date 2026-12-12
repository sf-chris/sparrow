import { useState } from "react";
import { Link } from "react-router-dom";
import type { Ask, User } from "./api";
import { askedFor, approveAsk, declineAsk, useAsks, withdrawAsk } from "./asks";
import { ago } from "./Collection";
import { Bar, Cover, Empty, ErrorNote, Loading, Page } from "./ui";

const since = (seconds: number) => {
  const value = ago(seconds);
  return value === "now" ? "just now" : `${value} ago`;
};

/** Requests: an administrator approves or declines what people asked for;
 *  anyone else sees theirs, waiting or answered. */
export default function Requests({ user }: { user: User }) {
  const listed = useAsks();
  const admin = user.role === "admin";
  if (!listed) return <Loading label="Loading requests" />;
  const waiting = listed.asks.filter((a) => a.state === "waiting");
  const answered = listed.asks.filter((a) => a.state !== "waiting");
  return (
    <Page
      title="Requests"
      lede={
        admin
          ? "What people asked for. Nothing downloads until you approve it."
          : "What you asked for. An administrator approves each request before it downloads."
      }
    >
      <section aria-labelledby="waiting">
        <Bar id="waiting" title={admin ? "Waiting for your OK" : "Waiting for an OK"} />
        {waiting.length ? (
          <ul className="ask-list">
            {waiting.map((ask) => (
              <AskRow key={ask.id} ask={ask} admin={admin} />
            ))}
          </ul>
        ) : (
          <Empty title="Nothing waiting.">
            {admin
              ? "When someone requests a title, it shows here for you to approve."
              : "Request a film or episodes from its page."}
          </Empty>
        )}
      </section>
      {answered.length > 0 && (
        <section aria-labelledby="answered">
          <Bar id="answered" title="Answered" />
          <ul className="ask-list">
            {answered.map((ask) => (
              <AskRow key={ask.id} ask={ask} admin={admin} />
            ))}
          </ul>
        </section>
      )}
    </Page>
  );
}

/** One request: what, who, when; Approve and Decline while it waits. */
export function AskRow({
  ask,
  admin,
  compact = false,
  onAnswered,
}: {
  ask: Ask;
  admin: boolean;
  compact?: boolean;
  onAnswered?: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [declining, setDeclining] = useState(false);
  const [note, setNote] = useState("");
  async function act(work: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await work();
      onAnswered?.();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const link = `/title/${ask.media_type}/${ask.tmdb_id}`;
  const who = admin ? `${ask.by} asked` : "Asked";
  const status =
    ask.state === "waiting"
      ? `${who} ${since(ask.at)}`
      : ask.state === "approved"
        ? `Approved by ${ask.decided_by} ${since(ask.decided_at || ask.at)}`
        : `Declined by ${ask.decided_by} ${since(ask.decided_at || ask.at)}`;
  return (
    <li className={`ask ${compact ? "compact" : ""}`} data-state={ask.state}>
      {!compact && (
        <Link className="ask-cover" to={link} tabIndex={-1} aria-hidden="true">
          <Cover title={ask.title} src={ask.poster_url || undefined} />
        </Link>
      )}
      <div className="ask-body">
        {!compact && (
          <Link className="ask-title" to={link}>
            {ask.title}
            {ask.year && <span className="meta num"> {ask.year}</span>}
          </Link>
        )}
        <p className="ask-what">{askedFor(ask)}</p>
        <p className="meta">
          {status}
          {ask.state === "approved" && ask.job_id && (
            <>
              {" · "}
              <Link className="link" to={`/request/${ask.job_id}`}>
                Details
              </Link>
            </>
          )}
        </p>
        {ask.state === "declined" && ask.note && <p className="ask-note">“{ask.note}”</p>}
        {declining && (
          <form
            className="ask-decline"
            onSubmit={(e) => {
              e.preventDefault();
              void act(() => declineAsk(ask.id, note));
            }}
          >
            <input
              aria-label={`Why not ${ask.title}? (optional)`}
              placeholder="Why not? (optional, they’ll see it)"
              maxLength={300}
              value={note}
              autoFocus
              onChange={(e) => setNote(e.target.value)}
            />
            <button className="btn" disabled={busy}>
              Decline
            </button>
            <button type="button" className="btn quiet" onClick={() => setDeclining(false)}>
              Cancel
            </button>
          </form>
        )}
        <ErrorNote error={error} />
      </div>
      {ask.state === "waiting" && !declining && (
        <div className="ask-actions">
          {admin ? (
            <>
              <button
                className="btn primary"
                disabled={busy}
                aria-label={`Approve ${ask.title}`}
                onClick={() => void act(() => approveAsk(ask.id))}
              >
                {busy ? "Approving…" : "Approve"}
              </button>
              <button
                className="btn quiet"
                disabled={busy}
                aria-label={`Decline ${ask.title}`}
                onClick={() => setDeclining(true)}
              >
                Decline
              </button>
            </>
          ) : (
            <button
              className="btn quiet"
              disabled={busy}
              aria-label={`Withdraw ${ask.title}`}
              onClick={() => void act(() => withdrawAsk(ask.id))}
            >
              Withdraw
            </button>
          )}
        </div>
      )}
    </li>
  );
}

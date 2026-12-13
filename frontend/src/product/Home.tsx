import { useMemo, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { useWebSocket } from "../hooks/useWebSocket";
import { Circled } from "./Brand";
import { api, post, type Item, type Job, type User } from "./api";
import { Age, Tonight, continuingOf, type Asked } from "./Collection";
import ForYou, {
  PickCard,
  type Pick as Suggestion,
  type Reason,
  type Verdict,
} from "./ForYou";
import { Bar, Cover, RequestProgress, inProgress, useResource } from "./ui";

/** A title on their list, as `/recommendations/list` gives it. */
type Entry = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id: number;
  title: string;
  year: string;
  poster_url: string | null;
  status: string;
  rating: string | null;
  content: "stored" | "coming" | "asked" | "not_stored";
  at: number;
};
type Diary = { titles: Entry[] };

/** Where a title on their list stands, in their words. */
const STANDS: Record<Entry["content"], string> = {
  stored: "Ready",
  coming: "On its way",
  asked: "Waiting for OK",
  not_stored: "Not here",
};
const ORDER: Entry["content"][] = ["stored", "coming", "asked", "not_stored"];
const READY_FOR = 3 * 86400; // a finished request shows as Ready this long
const TONIGHT_FOR = 14 * 86400; // left this long, it leaves Tonight (Library › Not finished keeps it)
const TONIGHT_SHOWS = 2;

/** The home page under the search box: the person's own things first
 *  (carry on, what they saved, what they asked for), then picks, then what
 *  the household has. */
export default function Home({
  user,
  library,
  owned,
}: {
  user: User;
  library: Item[];
  owned: Set<string>;
}) {
  const location = useLocation();
  const from = { from: location.pathname + location.search };
  const watchOnly = user.role === "viewer";
  const diary = useResource(() =>
    api<Diary>("/recommendations/list").catch(() => ({ titles: [] }) as Diary),
  );
  const jobs = useResource(() => api<Job[]>("/jobs").catch(() => [] as Job[]));
  const asks = useResource(() =>
    api<{ asks: Asked[] }>("/asks").catch(() => ({ asks: [] as Asked[] })),
  );
  // What's here that suits them, best first (in code, no model call).
  const here = useResource(() =>
    api<{ titles: Suggestion[] }>("/recommendations/here").catch(() => ({
      titles: [] as Suggestion[],
    })),
  );
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  useWebSocket(() => {
    void jobs.refresh();
    void asks.refresh();
    void diary.refresh();
  });

  const now = Date.now() / 1000;
  const unfinished = library.filter((item) => item.assets.some(inProgress)).length;
  const continuing = continuingOf(library).filter(
    ({ asset }) => now - asset.watch!.updated < TONIGHT_FOR,
  );
  const mine = (jobs.data || [])
    .filter(
      (job) =>
        job.user_id === user.id &&
        (job.status !== "complete" || now - job.updated_at < READY_FOR) &&
        !["cancelled", "abandoned", "failed"].includes(job.status),
    )
    .sort((a, b) => b.updated_at - a.updated_at);
  const myAsks = (asks.data?.asks || []).filter((a) => a.mine && a.state !== "done");
  // What's under Requested isn't repeated in Up next.
  const requestedKeys = new Set([
    ...myAsks.map((a) => a.key),
    ...mine.map((job) => `${job.media_type}:${job.tmdb_id}`),
  ]);
  const upNext = useMemo(
    () =>
      (diary.data?.titles || [])
        .filter((t) => t.status === "want" && !requestedKeys.has(t.key))
        .sort(
          (a, b) =>
            ORDER.indexOf(a.content) - ORDER.indexOf(b.content) || b.at - a.at,
        ),
    [diary.data, requestedKeys],
  );
  // Asks from the household's children are for an administrator to answer.
  const waiting =
    user.role === "admin"
      ? (asks.data?.asks || []).filter((a) => !a.mine && a.state === "open")
      : [];

  function decline(ask: Asked) {
    asks.setData({ asks: (asks.data?.asks || []).filter((a) => a !== ask) });
    post("/asks/decline", {
      media_type: ask.media_type,
      tmdb_id: ask.tmdb_id,
      user_id: ask.user_id,
    }).finally(() => void asks.refresh());
  }
  function say(pick: Suggestion, verdict: Verdict, reason: Reason) {
    setHidden((was) => new Set(was).add(pick.key));
    post("/recommendations/feedback", {
      media_type: pick.media_type,
      tmdb_id: pick.tmdb_id,
      verdict,
      reason,
    }).catch(() => undefined);
  }

  const requested = (myAsks.length > 0 || mine.length > 0) && (
    <section aria-labelledby="requested">
      <Bar id="requested" title="Requested" />
      <ol className="slots">
        {myAsks.map((ask) => (
          <li key={`ask:${ask.key}`}>
            <Link
              className="slot"
              data-nav
              to={`/title/${ask.media_type}/${ask.tmdb_id}`}
              state={from}
            >
              <Age seconds={ask.at} />
              <span className="slot-body">
                <Circled>
                  <strong>{ask.title}</strong>
                </Circled>
                <span className="meta">
                  {ask.state === "declined" ? "Not now" : "Waiting for OK"}
                </span>
              </span>
            </Link>
          </li>
        ))}
        {mine.map((job) => (
          <li key={job.id}>
            <Link className="slot" data-nav to={`/request/${job.id}`} state={from}>
              <Age seconds={job.updated_at} />
              <span className="slot-body">
                <Circled>
                  <strong>{job.title}</strong>
                </Circled>
                <span className="meta">
                  {job.status === "complete"
                    ? "Ready"
                    : job.status === "paused"
                      ? "Paused"
                      : "On its way"}
                </span>
                {job.status !== "complete" && <RequestProgress job={job} />}
              </span>
            </Link>
          </li>
        ))}
      </ol>
    </section>
  );

  // Asks from people who can only watch, for whoever can request them.
  const forYouToAnswer = waiting.length > 0 && (
    <section aria-labelledby="waiting">
      <Bar id="waiting" title="Asked for" />
      <ol className="slots">
        {waiting.map((ask) => (
          <li key={`${ask.user_id}:${ask.key}`}>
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
                <span className="meta">{ask.by} asked for it</span>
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
              </span>
            </div>
          </li>
        ))}
      </ol>
    </section>
  );

  const card = (
    key: string,
    to: string,
    title: string,
    poster: string | null | undefined,
    meta: string,
    content?: Entry["content"],
  ) => (
    <li key={key} className="pick">
      <Link className="cover-card" data-nav to={to} state={from}>
        <span className="cover-wrap">
          <Cover title={title} src={poster || undefined} />
        </span>
        <span className="cover-title">{title}</span>
        <span className="meta num">{meta}</span>
        {content && (
          <span className={`content-state ${content}`}>{STANDS[content]}</span>
        )}
      </Link>
    </li>
  );
  const kind = (media_type: string) => (media_type === "tv" ? "Series" : "Film");
  const picks = (here.data?.titles || [])
    .filter((p) => !hidden.has(p.key))
    .slice(0, 12);
  const picked = new Set(picks.map((p) => p.key));
  const rest = library
    .slice()
    .reverse()
    .filter((item) => !picked.has(`${item.media_type}:${item.tmdb_id}`))
    .slice(0, Math.max(0, 18 - picks.length));
  const side = continuing.length > 0 || requested || forYouToAnswer;

  return (
    <div className={`guide-columns home-columns ${side ? "" : "single"}`}>
      {side && (
        <div className="guide-side">
          {continuing.length > 0 && (
            <Tonight
              continuing={continuing}
              limit={TONIGHT_SHOWS}
              all={
                unfinished > Math.min(continuing.length, TONIGHT_SHOWS)
                  ? "/library?state=unfinished"
                  : undefined
              }
            />
          )}
          {requested}
          {forYouToAnswer}
        </div>
      )}
      <div className="guide-main home-main">
        <section aria-labelledby="up-next">
          <Bar id="up-next" title="Up next">
            {upNext.length > 0 && <Link to="/your-list">See all</Link>}
          </Bar>
          {upNext.length > 0 ? (
            <ul className="shelf-row home-row">
              {upNext.map((t) =>
                card(
                  t.key,
                  `/title/${t.media_type}/${t.tmdb_id}`,
                  t.title || "Untitled",
                  t.poster_url,
                  [t.year, kind(t.media_type)].filter(Boolean).join(" · "),
                  t.content,
                ),
              )}
            </ul>
          ) : (
            diary.data && (
              <p className="muted home-empty">
                Save films and series to watch, from search or your picks, or{" "}
                <Link to="/your-list">bring your list</Link>.
              </p>
            )
          )}
        </section>
        {library.length > 0 && (
          <section aria-labelledby="in-the-collection">
            <Bar id="in-the-collection" title="In the collection">
              <span className="num">{library.length}</span>
              <Link to="/library">See all</Link>
            </Bar>
            <ul className="shelf-row home-row">
              {picks.map((pick) => (
                <PickCard
                  key={pick.key}
                  pick={pick}
                  owned={new Set()}
                  tick={false}
                  reason
                  onSay={(verdict, reason) => say(pick, verdict, reason)}
                />
              ))}
              {rest.map((item) =>
                card(
                  item.id,
                  item.tmdb_id
                    ? `/title/${item.media_type}/${item.tmdb_id}`
                    : `/items/${item.id}`,
                  item.title,
                  item.poster_url,
                  [item.year, kind(item.media_type)].filter(Boolean).join(" · "),
                ),
              )}
            </ul>
          </section>
        )}
        {!watchOnly && <ForYou owned={owned} row fresh title="New for you" />}
      </div>
    </div>
  );
}

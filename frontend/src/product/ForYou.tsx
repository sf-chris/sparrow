import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Check, RefreshCw, X } from "lucide-react";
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
type Cadence = "daily" | "weekly" | "off";
type Kinds = "both" | "movie" | "tv";
type Picks = {
  titles: Pick[];
  persona: string;
  settings: { cadence: Cadence; kinds: Kinds };
  state: "new" | "running" | "ready";
  cold: boolean;
  message: string;
};

const put = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(body) });

/** For you: picks from what this person watches, fresh on their schedule. */
export default function ForYou({ owned }: { owned: Set<string> }) {
  const location = useLocation();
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
  function feedback(pick: Pick, verdict: "dismiss" | "seen") {
    setHidden((was) => new Set(was).add(pick.key));
    act(
      post<Picks>("/recommendations/feedback", {
        media_type: pick.media_type,
        tmdb_id: pick.tmdb_id,
        verdict,
      }),
    );
  }

  if (!data) return error ? <p className="muted for-you-note">{error}</p> : null;
  const { cadence, kinds } = data.settings;
  const titles = data.titles.filter(
    (pick) =>
      !hidden.has(pick.key) && (kinds === "both" || pick.media_type === kinds),
  );
  const from = { from: location.pathname + location.search };
  const note =
    cadence === "off"
      ? "Off. Choose daily or weekly for picks from what you watch."
      : error || data.message;
  return (
    <section className="for-you" aria-labelledby="for-you" aria-busy={running}>
      <Bar id="for-you" title="For you">
        {running && <span className="bar-note">Choosing…</span>}
        {cadence !== "off" && (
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
        {cadence !== "off" && (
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
      {cadence !== "off" && (data.persona || data.cold) && (
        <p className="for-you-persona">
          {data.cold
            ? "Popular this week. Watch something and these become yours."
            : data.persona}
        </p>
      )}
      {note && <p className="muted for-you-note">{note}</p>}
      {cadence !== "off" && titles.length > 0 && (
        <ul className="covers for-you-picks">
          {titles.map((pick) => {
            const here =
              pick.in_library || owned.has(`${pick.media_type}:${pick.tmdb_id}`);
            return (
              <li key={pick.key} className="pick">
                <Link
                  className="cover-card"
                  data-nav
                  to={`/title/${pick.media_type}/${pick.tmdb_id}`}
                  state={from}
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
                  <span className="meta num">
                    {[pick.year, pick.media_type === "tv" ? "Series" : "Film"]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                  <span className="pick-reason">{pick.reason}</span>
                </Link>
                <span className="pick-actions">
                  <button
                    type="button"
                    className="pick-action"
                    aria-label={`Seen ${pick.title}`}
                    title="Seen it"
                    onClick={() => feedback(pick, "seen")}
                  >
                    <Check size={15} strokeWidth={3} />
                  </button>
                  <button
                    type="button"
                    className="pick-action"
                    aria-label={`Not for me: ${pick.title}`}
                    title="Not for me"
                    onClick={() => feedback(pick, "dismiss")}
                  >
                    <X size={15} strokeWidth={3} />
                  </button>
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {cadence !== "off" && running && !titles.length && (
        <p className="muted for-you-note">Choosing your picks…</p>
      )}
    </section>
  );
}

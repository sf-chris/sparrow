import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ChevronLeft } from "lucide-react";
import { api, post, type Item } from "./api";
import { useResource } from "./ui";
import { PickCard, Row, track, type Pick, type Reason, type Verdict } from "./ForYou";

type Theme = {
  id: string;
  shelf: string;
  kind: string;
  title: string;
  about: string;
  rows: { id: string; title: string; titles: Pick[] }[];
};

/** A theme page: everything behind one of For you's rows. Your top picks
 *  for the theme, then the theme in rows (by subject, kind, mood, acclaim,
 *  era, length, language, maker). Made with each new set, so it opens at
 *  once; the sliders re-sort it here, in the browser. */
export default function ThemePage() {
  const { themeId = "" } = useParams();
  const [theme, setTheme] = useState<Theme>();
  const [error, setError] = useState("");
  const [dark, setDark] = useState(0);
  const [hard, setHard] = useState(0);
  const [hidden, setHidden] = useState<Set<string>>(new Set());
  const owned = useResource(() => api<Item[]>("/catalogue"));
  const inGuide = useMemo(
    () => new Set((owned.data || []).map((item) => `${item.media_type}:${item.tmdb_id}`)),
    [owned.data],
  );
  useEffect(() => {
    setTheme(undefined);
    api<Theme>(`/recommendations/theme/${encodeURIComponent(themeId)}`).then(
      (page) => {
        setTheme(page);
        setError("");
      },
      (e) => setError((e as Error).message),
    );
  }, [themeId]);

  // Darker or lighter, easier or more demanding: a nudge to each title's
  // own score, by its dials, so a row keeps its best and leans the way asked.
  const sorted = useMemo(() => {
    if (!theme) return [];
    const lean = (pick: Pick) =>
      (pick.score ?? 0) +
      (pick.dials
        ? 0.07 * dark * (pick.dials.dark - 3) + 0.07 * hard * (pick.dials.challenge - 3)
        : 0);
    return theme.rows.map((row) => ({
      ...row,
      titles: [...row.titles]
        .filter((pick) => !hidden.has(pick.key))
        .sort((a, b) => lean(b) - lean(a)),
    }));
  }, [theme, dark, hard, hidden]);

  function say(pick: Pick, verdict: Verdict, reason: Reason) {
    setHidden((was) => new Set(was).add(pick.key));
    void post("/recommendations/feedback", {
      media_type: pick.media_type,
      tmdb_id: pick.tmdb_id,
      verdict,
      reason,
    }).catch(() => undefined);
  }

  if (error)
    return (
      <main id="main-content" className="page theme-page for-you">
        <Back />
        <p className="muted for-you-note">{error}</p>
      </main>
    );
  if (!theme) return <main id="main-content" className="page theme-page for-you" aria-busy="true" />;
  const [top, ...rows] = sorted;
  const shelf = (id: string) => ({ shelf: `theme:${theme.id}:${id}`, kind: theme.kind });
  return (
    <main id="main-content" className="page theme-page for-you">
      <Back />
      <header className="theme-head">
        <h1>{theme.title}</h1>
        <div className="theme-sliders">
          <Slider label="Mood" low="Lighter" high="Darker" value={dark} onChange={setDark} />
          <Slider label="Effort" low="Easier" high="Demanding" value={hard} onChange={setHard} />
        </div>
      </header>
      {theme.about && <p className="theme-about">{theme.about}</p>}
      {top && (
        <section className="theme-top" aria-labelledby="theme-top">
          <h3 id="theme-top" className="sr-only">
            {top.title}
          </h3>
          <ul className="covers for-you-picks">
            {top.titles.map((pick) => (
              <PickCard
                key={pick.key}
                pick={pick}
                owned={inGuide}
                reason
                onSay={(verdict, why) => say(pick, verdict, why)}
                onOpen={() => track({ ...shelf("top"), action: "open" })}
              />
            ))}
          </ul>
        </section>
      )}
      {rows
        .filter((row) => row.titles.length > 0)
        .map((row) => (
          <Row key={row.id} id={`theme-${row.id}`} title={row.title} track={shelf(row.id)}>
            {row.titles.map((pick) => (
              <PickCard
                key={pick.key}
                pick={pick}
                owned={inGuide}
                onSay={(verdict, why) => say(pick, verdict, why)}
                onOpen={() => track({ ...shelf(row.id), action: "open" })}
              />
            ))}
          </Row>
        ))}
    </main>
  );
}

function Back() {
  return (
    <Link to="/discover" className="theme-back">
      <ChevronLeft size={16} strokeWidth={2.75} aria-hidden="true" />
      For you
    </Link>
  );
}

function Slider({
  label,
  low,
  high,
  value,
  onChange,
}: {
  label: string;
  low: string;
  high: string;
  value: number;
  onChange: (value: number) => void;
}) {
  return (
    <label className="theme-slider">
      <span className="sr-only">{label}</span>
      <span className="theme-slider-end" aria-hidden="true">
        {low}
      </span>
      <input
        type="range"
        min={-2}
        max={2}
        step={1}
        value={value}
        aria-label={`${label}: ${low} to ${high}`}
        aria-valuetext={value === 0 ? "Either" : value < 0 ? low : high}
        onChange={(event) => onChange(Number(event.target.value))}
      />
      <span className="theme-slider-end" aria-hidden="true">
        {high}
      </span>
    </label>
  );
}

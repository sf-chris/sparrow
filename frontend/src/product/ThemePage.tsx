import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ChevronLeft } from "lucide-react";
import { api, post, type Item } from "./api";
import { useResource } from "./ui";
import {
  LEANS,
  LeanChoice,
  PickCard,
  Row,
  track,
  type Lean,
  type Pick,
  type Reason,
  type Verdict,
} from "./ForYou";

type Theme = {
  id: string;
  shelf: string;
  kind: string;
  title: string;
  about: string;
  rows: { id: string; title: string; titles: Pick[] }[];
  usual?: Partial<Record<Lean, number>>;
};

/** A theme page: everything behind one of For you's rows. Your top picks
 *  for the theme, then the theme in rows (by subject, kind, mood, acclaim,
 *  era, length, language, maker). Made with each new set, so it opens at
 *  once. Mood and Effort start at what you usually watch; leaning either
 *  way re-picks the top row from the whole page and re-sorts the rest, here
 *  in the browser. */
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

  // Lighter or darker, easier or more demanding than usual: each title's
  // score moves by how far its own dial sits from your usual, the way asked.
  // Leaning re-picks the top row from everything on the page, so it shows.
  const sorted = useMemo(() => {
    if (!theme) return [];
    const usual = theme.usual || {};
    const leaning = dark !== 0 || hard !== 0;
    const lean = (pick: Pick) =>
      (pick.score ?? 0) +
      (pick.dials
        ? 0.12 * dark * (pick.dials.dark - (usual.dark ?? 3)) +
          0.12 * hard * (pick.dials.challenge - (usual.challenge ?? 3))
        : 0);
    const order = (titles: Pick[]) =>
      titles.filter((pick) => !hidden.has(pick.key)).sort((a, b) => lean(b) - lean(a));
    if (!leaning || !theme.rows.length)
      return theme.rows.map((row) => ({ ...row, titles: order(row.titles) }));
    const [first, ...rest] = theme.rows;
    const top = order(theme.rows.flatMap((row) => row.titles)).slice(0, first.titles.length);
    const taken = new Set(top.map((pick) => pick.key));
    return [
      { ...first, titles: top },
      ...rest.map((row) => ({ ...row, titles: order(row.titles.filter((pick) => !taken.has(pick.key))) })),
    ];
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
        <div className="theme-leans">
          {LEANS.filter((item) => item.dial !== "pace").map((item) => (
            <LeanChoice
              key={item.dial}
              name={`theme-${item.dial}`}
              lean={item}
              usual={theme.usual?.[item.dial]}
              value={item.dial === "dark" ? dark : hard}
              onChange={item.dial === "dark" ? setDark : setHard}
            />
          ))}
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

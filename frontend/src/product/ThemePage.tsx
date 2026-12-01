import { useEffect, useMemo, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ChevronLeft } from "lucide-react";
import { api, post, type Item } from "./api";
import { useResource } from "./ui";
import { MOODS, PickCard, Row, track, type Pick, type Reason, type Verdict } from "./ForYou";

type Theme = {
  id: string;
  shelf: string;
  kind: string;
  title: string;
  about: string;
  rows: { id: string; title: string; titles: Pick[] }[];
  usual?: string[];
};

/** The moods this page's titles really differ on: enough of them on that
 *  side of the dial to fill the top row, and not nearly all (then it would
 *  change nothing). The five that split the page most evenly, in order. */
function moodsOf(theme: Theme) {
  const titles = [...new Map(theme.rows.flatMap((row) => row.titles).map((p) => [p.key, p])).values()].filter(
    (pick) => pick.dials,
  );
  const fill = Math.min(6, theme.rows[0]?.titles.length || 6);
  const split = MOODS.map(([mood, dial, step]) => {
    const rated = titles.filter((pick) => pick.dials?.[dial] !== undefined);
    const side = rated.filter((pick) => (step > 0 ? pick.dials![dial] >= 3.5 : pick.dials![dial] <= 2.5)).length;
    return { mood, side, share: rated.length ? side / rated.length : 0 };
  }).filter(({ side, share }) => side >= fill && share <= 0.8);
  const chosen = new Set(
    split
      .sort((a, b) => Math.abs(a.share - 0.5) - Math.abs(b.share - 0.5))
      .slice(0, 5)
      .map(({ mood }) => mood),
  );
  return MOODS.filter(([mood]) => chosen.has(mood));
}

/** A theme page: everything behind one of For you's rows. Your top picks
 *  for the theme, then the theme in rows (by subject, kind, mood, acclaim,
 *  era, length, language, maker). Made with each new set, so it opens at
 *  once. A mood (Funny, Gripping, Feel-good: the ones this page's titles
 *  differ on) re-picks the top row from the whole page and re-sorts the
 *  rest, here in the browser. */
export default function ThemePage() {
  const { themeId = "" } = useParams();
  const [theme, setTheme] = useState<Theme>();
  const [error, setError] = useState("");
  const [mood, setMood] = useState("");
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

  const moods = useMemo(() => (theme ? moodsOf(theme) : []), [theme]);
  // A mood moves each title's score by how far along that dial it sits, and
  // re-picks the top row from everything on the page, so it shows.
  const sorted = useMemo(() => {
    if (!theme) return [];
    const [, dial, step] = MOODS.find(([name]) => name === mood) || ["", "", 0];
    const lean = (pick: Pick) =>
      (pick.score ?? 0) + (dial && pick.dials?.[dial] !== undefined ? 0.3 * step * (pick.dials[dial] - 3) : 0);
    const order = (titles: Pick[]) =>
      titles.filter((pick) => !hidden.has(pick.key)).sort((a, b) => lean(b) - lean(a));
    if (!dial || !theme.rows.length)
      return theme.rows.map((row) => ({ ...row, titles: order(row.titles) }));
    const [first, ...rest] = theme.rows;
    const top = order(theme.rows.flatMap((row) => row.titles)).slice(0, first.titles.length);
    const taken = new Set(top.map((pick) => pick.key));
    return [
      { ...first, titles: top },
      ...rest.map((row) => ({ ...row, titles: order(row.titles.filter((pick) => !taken.has(pick.key))) })),
    ];
  }, [theme, mood, hidden]);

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
      </header>
      {moods.length > 0 && (
        <div className="theme-moods" role="radiogroup" aria-label="In the mood for">
          {[["", "Any"] as const, ...moods.map(([name]) => [name, name] as const)].map(([value, label]) => (
            <button
              key={label}
              type="button"
              role="radio"
              aria-checked={mood === value}
              aria-label={value && theme.usual?.includes(value) ? `${label}, what you usually watch` : undefined}
              className="taste-chip"
              data-state={mood === value ? "more" : undefined}
              onClick={() => setMood(value)}
            >
              {label}
              {value && theme.usual?.includes(value) && (
                <span className="mood-usual" title="What you usually watch" aria-hidden="true" />
              )}
            </button>
          ))}
        </div>
      )}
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

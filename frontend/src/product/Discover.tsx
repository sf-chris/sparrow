import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import {
  Link,
  useLocation,
  useOutletContext,
  useSearchParams,
} from "react-router-dom";
import { Search } from "lucide-react";
import { api, post, type Item, type User } from "./api";
import type { Asked } from "./Collection";
import { Tick } from "./Brand";
import { Bar, Cover, ErrorNote, useResource } from "./ui";
import ForYou, { SaveButton } from "./ForYou";
import Home from "./Home";
import { useSaved } from "./saved";

type Card = {
  tmdb_id: number;
  media_type: "movie" | "tv";
  title: string;
  year: string;
  overview?: string;
  poster_path?: string;
  poster_url?: string;
};
/** A person, a studio, "80s sci-fi": titles that have what was typed. */
type Section = {
  key: string;
  name: string;
  label: string;
  total: number;
  titles: Card[];
};
/** Titles for some typed text and the sections the words name, with the
 *  titles shown after the first `titles_at` sections; `more` asks for a
 *  wider follow-up search. */
type Answer = {
  titles: Card[];
  sections?: Section[];
  titles_at?: number;
  more: boolean;
};
type Page = Section & { personal?: boolean };
const SORTS = [
  ["", "For you"],
  ["popular", "Popular"],
  ["rating", "Best rated"],
  ["newest", "Newest"],
] as const;

/** Answers seen this visit, so deleting a letter or coming back is instant. */
const answers = new Map<string, Answer>();

/** Find: titles, people, studios, genres and years (matches appear as you
 *  type), one of those in full, and, before anything is typed, picks for
 *  you. Someone who can only watch has their picks on the Guide (from
 *  what's here) and asks for a title that isn't. */
export default function Discover({
  user,
  home = false,
}: {
  user: User;
  /** The home page: the day and the search box, then the person's own rows. */
  home?: boolean;
}) {
  const { notice, searchSlot } = useOutletContext<{
    notice: ReactNode;
    searchSlot?: HTMLElement | null;
  }>() || { notice: null, searchSlot: null };
  // On a wide screen Home's search box sits in the top bar.
  const [wide, setWide] = useState(() => matchMedia("(min-width: 761px)").matches);
  useEffect(() => {
    const query = matchMedia("(min-width: 761px)");
    const update = () => setWide(query.matches);
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  const location = useLocation();
  const [params, setParams] = useSearchParams();
  const [query, setQuery] = useState(params.get("q") || "");
  const [titles, setTitles] = useState<Card[]>([]);
  const [sections, setSections] = useState<Section[]>([]);
  const [titlesAt, setTitlesAt] = useState(0);
  const see = params.get("see") || "";
  const sort = params.get("sort") || "";
  const [page, setPage] = useState<Page>();
  const [searching, setSearching] = useState(false);
  const [searched, setSearched] = useState("");
  const [error, setError] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const { isSaved, toggle } = useSaved();
  const owned = useResource(() => api<Item[]>("/catalogue"), [], "/catalogue");
  const watchOnly = user.role === "viewer";
  const asks = useResource(() =>
    watchOnly
      ? api<{ asks: Asked[] }>("/asks").catch(() => ({ asks: [] as Asked[] }))
      : Promise.resolve({ asks: [] as Asked[] }),
  );
  const askedFor = new Set(
    (asks.data?.asks || []).filter((a) => a.state === "open").map((a) => a.key),
  );
  function ask(card: Card) {
    const key = `${card.media_type}:${card.tmdb_id}`;
    const open = askedFor.has(key);
    post(open ? "/asks/cancel" : "/asks", {
      media_type: card.media_type,
      tmdb_id: card.tmdb_id,
    })
      .catch(() => undefined)
      .finally(() => void asks.refresh());
  }
  const inGuide = useMemo(
    () =>
      new Set(
        (owned.data || []).map((item) => `${item.media_type}:${item.tmdb_id}`),
      ),
    [owned.data],
  );
  useEffect(() => {
    if (!home && !params.get("q") && matchMedia("(pointer: fine)").matches)
      input.current?.focus();
  }, []);
  // Every keystroke searches; the previous titles stay until the next arrive.
  useEffect(() => {
    const key = query.trimStart();
    if (!key.trim()) {
      setTitles([]);
      setSections([]);
      setSearching(false);
      setSearched("");
      return;
    }
    const control = new AbortController();
    let wider = 0;
    const ask = (wide: boolean) =>
      api<Answer>(
        `/suggest?q=${encodeURIComponent(key)}${wide ? "&wide=1" : ""}`,
        { signal: control.signal },
      );
    const failed = (e: unknown) => {
      if (control.signal.aborted) return;
      setError((e as Error).message);
      setSearching(false);
    };
    const show = (answer: Answer) => {
      setTitles(answer.titles);
      setSections(answer.sections || []);
      setTitlesAt(answer.titles_at || 0);
      setSearched(key);
      setError("");
      setSearching(answer.more);
      // Few clean matches: once typing pauses, ask the wider catalogue too.
      if (answer.more)
        wider = window.setTimeout(
          () =>
            ask(true).then((wide) => {
              answers.set(key, wide);
              show(wide);
            }, failed),
          250,
        );
    };
    const known = answers.get(key);
    if (known) show(known);
    else {
      setSearching(true);
      ask(false).then((answer) => {
        answers.set(key, answer);
        show(answer);
      }, failed);
    }
    return () => {
      control.abort();
      clearTimeout(wider);
    };
  }, [query]);
  // One section in full, in the order chosen.
  useEffect(() => {
    setPage(undefined);
    if (!see) return;
    const control = new AbortController();
    api<Page>(
      `/suggest/section?key=${encodeURIComponent(see)}${sort ? `&sort=${sort}` : ""}`,
      { signal: control.signal },
    ).then(
      (found) => {
        setPage(found);
        setError("");
      },
      (e) => !control.signal.aborted && setError((e as Error).message),
    );
    return () => control.abort();
  }, [see, sort]);
  function change(value: string) {
    setQuery(value);
    setParams(value ? { q: value } : {}, { replace: true });
  }
  function choose(next: string) {
    setParams(
      { ...(query ? { q: query } : {}), see, ...(next ? { sort: next } : {}) },
      { replace: true },
    );
  }
  const from = { from: location.pathname + location.search };
  const text = query.trim();
  const typed = text.length >= 1;
  const nothing =
    typed &&
    !searching &&
    searched === query.trimStart() &&
    !titles.length &&
    !sections.length;
  // The rest of the best match's name, faded after the typing; Tab takes it.
  const best =
    titlesAt > 0 && sections[0]?.label ? sections[0].name : titles[0]?.title;
  const rest =
    !see &&
    best &&
    query.length < 60 &&
    best.length > query.length &&
    best.toLocaleLowerCase().startsWith(query.toLocaleLowerCase())
      ? best.slice(query.length)
      : "";
  const list = (cards: Card[]) => (
    <ul className={`results ${watchOnly ? "asking" : ""}`}>
      {cards.map((card) => (
        <li key={`${card.media_type}:${card.tmdb_id}`}>
          <Link
            className="entry"
            data-nav
            to={`/title/${card.media_type}/${card.tmdb_id}`}
            state={from}
          >
            <Cover
              title={card.title}
              src={
                card.poster_url ||
                (card.poster_path
                  ? `https://image.tmdb.org/t/p/w342${card.poster_path}`
                  : undefined)
              }
            />
            <span className="entry-line">
              <span className="entry-title">{card.title}</span>
              {inGuide.has(`${card.media_type}:${card.tmdb_id}`) && (
                <span className="owned" title="In your collection">
                  <Tick />
                  <span className="sr-only">In your collection</span>
                </span>
              )}
              <span className="leader" aria-hidden="true" />
              <span className="entry-meta num">
                {[card.year, card.media_type === "tv" ? "Series" : "Film"]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            </span>
          </Link>
          {!inGuide.has(`${card.media_type}:${card.tmdb_id}`) &&
            (watchOnly ? (
              <button
                type="button"
                className="entry-ask"
                aria-pressed={askedFor.has(
                  `${card.media_type}:${card.tmdb_id}`,
                )}
                aria-label={`${askedFor.has(`${card.media_type}:${card.tmdb_id}`) ? "Asked for" : "Ask for"} ${card.title}`}
                onClick={() => ask(card)}
              >
                {askedFor.has(`${card.media_type}:${card.tmdb_id}`)
                  ? "Asked"
                  : "Ask"}
              </button>
            ) : (
              <SaveButton
                className="entry-save"
                title={card.title}
                saved={isSaved(card)}
                onToggle={() => toggle(card)}
              />
            ))}
        </li>
      ))}
    </ul>
  );
  // Without a taste to go on, the section's own order is by how well known.
  const chosen = page?.personal ? "" : "popular";
  const all = (section: Section) =>
    `/?${new URLSearchParams({ q: text, see: section.key })}`;
  const blocks = sections.map((section) => (
    <section key={section.key} aria-labelledby={`s-${section.key}`}>
      <Bar id={`s-${section.key}`} title={section.name}>
        {section.label && <span className="bar-note">{section.label}</span>}
        {section.total > section.titles.length && (
          <Link
            to={all(section)}
            aria-label={`All ${section.total} for ${section.name}`}
          >
            All {section.total}
          </Link>
        )}
      </Bar>
      {list(section.titles)}
    </section>
  ));
  // What's already here comes first: matching titles in the collection,
  // found by the search or by name in the collection itself.
  const key = (card: { media_type: string; tmdb_id?: number }) =>
    `${card.media_type}:${card.tmdb_id}`;
  const folded = (value: string) =>
    value.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLocaleLowerCase();
  const here: Card[] = [];
  if (typed) {
    const seen = new Set<string>();
    for (const card of titles)
      if (inGuide.has(key(card)) && !seen.has(key(card))) {
        seen.add(key(card));
        here.push(card);
      }
    // Words that start as typed: "the" finds The Quiet Planet, not Northern.
    const words = ` ${folded(text)}`;
    for (const item of owned.data || [])
      if (item.tmdb_id && !seen.has(key(item)) && ` ${folded(item.title)}`.includes(words)) {
        seen.add(key(item));
        here.push({
          tmdb_id: item.tmdb_id,
          media_type: item.media_type,
          title: item.title,
          year: item.year ? String(item.year) : "",
          poster_url: item.poster_url,
        });
      }
  }
  const elsewhere = titles.filter((card) => !inGuide.has(key(card)));
  if (typed && (elsewhere.length > 0 || (searching && !sections.length)))
    blocks.splice(
      Math.min(titlesAt, blocks.length),
      0,
      <section key="titles" aria-labelledby="titles">
        <Bar id="titles" title={here.length ? "Not here yet" : "Titles"}>
          {searching && !titles.length && <span>Searching…</span>}
        </Bar>
        {list(elsewhere)}
      </section>,
    );
  if (here.length)
    blocks.unshift(
      <section key="here" aria-labelledby="in-collection">
        <Bar id="in-collection" title="In the collection" />
        {list(here)}
      </section>,
    );
  const today = new Date();
  const up = home && wide && !!searchSlot;
  const finder = (
    <form
      className="finder"
      role="search"
      onSubmit={(event) => {
        event.preventDefault();
        document
          .querySelector<HTMLElement>(".find .results [data-nav]")
          ?.focus();
      }}
    >
      <label className="finder-field">
        <Search size={24} strokeWidth={2.25} aria-hidden="true" />
        <span className="finder-input">
          <input
            ref={input}
            type="search"
            data-search
            aria-label="Find a film or series"
            placeholder={home ? "Find a film or series" : "A title, person, studio or genre"}
            maxLength={500}
            autoComplete="off"
            spellCheck={false}
            value={query}
            onChange={(e) => change(e.target.value)}
            onKeyDown={(e) => {
              const end = e.currentTarget.selectionStart === query.length;
              if (
                rest &&
                ((e.key === "Tab" && !e.shiftKey) ||
                  (e.key === "ArrowRight" && end))
              ) {
                e.preventDefault();
                change(best!);
              }
            }}
          />
          {rest && (
            <span className="finder-rest" aria-hidden="true">
              <span>{query}</span>
              {rest}
            </span>
          )}
        </span>
      </label>
    </form>
  );
  return (
    <main
      id="main-content"
      className={`page find ${home ? "guide home" : ""} ${up && typed ? "home-results" : ""}`}
    >
      {!home && (
        <header className="page-head">
          <h1 className="display">Find</h1>
        </header>
      )}
      {home && up && createPortal(finder, searchSlot!)}
      {home ? (
        !(up && typed) && (
          <header className={`dayband ${up ? "" : "home-band"}`}>
            <div className="dayband-inner">
              <h1 className="display">
                {today.toLocaleDateString([], { weekday: "long" })}
                <span className="sr-only">
                  {" "}
                  {today.toLocaleDateString([], { day: "numeric", month: "long" })}
                </span>
              </h1>
              {up ? (
                <p aria-hidden="true">
                  {today.toLocaleDateString([], { day: "numeric", month: "long" })}
                </p>
              ) : (
                finder
              )}
            </div>
          </header>
        )
      ) : (
        finder
      )}
      {home && notice}
      <ErrorNote error={error} />
      {see ? (
        <section aria-labelledby="section" aria-busy={!page}>
          <Link
            className="back"
            to={`/${text ? `?${new URLSearchParams({ q: text })}` : ""}`}
          >
            ‹ All results
          </Link>
          <Bar id="section" title={page?.name || " "}>
            {page?.label && <span className="bar-note">{page.label}</span>}
            {page && <span className="num">{page.total}</span>}
          </Bar>
          <div
            className="theme-moods find-sort"
            role="radiogroup"
            aria-label="Order"
          >
            {SORTS.filter(([value]) => value || page?.personal).map(
              ([value, label]) => (
                <button
                  key={label}
                  type="button"
                  role="radio"
                  aria-checked={(sort || chosen) === value}
                  className="taste-chip"
                  data-state={(sort || chosen) === value ? "more" : undefined}
                  onClick={() => choose(value)}
                >
                  {label}
                </button>
              ),
            )}
          </div>
          {page && list(page.titles)}
        </section>
      ) : (
        typed && blocks
      )}
      {!see && nothing && !error && (
        <p className="muted find-nothing" role="status">
          No film or series called “{text}”. Check the spelling.
        </p>
      )}
      {!typed && !see && home && (
        <Home user={user} library={owned.data || []} owned={inGuide} />
      )}
      {!typed && !see && !home && !watchOnly && <ForYou owned={inGuide} />}
    </main>
  );
}

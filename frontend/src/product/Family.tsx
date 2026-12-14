import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { Check, Plus, Search } from "lucide-react";
import { api, type User } from "./api";
import { useWebSocket } from "../hooks/useWebSocket";
import { Dropdown } from "./Dropdown";
import { squash } from "./search";
import { Bar, Cover, Empty, ErrorNote, Loading, Page, useResource } from "./ui";
import { Age } from "./Collection";
import { AskActions, put, type Answerable } from "./AskActions";
import "./family.css";

/** Someone who sees only the titles an administrator allows them. */
type Person = {
  id: string;
  name: string;
  username: string;
  library_scope: string[] | null;
  allowed: Record<string, { by: string; at: number }>;
  asks: Answerable[];
};
/** A title with something stored, as the Family page lists it. */
type Stored = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id: number | null;
  item_id: string;
  title: string;
  year?: number | null;
  poster_url?: string | null;
  library_id: string;
};
type Overview = { people: Person[]; titles: Stored[] };
type Show = "" | "allowed" | "hidden";


const linkOf = (t: Stored) =>
  t.tmdb_id ? `/title/${t.media_type}/${t.tmdb_id}` : `/items/${t.item_id}`;

/** On a title page, for administrators: which of the people who see only
 *  allowed titles may watch this one. Nothing when nobody is limited. */
export function WhoCanWatch({ titleKey, name }: { titleKey: string; name: string }) {
  const access = useResource(
    () =>
      api<{ people: { id: string; name: string; allowed: boolean }[] }>(
        `/admin/access?key=${encodeURIComponent(titleKey)}`,
      ).catch(() => ({ people: [] })),
    [titleKey],
  );
  const [error, setError] = useState("");
  const people = access.data?.people || [];
  if (!people.length) return null;
  async function set(change: Record<string, boolean>) {
    setError("");
    access.setData({ people: people.map((p) => (p.id in change ? { ...p, allowed: change[p.id] } : p)) });
    try {
      access.setData(await put("/admin/access", { key: titleKey, people: change }));
    } catch (e) {
      setError((e as Error).message);
      void access.refresh();
    }
  }
  const hidden = people.filter((p) => !p.allowed);
  return (
    <div className="who-can-watch" role="group" aria-label={`Who can watch ${name}`}>
      <span className="who-label">Who can watch</span>
      {people.map((p) => (
        <button
          key={p.id}
          type="button"
          className="who-person"
          aria-pressed={p.allowed}
          title={p.allowed ? `${p.name} can watch it. Press to hide it from them.` : `Allow ${p.name} to watch it`}
          onClick={() => set({ [p.id]: !p.allowed })}
        >
          {p.allowed ? (
            <Check size={15} strokeWidth={3} aria-hidden="true" />
          ) : (
            <Plus size={15} strokeWidth={3} aria-hidden="true" />
          )}
          {p.name}
        </button>
      ))}
      {people.length > 1 && hidden.length > 0 && (
        <button
          type="button"
          className="link who-all"
          onClick={() => set(Object.fromEntries(hidden.map((p) => [p.id, true])))}
        >
          Allow for all
        </button>
      )}
      {error && (
        <span className="meta problem" role="alert">
          {error}
        </span>
      )}
    </div>
  );
}

/** Settings › Family: each person who sees only the titles you allow, their
 *  asks, and the home library's titles to allow or hide, one at a time or
 *  several together. */
export function Family({ currentUser }: { currentUser: User }) {
  const overview = useResource(() => api<Overview>("/admin/family"), [], "/admin/family");
  useWebSocket((event) => {
    if (event.type === "asks_update" || event.type === "library_update") void overview.refresh();
  });
  const people = overview.data?.people || [];
  const [chosen, setChosen] = useState("");
  const person = people.find((p) => p.id === chosen) || people[0];
  const [show, setShow] = useState<Show>("");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [error, setError] = useState("");

  // Titles in storage this person can reach: the ones there are to allow.
  const reachable = useMemo(
    () =>
      person
        ? (overview.data?.titles || []).filter(
            (t) => person.library_scope === null || person.library_scope.includes(t.library_id),
          )
        : [],
    [overview.data, person],
  );
  const allowedHere = reachable.filter((t) => person?.allowed[t.key]);
  const found = useMemo(() => {
    const words = squash(query);
    return reachable.filter((t) => !words || squash(t.title).includes(words));
  }, [reachable, query]);
  const shown = found.filter((t) =>
    show === "allowed" ? person?.allowed[t.key] : show === "hidden" ? !person?.allowed[t.key] : true,
  );
  const counts = {
    "": found.length,
    allowed: found.filter((t) => person?.allowed[t.key]).length,
    hidden: found.filter((t) => !person?.allowed[t.key]).length,
  };

  async function change(add: string[], remove: string[]) {
    if (!person || !overview.data) return;
    setError("");
    const allowed = { ...person.allowed };
    for (const key of add) allowed[key] = { by: currentUser.id, at: Date.now() / 1000 };
    for (const key of remove) delete allowed[key];
    const update = (next: Person["allowed"]) =>
      overview.setData({
        ...overview.data!,
        people: overview.data!.people.map((p) => (p.id === person.id ? { ...p, allowed: next } : p)),
      });
    update(allowed);
    try {
      const answer = await put<{ allowed: Person["allowed"] }>(`/admin/family/${person.id}`, { add, remove });
      update(answer.allowed);
      if (add.length) void overview.refresh(); // asks it answered
    } catch (e) {
      setError((e as Error).message);
      void overview.refresh();
    }
  }
  function decline(ask: Answerable) {
    void api("/asks/decline", {
      method: "POST",
      body: JSON.stringify({ media_type: ask.media_type, tmdb_id: ask.tmdb_id, user_id: ask.user_id }),
    }).finally(() => void overview.refresh());
  }
  function toggleSelected(key: string) {
    setSelected((was) => {
      const next = new Set(was);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }
  const picked = [...selected].filter((key) => reachable.some((t) => t.key === key));

  return (
    <Page
      title="Family"
      lede="People here see only the titles you allow. New downloads stay hidden from them until you allow them."
      className="family-page"
    >
      <ErrorNote error={error || overview.error} retry={overview.refresh} />
      {!overview.data ? (
        overview.loading && <Loading label="Loading the family" />
      ) : !person ? (
        <Empty
          title="Everyone sees everything their storage holds."
          action={
            <Link className="btn primary" to="/settings/people">
              Open People
            </Link>
          }
        >
          To choose what someone can watch, edit their access in People and set Sees to Only titles you allow.
        </Empty>
      ) : (
        <>
          <div className="family-who">
            {people.length > 1 ? (
              <Dropdown
                label="Titles for"
                ariaLabel="Whose titles"
                value={person.id}
                onChange={(value) => {
                  setChosen(value);
                  setSelected(new Set());
                }}
                options={people.map((p) => ({
                  value: p.id,
                  label: p.name,
                  hint: `${Object.keys(p.allowed).length} allowed`,
                  count: p.asks.length || undefined,
                }))}
              />
            ) : (
              <h2 className="family-name">{person.name}</h2>
            )}
            <p className="meta">
              {allowedHere.length.toLocaleString()} of {reachable.length.toLocaleString()} titles allowed
            </p>
          </div>

          {person.asks.length > 0 && (
            <section aria-labelledby="family-asks">
              <Bar id="family-asks" title={`${person.name} asked for`} />
              <ol className="slots">
                {person.asks.map((ask) => (
                  <li key={ask.key}>
                    <div className="slot ask-slot">
                      <Age seconds={ask.at} />
                      <span className="slot-body">
                        <Link className="ask-title" data-nav to={`/title/${ask.media_type}/${ask.tmdb_id}`}>
                          <strong>{ask.title}</strong>
                        </Link>
                        <span className="meta">
                          {ask.allow ? "Here or coming: allow it to them" : "Not here yet: request it first"}
                        </span>
                        <AskActions
                          ask={ask}
                          onDecline={() => decline(ask)}
                          onAnswered={() => void overview.refresh()}
                        />
                      </span>
                    </div>
                  </li>
                ))}
              </ol>
            </section>
          )}

          <section aria-labelledby="family-titles">
            <Bar id="family-titles" title="Home library" />
            <div className="family-tools">
              <div className="lib-chips" role="group" aria-label="Show">
                {(
                  [
                    ["", "All"],
                    ["allowed", "Allowed"],
                    ["hidden", "Not allowed"],
                  ] as [Show, string][]
                ).map(([value, label]) => (
                  <button
                    key={value || "all"}
                    type="button"
                    aria-pressed={show === value}
                    onClick={() => setShow(value)}
                  >
                    {label}
                    <span className="num">{counts[value].toLocaleString()}</span>
                  </button>
                ))}
              </div>
              <label className="family-search">
                <Search size={18} strokeWidth={2.25} aria-hidden="true" />
                <input
                  type="search"
                  aria-label="Search the home library"
                  placeholder="Search titles"
                  value={query}
                  maxLength={200}
                  autoComplete="off"
                  onChange={(event) => setQuery(event.target.value)}
                />
              </label>
            </div>
            <div className="family-bulk" aria-live="polite">
              {picked.length > 0 ? (
                <>
                  <span className="meta">{picked.length.toLocaleString()} selected</span>
                  <button
                    type="button"
                    className="btn primary"
                    onClick={() => {
                      void change(picked, []);
                      setSelected(new Set());
                    }}
                  >
                    Allow selected
                  </button>
                  <button
                    type="button"
                    className="btn"
                    onClick={() => {
                      void change([], picked);
                      setSelected(new Set());
                    }}
                  >
                    Hide selected
                  </button>
                  <button type="button" className="link" onClick={() => setSelected(new Set())}>
                    Clear
                  </button>
                </>
              ) : (
                shown.length > 0 && (
                  <button
                    type="button"
                    className="link"
                    onClick={() => setSelected(new Set(shown.map((t) => t.key)))}
                  >
                    Select all {shown.length.toLocaleString()} shown
                  </button>
                )
              )}
            </div>
            {!reachable.length ? (
              <p className="muted family-none">Nothing is stored where {person.name} can watch yet.</p>
            ) : !shown.length ? (
              <p className="muted family-none">Nothing here matches.</p>
            ) : (
              <ul className="covers family-covers">
                {shown.map((t) => {
                  const allowed = !!person.allowed[t.key];
                  return (
                    <li key={t.key} className={`family-card ${allowed ? "allowed" : ""}`}>
                      <label className="family-pick">
                        <input
                          type="checkbox"
                          checked={selected.has(t.key)}
                          onChange={() => toggleSelected(t.key)}
                          aria-label={`Select ${t.title}`}
                        />
                      </label>
                      <Link className="cover-card" to={linkOf(t)}>
                        <span className="cover-wrap">
                          <Cover title={t.title} src={t.poster_url || undefined} />
                        </span>
                        <span className="cover-title">{t.title}</span>
                        <span className="meta">
                          {[t.year, t.media_type === "tv" ? "Series" : "Film"].filter(Boolean).join(" · ")}
                        </span>
                      </Link>
                      <button
                        type="button"
                        className="who-person family-toggle"
                        aria-pressed={allowed}
                        aria-label={`${allowed ? "Allowed" : "Allow"}: ${t.title}`}
                        onClick={() => void change(allowed ? [] : [t.key], allowed ? [t.key] : [])}
                      >
                        {allowed ? (
                          <Check size={15} strokeWidth={3} aria-hidden="true" />
                        ) : (
                          <Plus size={15} strokeWidth={3} aria-hidden="true" />
                        )}
                        {allowed ? "Allowed" : "Allow"}
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        </>
      )}
    </Page>
  );
}


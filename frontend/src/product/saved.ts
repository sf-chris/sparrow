import { useEffect, useReducer } from "react";
import { api, post } from "./api";
import { sendMarks, unrateMarks, verdictOf, type Rating, type Status } from "./marks";

/** Titles saved to your list (To watch), shared by every save button on
 *  the page: For you, theme pages and search. Read once; each tap saves or
 *  takes it off at once and puts it back if the server says no. */
type Listed = { titles: { key: string; verdict: string | null; status: Status; rating: Rating }[] };
/** A title on their list, as far as a pick's status menu and heart need. */
export type Mine = { status: Status | ""; rating: Rating; verdict: string | null };

let saved: Set<string> | null = null;
let mine: Map<string, Mine> | null = null;
let loading: Promise<void> | null = null;
let loadedAt = 0;
const listeners = new Set<() => void>();
const changed = () => listeners.forEach((listener) => listener());

/** Read their list (once, or again when `fresh` and it's a few seconds old:
 *  a mark made on another page since). */
function load(fresh = false) {
  if (fresh && loadedAt && Date.now() - loadedAt > 5000 && !sending) loading = null;
  loading ||= api<Listed>("/recommendations/list").then(
    (answer) => {
      saved = new Set(answer.titles.filter((t) => t.verdict === "want").map((t) => t.key));
      mine = new Map(
        answer.titles.map((t) => [t.key, { status: t.status, rating: t.rating, verdict: t.verdict }]),
      );
      loadedAt = Date.now();
      changed();
    },
    () => {
      saved = new Set();
      mine = new Map();
      loading = null; // try again next time a button appears
    },
  );
}

export type Savable = { media_type: "movie" | "tv"; tmdb_id: number };

export function useSaved() {
  const [, rerender] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    listeners.add(rerender);
    load();
    return () => {
      listeners.delete(rerender);
    };
  }, []);
  const keyOf = (title: Savable) => `${title.media_type}:${title.tmdb_id}`;
  return {
    isSaved: (title: Savable) => saved?.has(keyOf(title)) ?? false,
    toggle(title: Savable) {
      const key = keyOf(title);
      const was = saved?.has(key) ?? false;
      const set = (on: boolean) => {
        saved = new Set(saved || []);
        if (on) saved.add(key);
        else saved.delete(key);
        changed();
      };
      set(!was);
      post("/recommendations/feedback", {
        media_type: title.media_type,
        tmdb_id: title.tmdb_id,
        verdict: was ? "clear" : "want",
        reason: "",
      }).catch(() => set(was));
    },
  };
}

/** Marks go one at a time, in order; their list is read again after a failure. */
let queue: Promise<void> = Promise.resolve();
let sending = 0;
function send(title: Savable, verdicts: string[]) {
  sending++;
  queue = queue
    .then(() => sendMarks(title.media_type, title.tmdb_id, verdicts))
    .catch(() => {
      loading = null;
      load();
    })
    .finally(() => {
      sending--;
    });
}

/** A title's status and heart on For you picks: shown at once, then sent.
 *  Shares the list read with the save buttons. */
export function useMarks() {
  const [, rerender] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    listeners.add(rerender);
    load(true);
    return () => {
      listeners.delete(rerender);
    };
  }, []);
  const keyOf = (title: Savable) => `${title.media_type}:${title.tmdb_id}`;
  function put(title: Savable, change: (was: Mine | undefined) => Mine | undefined) {
    const key = keyOf(title);
    mine = new Map(mine || []);
    saved = new Set(saved || []);
    const next = change(mine.get(key));
    if (next) mine.set(key, next);
    else mine.delete(key);
    if (next?.verdict === "want") saved.add(key);
    else saved.delete(key);
    changed();
  }
  return {
    of: (title: Savable) => mine?.get(keyOf(title)),
    setStatus(title: Savable, value: Status | "remove" | "") {
      if (!value) return;
      if (value === "remove") put(title, () => undefined);
      else
        put(title, (was) => ({
          status: value,
          rating: value === "not_for_me" ? null : was?.rating ?? null,
          verdict: verdictOf(value),
        }));
      send(title, [verdictOf(value)]);
    },
    toggleLoved(title: Savable) {
      const was = mine?.get(keyOf(title));
      if (was?.rating === "loved") {
        // Off: it stays on their list (Watched, if the heart was all there was).
        const marks = unrateMarks(was);
        put(title, (m) => m && {
          ...m,
          rating: null,
          status: marks.length > 1 ? "watched" : m.status,
          verdict: marks.length > 1 ? "seen" : m.verdict,
        });
        send(title, marks);
        return;
      }
      put(title, (m) => ({
        status: !m?.status || m.status === "not_for_me" ? "watched" : m.status,
        rating: "loved",
        verdict: !m?.verdict || m.verdict === "dismiss" ? "liked" : m.verdict,
      }));
      send(title, ["liked"]);
    },
  };
}

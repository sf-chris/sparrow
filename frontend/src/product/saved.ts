import { useEffect, useReducer } from "react";
import { api, post } from "./api";

/** Titles saved to your list (To watch), shared by every save button on
 *  the page: For you, theme pages and search. Read once; each tap saves or
 *  takes it off at once and puts it back if the server says no. */
type Listed = { titles: { key: string; verdict: string }[] };

let saved: Set<string> | null = null;
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();
const changed = () => listeners.forEach((listener) => listener());

function load() {
  loading ||= api<Listed>("/recommendations/list").then(
    (answer) => {
      saved = new Set(answer.titles.filter((t) => t.verdict === "want").map((t) => t.key));
      changed();
    },
    () => {
      saved = new Set();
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

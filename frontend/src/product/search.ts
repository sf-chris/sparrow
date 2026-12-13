import { useCallback, useEffect, useState } from "react";
import { post } from "./api";

/** Letters and digits only: "starwars" finds "Star Wars". */
export const squash = (text: string) =>
  text
    .normalize("NFKD")
    .replace(/[̀-ͯ]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "");

type Answer = { q: string; keys: Set<string>; why: Record<string, string> };

/** Searching a page's own titles (the Library, Your list) with Find's
 *  matching: names with typos, spacing and initials, then people, studios,
 *  film series, genres and years, kept to the keys given ("movie:11").
 *  Plain text matches show at once; the server's answer joins them as it
 *  arrives. `why` names what a title was found by when not its name. */
export function useWithin(query: string, keys: string[]) {
  const [found, setFound] = useState<Answer>();
  useEffect(() => {
    if (!query.trim() || !keys.length) return;
    let live = true;
    const timer = window.setTimeout(() => {
      post<{ keys: string[]; why: Record<string, string> }>("/suggest/within", { q: query, keys }).then(
        (answer) => live && setFound({ q: query, keys: new Set(answer.keys), why: answer.why }),
        () => undefined, // the plain match stands
      );
    }, 120);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [query, keys]);
  const answer = found && found.q === query ? found : undefined;
  const matches = useCallback(
    (title: string, key: string) => {
      const q = query.trim().toLowerCase();
      if (!q) return true;
      const squashed = squash(q);
      return (
        title.toLowerCase().includes(q) ||
        (squashed.length > 2 && squash(title).includes(squashed)) ||
        !!answer?.keys.has(key)
      );
    },
    [query, answer],
  );
  const why = useCallback((key: string) => answer?.why[key], [answer]);
  return { matches, why };
}

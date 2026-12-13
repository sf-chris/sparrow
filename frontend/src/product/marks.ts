import { post } from "./api";
import type { Dot, DropdownOption } from "./Dropdown";

/** Where someone is with a title on their list. */
export type Status = "watching" | "watched" | "want" | "dropped" | "not_for_me";
export type Rating = "loved" | "disliked" | null;
/** What is stored for it here. */
export type Content = "stored" | "coming" | "asked" | "not_stored";

/** A title on their list, as `/recommendations/list` gives it. */
export type Entry = {
  key: string;
  media_type: "movie" | "tv";
  tmdb_id: number;
  title: string;
  year: string;
  poster_url?: string | null;
  status: Status;
  rating: Rating;
  /** Their own mark; none when it's here from watching, a request or following. */
  verdict: string | null;
  episodes: number;
  requested: boolean;
  following: boolean;
  content: Content;
  at?: number;
};

/** Each status: its words, its coloured ball, and the mark it sends. */
export const STATUSES: { value: Status; label: string; dot: Dot; verdict: string }[] = [
  { value: "want", label: "To watch", dot: "blue", verdict: "want" },
  { value: "watching", label: "Watching", dot: "accent", verdict: "watching" },
  { value: "watched", label: "Watched", dot: "ink", verdict: "seen" },
  { value: "dropped", label: "Dropped", dot: "grey", verdict: "dropped" },
  { value: "not_for_me", label: "Not for me", dot: "red", verdict: "dismiss" },
];

/** A title's status menu: the statuses, then taking it off the list. Not on
 *  their list yet, it offers to add it instead. */
export const statusChoices = (onList: boolean): DropdownOption<Status | "remove" | "">[] => [
  ...(onList ? [] : [{ value: "" as const, label: "Add to your list" }]),
  ...STATUSES.map(({ value, label, dot }) => ({ value, label, dot })),
  ...(onList
    ? [{ separator: true as const }, { value: "remove" as const, label: "Take off your list", danger: true }]
    : []),
];

/** The mark a status (or "remove") sends. */
export const verdictOf = (value: Status | "remove") =>
  value === "remove" ? "remove" : STATUSES.find((s) => s.value === value)!.verdict;

/** Send a mark for a title: a status, liked/unrate, or remove. */
export const mark = (media_type: "movie" | "tv", tmdb_id: number, verdict: string) =>
  post("/recommendations/feedback", { media_type, tmdb_id, verdict, reason: "" });

const RATINGS = ["liked", "disliked"];
/** Has only a rating: no status of their own, so "watched" comes from the rating. */
const ratingOnly = (entry?: Pick<Entry, "verdict"> | null) => RATINGS.includes(entry?.verdict || "");

/** Take the rating away and keep the title on their list. A rating alone said
 *  they watched it; taken away, that would leave nothing and the title would
 *  go. So it's marked Watched first. */
export const unrateMarks = (entry?: Pick<Entry, "verdict"> | null) =>
  ratingOnly(entry) ? ["seen", "unrate"] : ["unrate"];

/** The marks that put a title back as it was (Undo): its rating, then its
 *  status. `prev` is the entry before the change (none: it wasn't on their
 *  list); `removed` says the change took it off. */
export function restoreMarks(prev: Entry | undefined, removed: boolean): string[] {
  if (!prev) return ["remove"];
  const rating = prev.rating === "loved" ? "liked" : prev.rating === "disliked" ? "disliked" : "unrate";
  if (prev.verdict && !ratingOnly(prev)) return [rating, prev.verdict];
  // Taken off: a rating brings it back by itself; with nothing of their own,
  // its status is set as it showed.
  if (removed) return prev.rating ? [rating] : [rating, verdictOf(prev.status)];
  return [rating, "clear"];
}

/** Send marks one after another (each reads what the one before left). */
export async function sendMarks(media_type: "movie" | "tv", tmdb_id: number, verdicts: string[]) {
  for (const verdict of verdicts) await mark(media_type, tmdb_id, verdict);
}

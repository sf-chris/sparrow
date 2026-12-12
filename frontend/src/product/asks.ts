import { useEffect, useReducer } from "react";
import { api, post, type Ask } from "./api";

/** Requests waiting for an administrator's OK, shared by the pages that show
 *  them: looked at again every half minute while Sparrow is in view. */
type Listed = { asks: Ask[]; waiting: number };
let listed: Listed | null = null;
let loading: Promise<void> | null = null;
const listeners = new Set<() => void>();
const changed = () => listeners.forEach((listener) => listener());

export function refreshAsks() {
  loading ||= api<Listed>("/asks")
    .then((value) => {
      listed = value;
      changed();
    })
    .catch(() => {})
    .finally(() => {
      loading = null;
    });
  return loading;
}

export function useAsks(enabled = true) {
  const [, rerender] = useReducer((n: number) => n + 1, 0);
  useEffect(() => {
    if (!enabled) return;
    listeners.add(rerender);
    void refreshAsks();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void refreshAsks();
    }, 30000);
    const seen = () => document.visibilityState === "visible" && void refreshAsks();
    document.addEventListener("visibilitychange", seen);
    return () => {
      listeners.delete(rerender);
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", seen);
    };
  }, [enabled]);
  return listed;
}

export async function approveAsk(id: string) {
  try {
    return await post<Ask>(`/asks/${id}/approve`);
  } finally {
    void refreshAsks();
  }
}
export async function declineAsk(id: string, note: string) {
  try {
    return await post<Ask>(`/asks/${id}/decline`, { note });
  } finally {
    void refreshAsks();
  }
}
export async function withdrawAsk(id: string) {
  try {
    return await api<Ask>(`/asks/${id}`, { method: "DELETE" });
  } finally {
    void refreshAsks();
  }
}

/** What was asked for, in a line: "S1 E1–E3 · and new episodes as they air". */
export function askedFor(ask: Ask) {
  return [
    ask.media_type === "tv" ? ask.episodes || "Episodes" : "Film",
    ask.following === "keep_current" ? "and new episodes as they air" : "",
  ]
    .filter(Boolean)
    .join(" · ");
}

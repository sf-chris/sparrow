export class RequestError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

export async function api<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const response = await fetch(`/api/v1${path}`, {
    ...options,
    headers: {
      "Content-Type": "application/json",
      "X-Sparrow-Request": "1",
      ...options.headers,
    },
    credentials: "same-origin",
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    const detail = Array.isArray(body.detail)
      ? body.detail.map((d: { msg: string }) => d.msg).join(" ")
      : body.detail;
    if (response.status === 401 && !path.startsWith("/auth/"))
      window.dispatchEvent(new Event("sparrow:signed-out"));
    throw new RequestError(
      detail || "That didn’t work. Try again.",
      response.status,
    );
  }
  return response.json();
}
export const post = <T>(path: string, body: unknown = {}) =>
  api<T>(path, { method: "POST", body: JSON.stringify(body) });
export const patch = <T>(path: string, body: unknown) =>
  api<T>(path, { method: "PATCH", body: JSON.stringify(body) });
export type User = {
  id: string;
  name: string;
  username: string;
  role: "admin" | "requester" | "viewer";
  welcomed: boolean;
  disabled: boolean;
  theme: string;
  preferences: Partial<Preferences>;
  library_scope: string[] | null;
};
export type Preferences = {
  preferred_quality: string;
  min_quality: string;
  audio_pref: string;
  subtitle_languages: string[];
  subtitle_mode: string;
  subtitle_kind: string;
  subtitle_auto_prepare: boolean;
  verify_subtitles: boolean;
  require_subtitles: boolean;
  max_file_size_gb: number;
  monitoring: string;
  urgency: string;
  prefer_smaller_files: boolean;
  storage: string;
};
export type Effective = {
  principal: string;
  version: string;
  values: Preferences;
  sources: Record<string, string>;
  policy: Policy;
};
export type Policy = {
  max_quality: string;
  max_file_size_gb: number;
  max_agent_calls: number;
  max_agent_dollars: number;
  for_you_dollars: number;
};
export type Auth = {
  needs_setup?: boolean;
  server_setup?: { complete: boolean; deferred: boolean } | null;
  user: User | null;
  preferences: Effective | null;
  /** Sparrow Connect's https address, once it works (see secure.ts). */
  secure_address?: string | null;
};
export type Track = {
  index: number;
  codec: string;
  language: string;
  title: string;
  default: boolean;
  forced: boolean;
  hearing_impaired: boolean;
};
export type Asset = {
  id: string;
  item_id: string;
  node_id: string;
  root_id: string;
  path: string;
  season?: number;
  episode?: number;
  state: string;
  verified_at?: number;
  facts: {
    duration: number;
    quality: string;
    size_bytes: number;
    audio_tracks: Track[];
    subtitle_tracks: Track[];
    video_codec: string;
    version: { size_bytes: number; mtime_ns: number };
  };
  watch?: {
    position: number;
    duration: number;
    watched: boolean;
    updated: number;
  };
};
export type Item = {
  id: string;
  title: string;
  media_type: "movie" | "tv";
  tmdb_id?: number;
  year?: number;
  overview: string;
  poster_url?: string;
  backdrop_url?: string;
  library_id: string;
  state: string;
  ready_count: number;
  assets: Asset[];
  size_bytes: number;
};
export type Job = {
  id: string;
  tmdb_id: number;
  media_type: "movie" | "tv";
  title: string;
  status: string;
  state_line: string;
  wanted_episodes: Record<string, number[]>;
  user_id: string;
  node_id: string;
  root_id: string;
  placement: string;
  preferred_quality: string;
  audio_pref: string;
  urgency: string;
  updated_at: number;
  preferences: Effective;
  revision: number;
  needs_attention?: boolean;
  poster_path?: string;
  requested_by?: string;
  created_at?: number;
  transfer?: {
    state: "downloading" | "paused" | "checking" | "done";
    progress: number;
    eta_seconds: number;
    speed: number;
  } | null;
};
export type Title = {
  tmdb_id: number;
  media_type: "movie" | "tv";
  title: string;
  year: string;
  overview: string;
  poster_url?: string;
  backdrop_url?: string;
  seasons: { season_number: number; episode_count: number; name?: string }[];
  genres?: string[];
  cast?: { name: string; character: string; photo_url?: string | null }[];
  makers?: string[];
  episode_names?: Record<string, string>;
  items: Item[];
  /** Saved with nothing stored: its files were removed. */
  kept?: { removed_at: number; removed_by: string; size_bytes: number } | null;
  jobs: Job[];
  /** Asked for, waiting for an administrator's OK. */
  asks?: Ask[];
  preferences?: Effective;
  runtime?: number;
};
/** A requester's request: nothing downloads until an administrator approves. */
export type Ask = {
  id: string;
  user_id: string;
  by: string;
  media_type: "movie" | "tv";
  tmdb_id: number;
  state: "waiting" | "approved" | "declined";
  at: number;
  title: string;
  year: string;
  poster_url?: string | null;
  /** "S1 E1–E3 · S2 E1", or empty for a film. */
  episodes: string;
  wanted_episodes: Record<string, number[]> | null;
  /** "keep_current": new episodes follow as they air. */
  following: string;
  decided_at?: number | null;
  decided_by: string;
  note: string;
  job_id: string;
};
/** A computer's jobs: what the household wants it to do. */
export type JobKey = "storage" | "downloads" | "subtitles";
export type Jobs = Record<JobKey, boolean>;
/** One line of a computer's card: a job, whether it works, and what fixes it. */
export type JobRow = {
  job: JobKey | "playback";
  on: boolean;
  state: "ready" | "attention" | "waiting" | "off";
  line: string;
  fix: "folders" | "repair" | "download_app" | null;
};
/** Which Sparrow a computer runs: the version identifies the code; commit and date label it. */
export type Release = { version: string; commit: string; date: string };
export type Update = {
  state: "current" | "available" | "starting" | "updating" | "failed" | "unsupported";
  running: Release;
  latest: Release;
  /** Update by itself; null for this server, which updates with its image. */
  auto: boolean | null;
  step?: "downloading" | "checking" | "waiting" | "restarting";
  error?: string;
};
export type Health = {
  update?: Update | null;
  state: "online" | "offline" | "revoked";
  line: string;
  last_seen?: number;
  runs_sparrow: boolean;
  jobs: Jobs;
  rows: JobRow[];
  attention: number;
};
export type NodeInfo = {
  id: string;
  name: string;
  online: boolean;
  disabled: boolean;
  last_seen: number;
  /** Sparrow's verified library files on this computer. */
  library_bytes?: number;
  health?: Health;
  /** What Sparrow found in its library folders (see found.py). */
  found?: {
    checked: number;
    looking: boolean;
    /** Files waiting for someone to say what they are. */
    unsure: number;
    /** Titles it added by itself or was told, this week. */
    added: number;
    error: string;
  } | null;
  /** Titles moving to its new library folder, until the old one is empty. */
  relocation?: {
    from_root: string;
    from_path: string;
    to_path: string;
    done: number;
    total: number;
    problem: string;
  } | null;
  capabilities: {
    platform: string;
    hostname?: string;
    /** Its folders can be browsed and chosen from Sparrow. */
    folders?: boolean;
    probe: boolean;
    transcode: boolean;
    download: boolean;
    downloader_state?: string;
    speech?: {
      ready?: boolean;
      device?: string;
      gpu?: string | null;
      installing?: boolean;
      progress?: number;
      error?: string | null;
    };
    roots: {
      id: string;
      available: boolean;
      free_bytes?: number;
      total_bytes?: number;
      /** Sparrow's verified library files in this folder. */
      library_bytes?: number;
      /** How many titles those files make. */
      library_titles?: number;
      /** Folders that share a disk share this. */
      disk?: string;
      writable?: boolean;
      error?: string;
      label?: string;
    }[];
  };
};

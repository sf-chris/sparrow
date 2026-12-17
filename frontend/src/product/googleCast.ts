/** Playing on a TV: Google Cast, and TVs with Sparrow's own TV app.
 *
 * Google Cast: Chrome's own Cast menu and the player's Play on TV button.
 * The TV (a Chromecast, or a TV with Google Cast built in) fetches the video
 * itself, from a playback session's cast links, and plays it at full quality;
 * this page is only the remote. Chrome offers it on https pages only, which
 * is Sparrow Connect's address (see secure.ts), and it needs Google's sender
 * library, loaded on the first page that plays.
 *
 * Sparrow's TV app (android-tv/, screens.py): a TV connected to this person
 * by a code, from any browser, anywhere. The server passes what this page
 * asks on to the TV, which fetches the same cast links, and saves the TV's
 * place from its own reports; this page asks the server how it's doing.
 * Both kinds share the state and the calls below, so the player, its
 * "Playing on" screen and the mini player drive either.
 *
 * The connection outlives the page that started it: what plays on the TV
 * is remembered here, so its place keeps being saved while the app is open,
 * and a reload picks it up again from the TV (customData, or the server). */
import { useSyncExternalStore } from "react";
import { api, post, RequestError } from "./api";

const SDK = "https://www.gstatic.com/cv/js/sender/v1/cast_sender.js?loadCastFramework=1";
const SAVE_EVERY_MS = 5000;

/** What a playback session offers a TV (see backend playback.py). */
export type TvPlayback = {
  id: string;
  position: number;
  duration: number;
  audio_index: number | null;
  subtitles: { index: number; language: string; title?: string }[];
  cast: {
    subtitles: { index: number; url: string }[];
    tv: { url: string; content_type: string; segments: "fmp4" | "ts" | null };
    poster: string | null;
  };
};
export type CastMedia = {
  asset: string;
  session: string;
  /** What it is, for the mini player: the film or series, the episode, the poster. */
  title: string;
  detail: string;
  poster: string | null;
  audio: number | null;
  /** The subtitle showing on the TV: an index of the session's, or -1. */
  subtitle: number;
  time: number;
  duration: number;
  paused: boolean;
  muted: boolean;
  /** The TV finished it, or couldn't play it. */
  ended: boolean;
  failed: boolean;
  /** A Sparrow TV is still starting it ("starting"), or isn't on yet ("away"). */
  waiting: "" | "starting" | "away";
};
/** A TV with Sparrow's TV app, connected to this person by a code. */
export type Screen = {
  id: string;
  name: string;
  /** Its app is listening: the TV is on. */
  online: boolean;
  /** In the same house as this browser. */
  here: boolean;
  /** Video it plays as it is (asked for when making its stream). */
  video: string[];
  playing: { title: string; episode: string; asset_id: string } | null;
};
type ScreenStatus = Screen & {
  state: {
    state: string;
    position?: number;
    duration?: number;
    subtitle?: number;
    muted?: boolean;
    session_id?: string;
  };
  current: {
    session_id: string;
    asset_id: string;
    title: string;
    episode: string;
    subtitles: { index: number }[];
  } | null;
};
export type CastState = {
  /** Google Cast works on this page: Chrome, on a secure address. */
  ready: boolean;
  /** A TV is in reach (or connected). */
  devices: boolean;
  state: "off" | "connecting" | "on";
  device: string;
  /** Counts connections, so a page acts once on each. */
  connection: number;
  media: CastMedia | null;
  /** Which kind of TV is connected. */
  via: "google" | "sparrow" | null;
  /** This person's TVs with Sparrow's app. */
  screens: Screen[];
};

// Google's library has no types here.
declare global {
  interface Window {
    __onGCastApiAvailable?: (available: boolean, reason?: string) => void;
    cast?: any;
    chrome?: any;
  }
}

let state: CastState = {
  ready: false,
  devices: false,
  state: "off",
  device: "",
  connection: 0,
  media: null,
  via: null,
  screens: [],
};
const listeners = new Set<() => void>();
function set(changes: Partial<CastState>) {
  state = { ...state, ...changes };
  listeners.forEach((listener) => listener());
}
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};
export const useCast = () => useSyncExternalStore(subscribe, () => state);

/** Chrome and Chromium browsers, not iPhones and iPads (which AirPlay). */
export function castBrowser() {
  const agent = navigator.userAgent;
  return (
    /Chrome\/|Chromium\//.test(agent) &&
    !/CriOS|EdgiOS|FxiOS|OPiOS|SamsungBrowser/.test(agent) &&
    !("WebKitPlaybackTargetAvailabilityEvent" in window)
  );
}

let context: any = null;
let player: any = null;
let controller: any = null;
let loading: Promise<boolean> | null = null;
/** What this app put on the TV: the playback session and its tracks. */
let playing: {
  asset: string;
  session: string;
  title: string;
  detail: string;
  poster: string | null;
  audio: number | null;
  subtitles: number[];
  subtitle: number;
  duration: number;
} | null = null;
let ended = false;
let failed = false;
// The subtitle this page last asked the TV for (its track ids), until the TV
// shows it, and the corrections sent since (see watch).
let asked: { ids: number[]; at: number } | null = null;
let corrections = 0;
// How long a TV has to show what was asked before a difference is its own.
const SETTLE_MS = 10000;
let saved = 0;
// The TV's last place: the remote player forgets it as the TV goes.
let place = 0;
// A Sparrow TV: which, its last report and when it came (this page's clock).
let screen: Screen | null = null;
/** The connected TV's last report, and when it came (this page's clock). */
let tvReport: {
  state: string;
  position: number;
  duration: number;
  muted: boolean;
  at: number;
} | null = null;
let polling = 0;
let awaySince = 0;

// Set while something of this app's plays on a TV, so any page loaded meanwhile
// joins it (resumeCast) and shows the mini player. A Sparrow TV's entry says
// which, and what plays there.
const ON_TV = "sparrow.on-tv";
/** On a page other than Watch: join the TV this app was playing on, if any. */
export function resumeCast() {
  const kept = localStorage.getItem(ON_TV);
  if (!kept) return;
  try {
    const saved = JSON.parse(kept);
    if (saved?.screen) return void adoptScreen(saved);
  } catch {
    // The Google Cast entry: no details kept.
  }
  void startCast();
}

/** This person's Sparrow TVs, asked again by each page that plays. */
export async function loadScreens() {
  try {
    const { screens } = await api<{ screens: Screen[] }>("/screens");
    set({ screens });
  } catch {
    // Signed out or offline: none to offer.
  }
}

/** The video a connected TV plays as it is (Chromecasts: H.264). */
export function tvVideo() {
  return state.via === "sparrow" && screen?.video.length ? screen.video : ["h264"];
}

/** Load Google's sender library once, where it can work. */
export function startCast(): Promise<boolean> {
  if (loading) return loading;
  if (!window.isSecureContext || !castBrowser()) return (loading = Promise.resolve(false));
  loading = new Promise<boolean>((resolve) => {
    const timer = window.setTimeout(() => resolve(false), 15000);
    window.__onGCastApiAvailable = (available) => {
      window.clearTimeout(timer);
      try {
        if (available) setUp();
        resolve(available && !!context);
      } catch {
        resolve(false);
      }
    };
    const script = document.createElement("script");
    script.src = SDK;
    script.async = true;
    script.onerror = () => {
      window.clearTimeout(timer);
      resolve(false);
    };
    document.head.appendChild(script);
  });
  return loading;
}

function setUp() {
  if (context) return; // Google's library can say it's ready twice.
  const framework = window.cast.framework;
  const cast = window.chrome.cast;
  context = framework.CastContext.getInstance();
  context.setOptions({
    receiverApplicationId: cast.media.DEFAULT_MEDIA_RECEIVER_APP_ID,
    // A reload or another tab of this site joins the TV it was playing on.
    autoJoinPolicy: cast.AutoJoinPolicy.ORIGIN_SCOPED,
  });
  player = new framework.RemotePlayer();
  controller = new framework.RemotePlayerController(player);
  context.addEventListener(framework.CastContextEventType.CAST_STATE_CHANGED, castChanged);
  context.addEventListener(framework.CastContextEventType.SESSION_STATE_CHANGED, sessionChanged);
  controller.addEventListener(framework.RemotePlayerEventType.ANY_CHANGE, playerChanged);
  set({ ready: true });
  castChanged();
  // Already connected (a reload while the TV plays): pick it up.
  if (context.getCurrentSession()) adopt();
}

function deviceName() {
  return context?.getCurrentSession()?.getCastDevice()?.friendlyName || "your TV";
}

function castChanged() {
  const states = window.cast.framework.CastState;
  const now = context.getCastState();
  const devices = now !== states.NO_DEVICES_AVAILABLE;
  // A Sparrow TV is connected: Google's state only says whether a Chromecast is near.
  if (state.via === "sparrow") return set({ devices });
  set({
    devices,
    state: now === states.CONNECTED ? "on" : now === states.CONNECTING ? "connecting" : "off",
    device: deviceName(),
    via: now === states.CONNECTED || now === states.CONNECTING ? "google" : null,
  });
}

function sessionChanged(event: { sessionState: string }) {
  const states = window.cast.framework.SessionState;
  if (event.sessionState === states.SESSION_STARTED || event.sessionState === states.SESSION_RESUMED) {
    // Chosen from Chrome's own menu while a Sparrow TV played: that one stops.
    if (state.via === "sparrow") void leaveScreen();
    if (event.sessionState === states.SESSION_RESUMED) adopt();
    set({ connection: state.connection + 1, device: deviceName(), state: "on", via: "google" });
  } else if (event.sessionState === states.SESSION_ENDED && state.via !== "sparrow") {
    void finish();
  }
}

/** What the TV plays, if this app put it there (after a reload). The
 * subtitle is the one the TV shows now: customData says only what was
 * chosen when it was sent. */
function adopt() {
  const media = context.getCurrentSession()?.getMediaSession();
  const mine = media?.media?.customData?.sparrow;
  if (!mine || playing?.session === mine.session) return;
  playing = { title: "", detail: "", poster: null, ...mine, subtitle: -1 };
  if (playing) playing.subtitle = shownOnTv(media);
  ended = failed = false;
  asked = null;
  corrections = 0;
  watch(media);
  publish();
}

/** The subtitle the TV shows (an index of the session's), or -1. */
function shownOnTv(media: any) {
  const count = playing?.subtitles.length ?? 0;
  const id = (media?.activeTrackIds || []).find((id: number) => id >= 1 && id <= count);
  return id && playing ? playing.subtitles[id - 1] : -1;
}

/** A media session's end: finished, or the TV couldn't play it. And its
 * subtitle: what this page asked for is put right if the TV doesn't show it
 * (a TV can pick a track of its own accord as it loads), a few times at most.
 * A change made on the TV itself (its own Captions button, or another phone)
 * is the viewer's choice, and this page follows it. */
function watch(media: any) {
  media?.addUpdateListener?.(() => {
    const sent = media.media?.customData?.sparrow?.session;
    if (playing && media.playerState !== "IDLE" && (!sent || sent === playing.session)) {
      const shown = shownOnTv(media);
      const ids = trackIds(shown);
      if (asked && ids.join() === asked.ids.join()) asked = null;
      else if (asked && Date.now() - asked.at < SETTLE_MS && corrections < 3) {
        corrections += 1;
        media.editTracksInfo(
          new window.chrome.cast.media.EditTracksInfoRequest(asked.ids),
          () => {},
          () => {},
        );
      } else {
        asked = null;
        if (shown !== playing.subtitle) {
          playing.subtitle = shown;
          publish();
        }
      }
    }
    if (media.playerState !== "IDLE" || !playing) return;
    const reasons = window.chrome.cast.media.IdleReason;
    if (media.idleReason === reasons.FINISHED) {
      ended = true;
      void save(true);
    } else if (media.idleReason === reasons.ERROR) failed = true;
    publish();
  });
}

function playerChanged() {
  if (!playing || state.via === "sparrow") return;
  publish();
  if (!player.isPaused && Date.now() - saved > SAVE_EVERY_MS) void save();
}

/** Where the TV is: Google's remote player, or a Sparrow TV's last report
 * moved on by the time since. */
function remoteNow() {
  if (state.via !== "sparrow")
    return {
      time: player?.currentTime || 0,
      duration: player?.duration || 0,
      paused: !!player?.isPaused,
      muted: !!player?.isMuted,
    };
  const report = tvReport;
  if (!report) return { time: place, duration: 0, paused: false, muted: false };
  const moved = report.state === "playing" ? (Date.now() - report.at) / 1000 : 0;
  return {
    time: Math.min(report.position + moved, report.duration || Infinity),
    duration: report.duration,
    paused: report.state === "paused",
    muted: report.muted,
  };
}

function publish() {
  const now = remoteNow();
  if (now.time > 0) place = now.time;
  const away = tvReport?.state === "waiting" || tvReport?.state === "offline";
  set({
    media: playing && {
      asset: playing.asset,
      session: playing.session,
      title: playing.title,
      detail: playing.detail,
      poster: playing.poster,
      audio: playing.audio,
      subtitle: playing.subtitle,
      time: now.time,
      duration: now.duration || playing.duration,
      paused: now.paused,
      muted: now.muted,
      ended,
      failed,
      waiting:
        state.via !== "sparrow" ? "" : away ? "away" : tvReport?.state === "loading" ? "starting" : "",
    },
  });
}

/** The TV's place, saved as the place to resume. The sequence is the clock,
 * so a reloaded page carries on where the last one counted to. */
async function save(finished = false, target = playing) {
  // A Sparrow TV's own reports save its place (screens.py).
  if (state.via === "sparrow") return;
  if (player?.currentTime > 0) place = player.currentTime;
  if (!target || (!place && !finished)) return;
  saved = Date.now();
  await api(`/playback/${target.session}/progress`, {
    method: "PUT",
    keepalive: true,
    body: JSON.stringify({ position: place, sequence: saved, ended: finished, claim: true }),
  }).catch(() => {});
}

const closeSession = (id: string) =>
  api(`/playback/${id}`, { method: "DELETE", keepalive: true }).catch(() => {});

/** The TV went (stopped, switched off, or taken by another phone): save its
 * place and end its links. */
async function finish() {
  const last = playing;
  // A Sparrow TV saved its own place as it played (screens.py).
  const sparrow = state.via === "sparrow";
  playing = null;
  screen = null;
  tvReport = null;
  window.clearTimeout(polling);
  localStorage.removeItem(ON_TV);
  set({ media: null, state: "off", via: null });
  if (!last) return;
  if (!sparrow) await save(ended, last);
  void closeSession(last.session);
}

/** Where the TV had got to, for this screen to carry on from. */
export const tvPlace = () => place;

/** Chrome's own list of TVs. Resolves once connected; rejects if closed. */
export async function chooseTv() {
  if (!context) return;
  await context.requestSession();
}

/** Stop the TV and come back to this screen. */
export function stopTv() {
  if (state.via === "sparrow") return void leaveScreen();
  context?.endCurrentSession(true);
}

/** Play a playback session on the connected TV. */
export async function playOnTv(
  playback: TvPlayback,
  details: {
    asset: string;
    title: string;
    episode?: { series: string; season?: number | null; episode: number; name?: string };
    subtitle: number;
    autoplay: boolean;
  },
) {
  if (state.via === "sparrow") return playOnScreen(playback, details);
  const session = context?.getCurrentSession();
  if (!session) throw new Error("The TV isn’t connected any more.");
  const cast = window.chrome.cast;
  const absolute = (path: string) => new URL(path, window.location.href).href;
  const url = absolute(playback.cast.tv.url);
  const info = new cast.media.MediaInfo(url, playback.cast.tv.content_type);
  info.contentUrl = url;
  info.streamType = cast.media.StreamType.BUFFERED;
  info.duration = playback.duration;
  // Named as the receiver knows them (the values, should a library lack the names).
  if (playback.cast.tv.segments === "fmp4") {
    info.hlsSegmentFormat = cast.media.HlsSegmentFormat?.FMP4 ?? "fmp4";
    info.hlsVideoSegmentFormat = cast.media.HlsVideoSegmentFormat?.FMP4 ?? "fmp4";
  } else if (playback.cast.tv.segments === "ts") {
    info.hlsSegmentFormat = cast.media.HlsSegmentFormat?.TS ?? "ts";
    info.hlsVideoSegmentFormat = cast.media.HlsVideoSegmentFormat?.MPEG2_TS ?? "mpeg2_ts";
  }
  const meta = details.episode
    ? new cast.media.TvShowMediaMetadata()
    : new cast.media.MovieMediaMetadata();
  meta.title = details.episode?.name || details.title;
  if (details.episode) {
    meta.seriesTitle = details.episode.series;
    if (details.episode.season != null) meta.season = details.episode.season;
    meta.episode = details.episode.episode;
  }
  if (playback.cast.poster) meta.images = [new cast.Image(absolute(playback.cast.poster))];
  info.metadata = meta;
  const indexes = playback.cast.subtitles.map((t) => t.index);
  info.tracks = playback.cast.subtitles.map((t, i) => {
    const offered = playback.subtitles.find((s) => s.index === t.index);
    const track = new cast.media.Track(i + 1, cast.media.TrackType.TEXT);
    track.trackContentId = absolute(t.url);
    track.trackContentType = "text/vtt";
    track.subtype = cast.media.TextTrackType.SUBTITLES;
    track.name = offered?.title || offered?.language || "Subtitles";
    if (offered?.language && offered.language !== "und") track.language = offered.language;
    return track;
  });
  const episode = details.episode;
  const next = {
    asset: details.asset,
    session: playback.id,
    title: episode ? episode.series : details.title,
    detail: episode
      ? [`${episode.season != null ? `S${episode.season} ` : ""}E${episode.episode}`, episode.name]
          .filter(Boolean)
          .join(" · ")
      : "",
    poster: playback.cast.poster ? absolute(playback.cast.poster) : null,
    audio: playback.audio_index,
    subtitles: indexes,
    subtitle: indexes.includes(details.subtitle) ? details.subtitle : -1,
    duration: playback.duration,
  };
  info.customData = { sparrow: next };
  const request = new cast.media.LoadRequest(info);
  request.currentTime = playback.position;
  request.autoplay = details.autoplay;
  request.activeTrackIds = next.subtitle === -1 ? [] : [indexes.indexOf(next.subtitle) + 1];
  const previous = playing;
  try {
    await session.loadMedia(request);
  } catch (code) {
    const error = new Error(
      code === "cancel" ? "The TV stopped loading it." : "The TV couldn’t play this.",
    );
    // Refused: the next form may play (see Watch's sendToTv).
    error.name = code === "cancel" ? "TvCancelled" : "TvRefused";
    throw error;
  }
  // The place is saved as this session's from here on.
  if (previous && previous.session !== playback.id) {
    await save(false, previous);
    void closeSession(previous.session);
  }
  playing = next;
  localStorage.setItem(ON_TV, "1");
  place = playback.position;
  ended = failed = false;
  asked = { ids: request.activeTrackIds, at: Date.now() };
  corrections = 0;
  watch(session.getMediaSession());
  publish();
}

export function toggleTv() {
  if (state.via === "sparrow") return void control(state.media?.paused ? "resume" : "pause");
  controller?.playOrPause();
}
export function seekTv(to: number) {
  if (state.via === "sparrow") {
    const at = Math.max(0, to);
    if (tvReport) tvReport = { ...tvReport, position: at, at: Date.now() };
    publish();
    return void control("seek", { position: at });
  }
  if (!player || !controller) return;
  player.currentTime = Math.max(0, Math.min(to, player.duration || to));
  controller.seek();
  void save();
}
export function muteTv() {
  if (state.via === "sparrow") return void control("mute", { muted: !state.media?.muted });
  controller?.muteOrUnmute();
}
/** The TV's text track ids (1..n, in the session's order) for a subtitle. */
function trackIds(index: number) {
  const id = playing ? playing.subtitles.indexOf(index) + 1 : 0;
  return index === -1 || !id ? [] : [id];
}
/** Show a subtitle of the session's on the TV, or none (-1). It counts as
 * chosen at once, and the watcher sees that the TV shows it. */
export function subtitleOnTv(index: number) {
  if (state.via === "sparrow") {
    if (!playing) return;
    playing.subtitle = playing.subtitles.includes(index) ? index : -1;
    publish();
    return void control("subtitle", { index: playing.subtitle });
  }
  const media = context?.getCurrentSession()?.getMediaSession();
  if (!media || !playing) return;
  const ids = trackIds(index);
  const before = playing.subtitle;
  playing.subtitle = ids.length ? index : -1;
  asked = { ids, at: Date.now() };
  corrections = 0;
  publish();
  media.editTracksInfo(
    new window.chrome.cast.media.EditTracksInfoRequest(ids),
    () => {},
    () => {
      // Refused: the TV still shows what it did, and so does this page.
      asked = null;
      if (playing) playing.subtitle = before;
      publish();
    },
  );
}

// ── Sparrow's TV app ─────────────────────────────────────────────────────────


/** Play on a Sparrow TV: the next thing sent to Play on TV goes there. */
export function chooseScreen(target: Screen) {
  if (screen?.id === target.id) return;
  if (state.via === "google") context?.endCurrentSession(true);
  if (screen) void leaveScreen();
  screen = target;
  tvReport = null;
  awaySince = 0;
  set({ via: "sparrow", state: "on", device: target.name, connection: state.connection + 1 });
}

async function playOnScreen(
  playback: TvPlayback,
  details: {
    asset: string;
    title: string;
    episode?: { series: string; season?: number | null; episode: number; name?: string };
    subtitle: number;
    autoplay: boolean;
  },
) {
  const target = screen;
  if (!target) throw new Error("The TV isn’t connected any more.");
  const episode = details.episode;
  const indexes = playback.cast.subtitles.map((t) => t.index);
  const next = {
    asset: details.asset,
    session: playback.id,
    title: episode ? episode.series : details.title,
    detail: episode
      ? [`${episode.season != null ? `S${episode.season} ` : ""}E${episode.episode}`, episode.name]
          .filter(Boolean)
          .join(" · ")
      : "",
    poster: playback.cast.poster ? new URL(playback.cast.poster, window.location.href).href : null,
    audio: playback.audio_index,
    subtitles: indexes,
    subtitle: indexes.includes(details.subtitle) ? details.subtitle : -1,
    duration: playback.duration,
  };
  const status = await post<ScreenStatus>(`/screens/${target.id}/play`, {
    session_id: playback.id,
    subtitle: next.subtitle,
    autoplay: details.autoplay,
  });
  const previous = playing;
  // The TV plays the new session now; the old one's place was saved by its reports.
  if (previous && previous.session !== playback.id) void closeSession(previous.session);
  playing = next;
  place = playback.position;
  ended = failed = false;
  localStorage.setItem(ON_TV, JSON.stringify({ screen: target.id, ...next }));
  take(status);
  void poll();
}

/** After a reload, or on another page: the TV still plays what this app sent. */
async function adoptScreen(saved: {
  screen: string;
  asset: string;
  session: string;
  title?: string;
  detail?: string;
  poster?: string | null;
  audio?: number | null;
  subtitles?: number[];
  duration?: number;
}) {
  if (state.via) return;
  try {
    const status = await api<ScreenStatus>(`/screens/${saved.screen}`);
    const current = status.current;
    if (
      !current ||
      current.session_id !== saved.session ||
      !["loading", "playing", "paused", "waiting"].includes(status.state.state)
    ) {
      localStorage.removeItem(ON_TV);
      return;
    }
    if (state.via) return;
    screen = status;
    playing = {
      asset: current.asset_id,
      session: current.session_id,
      title: saved.title ?? current.title,
      detail: saved.detail ?? current.episode,
      poster: saved.poster ?? null,
      audio: saved.audio ?? null,
      subtitles: saved.subtitles ?? current.subtitles.map((t) => t.index),
      subtitle: status.state.subtitle ?? -1,
      duration: status.state.duration ?? saved.duration ?? 0,
    };
    ended = failed = false;
    set({ via: "sparrow", state: "on", device: status.name, connection: state.connection + 1 });
    take(status);
    void poll();
  } catch {
    localStorage.removeItem(ON_TV);
  }
}

/** What the server says the TV is doing. */
function take(status: ScreenStatus) {
  if (!playing) return;
  const report = status.state;
  const current = status.current;
  // Something else plays there now (another phone), or the TV stopped it.
  if (!current || current.session_id !== playing.session) return void finish();
  if (report.state === "stopped" || report.state === "idle") return void finish();
  if (report.state === "offline" || report.state === "waiting") {
    awaySince ||= Date.now();
    // Switched off while playing: after a while this page lets it go.
    if (report.state === "offline" && Date.now() - awaySince > 90_000) return void finish();
  } else awaySince = 0;
  if (report.state === "ended") ended = true;
  if (report.state === "failed") failed = true;
  tvReport = {
    state: report.state,
    position: report.position ?? place,
    duration: report.duration ?? playing.duration,
    muted: !!report.muted,
    at: Date.now(),
  };
  publish();
}

async function poll() {
  window.clearTimeout(polling);
  const target = screen;
  if (!target || !playing) return;
  try {
    const status = await api<ScreenStatus>(`/screens/${target.id}`);
    if (screen !== target) return;
    take(status);
  } catch (error) {
    // Forgotten (in Settings, or by another tab): this page lets it go.
    if (error instanceof RequestError && error.status === 404) return void finish();
  }
  if (screen === target && playing)
    polling = window.setTimeout(() => void poll(), document.hidden ? 5000 : 1000);
}

async function control(action: string, extra: Record<string, unknown> = {}) {
  const target = screen;
  if (!target) return;
  try {
    const status = await post<ScreenStatus>(`/screens/${target.id}/control`, { action, ...extra });
    if (screen === target && action !== "stop") take(status);
  } catch {
    // The next poll says how it is.
  }
}

/** Stop the Sparrow TV and come back to this screen. */
async function leaveScreen() {
  const target = screen;
  if (!target) return;
  void control("stop");
  if (screen === target) await finish();
}

/** Google Cast: Chrome's own Cast menu and the player's Play on TV button.
 *
 * The TV (a Chromecast, or a TV with Google Cast built in) fetches the video
 * itself, from a playback session's cast links, and plays it at full quality;
 * this page is only the remote. Chrome offers it on https pages only, which
 * is Sparrow Connect's address (see secure.ts), and it needs Google's sender
 * library, loaded on the first page that plays.
 *
 * The connection outlives the page that started it: what plays on the TV
 * is remembered here, so its place keeps being saved while the app is open,
 * and a reload picks it up again from the TV (customData). */
import { useSyncExternalStore } from "react";
import { api } from "./api";
import { inApp, installNativeCast } from "./nativeApp";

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

/** Chrome and Chromium browsers, and Sparrow's iPhone app; not iPhones' and
 * iPads' browsers (which AirPlay). */
export function castBrowser() {
  if (inApp()) return true;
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
// Subtitle corrections sent to the TV since the last choice (see watch).
let corrections = 0;
let saved = 0;
// The TV's last place: the remote player forgets it as the TV goes.
let place = 0;

// Set while something of this app's plays on a TV, so any page loaded meanwhile
// joins it (resumeCast) and shows the mini player.
const ON_TV = "sparrow.on-tv";
/** On a page other than Watch: join the TV this app was playing on, if any. */
export function resumeCast() {
  if (localStorage.getItem(ON_TV)) void startCast();
}

/** Load Google's sender library once, where it can work. */
export function startCast(): Promise<boolean> {
  if (loading) return loading;
  if (!window.isSecureContext || !castBrowser()) return (loading = Promise.resolve(false));
  // In the iPhone app, the app's own sender stands in for Google's web one.
  if (inApp())
    return (loading = installNativeCast().then(
      () => {
        setUp();
        return !!context;
      },
      () => false,
    ));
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
  set({
    devices: now !== states.NO_DEVICES_AVAILABLE,
    state: now === states.CONNECTED ? "on" : now === states.CONNECTING ? "connecting" : "off",
    device: deviceName(),
  });
}

function sessionChanged(event: { sessionState: string }) {
  const states = window.cast.framework.SessionState;
  if (event.sessionState === states.SESSION_STARTED || event.sessionState === states.SESSION_RESUMED) {
    if (event.sessionState === states.SESSION_RESUMED) adopt();
    set({ connection: state.connection + 1, device: deviceName() });
  } else if (event.sessionState === states.SESSION_ENDED) {
    void finish();
  }
}

/** What the TV plays, if this app put it there (after a reload). */
function adopt() {
  const media = context.getCurrentSession()?.getMediaSession();
  const mine = media?.media?.customData?.sparrow;
  if (!mine || playing?.session === mine.session) return;
  playing = { title: "", detail: "", poster: null, ...mine, subtitle: mine.subtitle ?? -1 };
  ended = failed = false;
  corrections = 0;
  watch(media);
  publish();
}

/** A media session's end: finished, or the TV couldn't play it. And the
 * subtitle chosen here, kept on the TV: one it turns on by itself (a TV can
 * pick a track of its own accord) is put right, a few times at most. */
function watch(media: any) {
  media?.addUpdateListener?.(() => {
    if (playing && media.playerState !== "IDLE" && corrections < 3) {
      const want = trackIds(playing.subtitle);
      const ours = (media.activeTrackIds || []).filter(
        (id: number) => id >= 1 && id <= (playing?.subtitles.length ?? 0),
      );
      if (ours.join() !== want.join()) {
        corrections += 1;
        media.editTracksInfo(
          new window.chrome.cast.media.EditTracksInfoRequest(want),
          () => {},
          () => {},
        );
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
  if (!playing) return;
  publish();
  if (!player.isPaused && Date.now() - saved > SAVE_EVERY_MS) void save();
}

function publish() {
  if (player?.currentTime > 0) place = player.currentTime;
  set({
    media: playing && {
      asset: playing.asset,
      session: playing.session,
      title: playing.title,
      detail: playing.detail,
      poster: playing.poster,
      audio: playing.audio,
      subtitle: playing.subtitle,
      time: player?.currentTime || 0,
      duration: player?.duration || playing.duration,
      paused: !!player?.isPaused,
      muted: !!player?.isMuted,
      ended,
      failed,
    },
  });
}

/** The TV's place, saved as the place to resume. The sequence is the clock,
 * so a reloaded page carries on where the last one counted to. */
async function save(finished = false, target = playing) {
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
  playing = null;
  localStorage.removeItem(ON_TV);
  set({ media: null, state: "off" });
  if (last) {
    await save(ended, last);
    void closeSession(last.session);
  }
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
  corrections = 0;
  watch(session.getMediaSession());
  publish();
}

export function toggleTv() {
  controller?.playOrPause();
}
export function seekTv(to: number) {
  if (!player || !controller) return;
  player.currentTime = Math.max(0, Math.min(to, player.duration || to));
  controller.seek();
  void save();
}
export function muteTv() {
  controller?.muteOrUnmute();
}
/** The TV's text track ids (1..n, in the session's order) for a subtitle. */
function trackIds(index: number) {
  const id = playing ? playing.subtitles.indexOf(index) + 1 : 0;
  return index === -1 || !id ? [] : [id];
}
/** Show a subtitle of the session's on the TV, or none (-1). It counts as
 * chosen at once, so the watcher keeps the TV to it. */
export function subtitleOnTv(index: number) {
  const media = context?.getCurrentSession()?.getMediaSession();
  if (!media || !playing) return;
  const ids = trackIds(index);
  const before = playing.subtitle;
  playing.subtitle = ids.length ? index : -1;
  corrections = 0;
  publish();
  media.editTracksInfo(
    new window.chrome.cast.media.EditTracksInfoRequest(ids),
    () => {},
    () => {
      if (playing) playing.subtitle = before;
      publish();
    },
  );
}

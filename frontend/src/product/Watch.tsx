import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate, useParams } from "react-router-dom";
import {
  Airplay,
  ArrowLeft,
  Captions,
  Cast,
  Maximize,
  Minimize,
  Minus,
  Pause,
  Play,
  Plus,
  RotateCcw,
  RotateCw,
  SkipForward,
  Tv,
  Volume2,
  VolumeX,
} from "lucide-react";
import { api, patch, post, type Asset, type Effective, type Item } from "./api";
import { type Caption } from "./SubtitleRepair";
import { NATIVE_HLS, decodes } from "./decodes";
import {
  castBrowser,
  chooseScreen,
  chooseTv as castPicker,
  loadScreens,
  muteTv,
  playOnTv,
  seekTv,
  startCast,
  stopTv,
  subtitleOnTv,
  toggleTv,
  tvPlace,
  tvVideo,
  useCast,
  type TvPlayback,
} from "./googleCast";
import TvChoice from "./TvChoice";
import { openSecurely, secureElsewhere } from "./secure";
import { Logotype } from "./Brand";
import { Dropdown } from "./Dropdown";
import { ErrorNote, Loading, episodeCode, useResource } from "./ui";

type Playback = {
  id: string;
  /** direct: the file (or its browser-ready copy); copy: the video as it is,
   * cut into pieces with the sound converted; hls: converted for this browser. */
  mode: "direct" | "copy" | "hls";
  /** Which form plays: as mode, or h264 for the stored H.264 copy (played
   * directly or copied into a stream). The next form is asked for when this
   * one won't play. */
  form?: Form | "hls";
  url: string;
  position: number;
  duration: number;
  audio_index: number | null;
  subtitles: Caption[];
  /** Set by the player when one stream hands over to the next: keep playing
   * (or stay paused) at the place the last one reached. */
  resume?: boolean;
  /** Addresses a TV can fetch without this browser's sign-in. */
  cast: {
    url: string;
    stream: string | null;
    subtitles: { index: number; url: string }[];
  };
};
type RemotePlayback = EventTarget & {
  state: "connecting" | "connected" | "disconnected";
  watchAvailability(callback: (available: boolean) => void): Promise<number>;
  cancelWatchAvailability(id?: number): Promise<void>;
  prompt(): Promise<void>;
};
/** Safari's AirPlay and the standard Remote Playback API (Chrome's cast). */
type TvVideo = HTMLVideoElement & {
  remote?: RemotePlayback;
  webkitShowPlaybackTargetPicker?: () => void;
  webkitCurrentPlaybackTargetIsWireless?: boolean;
  webkitEnterFullscreen?: () => void;
};
/** What a playback session is asked for: a soundtrack, and the forms this
 * browser has failed to play (direct: the file; copy: the video as it is;
 * h264: the stored H.264 copy every browser plays). */
type Form = "direct" | "copy" | "h264";
type Choice = { audio?: number; avoid: Form[] };
type SessionState = { open: boolean; served: number; error: string | null };
/** A form a browser took and couldn't play is remembered for that video codec
 * on this browser for two weeks, so the next play goes straight to one that
 * works. */
const AVOID_DAYS = 14;
function avoided(codec: string): Form[] {
  try {
    const saved = JSON.parse(localStorage.getItem(`sparrow.avoid.${codec}`) || "null");
    if (saved && saved.until > Date.now() && Array.isArray(saved.forms)) return saved.forms;
  } catch {
    // Storage blocked or garbled: nothing remembered.
  }
  return [];
}
function avoid(codec: string, forms: Form[]) {
  try {
    localStorage.setItem(
      `sparrow.avoid.${codec}`,
      JSON.stringify({ forms, until: Date.now() + AVOID_DAYS * 86400000 }),
    );
  } catch {
    // Private browsing: remembered for this play only.
  }
}
// Page full screen keeps Sparrow's controls; an iPhone has none, and its own
// player (with AirPlay, sound and subtitle menus) takes the whole screen instead.
const PAGE_FULLSCREEN =
  typeof document !== "undefined" &&
  !!(document.fullscreenEnabled ||
    (document as Document & { webkitFullscreenEnabled?: boolean }).webkitFullscreenEnabled);
// Stalls: no new picture for this long while it should play. Before a stream's
// first picture the wait is shorter: a stream that never starts is a format
// this browser can't play, and the next one is tried.
const FIRST_PICTURE_MS = 12000;
const STALL_MS = 20000;
const AIRPLAY =
  typeof window !== "undefined" && "WebKitPlaybackTargetAvailabilityEvent" in window;
const absolute = (path: string) => new URL(path, window.location.href).href;
const languageNames = new Intl.DisplayNames(["en"], { type: "language" });
const stamp = (seconds: number) => {
  const total = Math.max(0, Math.floor(seconds || 0));
  const h = Math.floor(total / 3600),
    m = Math.floor((total % 3600) / 60),
    s = String(total % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
};
/** Show the chosen subtitles. Tracks are matched by element, not position:
 *  Safari also lists the text tracks inside the file, which shifts positions.
 *  On a TV the stream itself carries the one chosen track; show that. */
function showSubtitle(
  element: HTMLVideoElement | null,
  chosen: unknown,
  inStream = false,
) {
  if (!element) return;
  const own = new Set<TextTrack>();
  element.querySelectorAll("track").forEach((el) => {
    own.add(el.track);
    el.track.mode = el.dataset.index === String(chosen) ? "showing" : "disabled";
  });
  for (let i = 0; i < element.textTracks.length; i++) {
    const track = element.textTracks[i];
    if (own.has(track)) continue;
    const text = track.kind === "subtitles" || track.kind === "captions";
    track.mode = inStream && text && chosen !== -1 ? "showing" : "disabled";
  }
}

function trackLabel(
  track: { title?: string; language?: string },
  fallback: string,
) {
  if (track.title) return track.title;
  const code = track.language?.replace(/_/g, "-");
  if (!code || code === "und") return fallback;
  try {
    return languageNames.of(code) || fallback;
  } catch {
    return fallback;
  }
}
/** Watching takes the whole screen: no navigation, the picture edge to edge,
 * and the controls over it only while they are wanted. Track choices live in
 * a small panel; subtitle repair is on the title page. */
export default function Watch() {
  const { assetId } = useParams();
  const resource = useResource(
    () =>
      api<{ asset: Asset; title: string; preferences: Effective }>(
        `/assets/${assetId}`,
      ),
    [assetId],
  );
  const data = resource.data;
  useEffect(() => {
    if (data) document.title = `${data.title} · Sparrow`;
  }, [data?.title]);
  return (
    <main id="main-content" className="watch on-air">
      {data ? (
        <Player key={assetId} {...data} />
      ) : (
        <div className="watch-waiting">
          <ErrorNote error={resource.error} retry={resource.refresh} />
          {resource.loading && <Loading page label="Starting" />}
        </div>
      )}
    </main>
  );
}
function Player({
  asset,
  title,
  preferences,
}: {
  asset: Asset;
  title: string;
  preferences: Effective;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const active = useRef<Playback | null>(null);
  const sequence = useRef(0);
  const generation = useRef(0);
  const [session, setSession] = useState<Playback | null>(null);
  const codec = asset.facts.video_codec || "";
  // What the current stream was asked for; a change opens the next stream
  // while this one plays on, and hands over only once it's ready.
  const choice = useRef<Choice>({ avoid: avoided(codec) });
  // The last stream asked for, which Try again asks for again.
  const attempt = useRef<{ next: Choice; label: string }>({ next: choice.current, label: "" });
  const [audioWanted, setAudioWanted] = useState<number | undefined>(undefined);
  const [switching, setSwitching] = useState("");
  const switchingNow = useRef(false);
  const [error, setError] = useState("");
  // While an error shows, the watchdog waits for the viewer (Retry).
  const showingError = useRef(false);
  showingError.current = !!error;
  const [progressError, setProgressError] = useState("");
  const [busy, setBusy] = useState(true);
  const [subtitle, setSubtitle] = useState(-1);
  // The subtitles the viewer chose (undefined: none chosen yet, so their
  // preferences decide; null: off). Kept across streams by language, because
  // a soundtrack's prepared subtitles differ from another's.
  const wantedSubtitle = useRef<{ index: number; language: string; title?: string } | null | undefined>(undefined);
  // Asks again for the chosen subtitles after a failed load (a track still
  // being read from the file answers "retry shortly"), per stream and track.
  const [subtitleRetry, setSubtitleRetry] = useState({ for: "", tries: 0 });
  const retryFor = `${session?.id ?? ""}:${subtitle}`;
  const subtitleTries = subtitleRetry.for === retryFor ? subtitleRetry.tries : 0;
  const [waiting, setWaiting] = useState(false);
  // Whether the viewer wants it playing; a stall is only a stall while they do.
  const intent = useRef<"play" | "pause">("play");
  // Set while this player itself swaps the stream, so its pause isn't theirs.
  const swapping = useRef(false);
  const progress = useRef({ at: 0, time: -1, started: false });
  const recovering = useRef(false);
  const reloaded = useRef(0);
  const screen = useRef<HTMLDivElement>(null);
  const [playing, setPlaying] = useState(false);
  const [time, setTime] = useState(0);
  const [length, setLength] = useState(asset.facts.duration || 0);
  const [muted, setMuted] = useState(false);
  const [full, setFull] = useState(false);
  const [panel, setPanel] = useState(false);
  // Whether a TV is in reach, and whether this video is playing on one.
  const [tvs, setTvs] = useState(false);
  const [tv, setTv] = useState<"off" | "connecting" | "on">("off");
  const tvState = useRef(tv);
  const applied = useRef("");
  // Google Cast (Chrome on the secure address): the TV fetches and plays the
  // video itself, and these controls drive it (see googleCast.ts).
  const cast = useCast();
  const onCast = cast.state === "on" && cast.media?.asset === asset.id;
  const castMedia = onCast ? cast.media : null;
  // The TV's name while a stream is made ready for it.
  const [sending, setSending] = useState("");
  const sendingNow = useRef(false);
  // While the TV plays, this page saves nothing of its own.
  const castOn = useRef(false);
  castOn.current = onCast || !!sending;
  // At the server's own address Chrome can't cast: offer the secure one.
  const secureTv =
    !cast.ready && !window.isSecureContext && castBrowser() && !!secureElsewhere();
  const [offerSecure, setOfferSecure] = useState(false);
  // Arrived from that offer (?tv): choose the TV rather than play here.
  const location = useLocation();
  const [wantsTv, setWantsTv] = useState(() =>
    new URLSearchParams(location.search).has("tv"),
  );
  const wantsTvRef = useRef(wantsTv);
  // Connected already: the first stream waits here, paused, for the TV.
  const tvFirst = useRef(false);
  tvFirst.current = wantsTvRef.current || cast.state === "on";
  const tvShown: "off" | "connecting" | "on" = onCast
    ? "on"
    : sending || cast.state === "connecting"
      ? "connecting"
      : tv;
  tvState.current = tvShown;
  // The top bar's Play on TV button: a TV to play on, or one playing.
  const tvButton =
    tvs || tvShown !== "off" || secureTv || (cast.ready && !!cast.devices) || !!cast.screens.length;
  // With TVs of the person's own (Sparrow's TV app), the button opens a list.
  const [choosing, setChoosing] = useState(false);
  // On the TV, the clock, play state and sound are the TV's.
  const now = castMedia ? castMedia.time : time;
  const isPlaying = castMedia ? !castMedia.paused : playing;
  const total = castMedia?.duration || length;
  const isMuted = castMedia ? castMedia.muted : muted;
  // The controls and title show while the pointer moves, while paused and
  // while the panel is open; otherwise they fade after a moment.
  const [chrome, setChrome] = useState(true);
  const hideTimer = useRef(0);
  const wake = useCallback(() => {
    setChrome(true);
    clearTimeout(hideTimer.current);
    hideTimer.current = window.setTimeout(() => setChrome(false), 2800);
  }, []);
  useEffect(() => () => clearTimeout(hideTimer.current), []);
  const [ended, setEnded] = useState(false);
  // A series' next playable episode, offered when this one ends.
  const siblings = useResource(
    async () => (asset.episode ? api<Item>(`/items/${asset.item_id}`) : null),
    [asset.item_id],
  );
  const order = (a: Pick<Asset, "season" | "episode">) =>
    (a.season ?? 1) * 10000 + (a.episode || 0);
  const upNext = siblings.data?.assets
    .filter((a) => a.state === "ready" && a.episode && order(a) > order(asset))
    .sort((a, b) => order(a) - order(b))[0];
  const shown =
    chrome || !isPlaying || panel || busy || !!switching || tvShown !== "off";
  const navigate = useNavigate();
  const back = () =>
    (window.history.state?.idx ?? 0) > 0
      ? navigate(-1)
      : navigate(`/items/${asset.item_id}`);
  async function nudge(track: Caption, seconds: number) {
    if (!track.id) return;
    const value = Math.round(seconds * 4) / 4;
    try {
      await patch(`/subtitles/tracks/${track.id}/offset`, { seconds: value });
      setSession((current) =>
        current
          ? {
              ...current,
              subtitles: current.subtitles.map((t) =>
                t.id === track.id
                  ? {
                      ...t,
                      offset: value,
                      url: t.url.split("?")[0] + "?offset=" + value,
                    }
                  : t,
              ),
            }
          : current,
      );
    } catch (e) {
      setError((e as Error).message);
    }
  }
  useEffect(() => {
    const change = () => setFull(document.fullscreenElement === screen.current);
    document.addEventListener("fullscreenchange", change);
    const element = video.current;
    const begin = () => setFull(true);
    const end = () => setFull(false);
    // An iPhone's own full-screen player.
    element?.addEventListener("webkitbeginfullscreen", begin);
    element?.addEventListener("webkitendfullscreen", end);
    return () => {
      document.removeEventListener("fullscreenchange", change);
      element?.removeEventListener("webkitbeginfullscreen", begin);
      element?.removeEventListener("webkitendfullscreen", end);
    };
  }, []);
  useEffect(() => {
    if (video.current) video.current.muted = muted;
  }, [muted, session?.id]);
  function play(element: HTMLVideoElement) {
    intent.current = "play";
    progress.current.at = performance.now();
    void element.play().catch((e: Error) => {
      // A browser that won't start without a tap waits for one.
      if (e.name === "NotAllowedError") intent.current = "pause";
    });
  }
  function toggle() {
    if (onCast) return toggleTv();
    const element = video.current;
    if (!element) return;
    if (element.paused) play(element);
    else {
      intent.current = "pause";
      element.pause();
    }
  }
  function seek(to: number) {
    if (onCast) return seekTv(to);
    const element = video.current;
    if (!element) return;
    element.currentTime = Math.max(0, Math.min(to, element.duration || to));
    progress.current.at = performance.now();
    setTime(element.currentTime);
  }
  function mute() {
    if (onCast) muteTv();
    else setMuted(!muted);
  }
  function fullscreen() {
    const element = video.current as TvVideo | null;
    if (document.fullscreenElement) {
      void document.exitFullscreen().catch(() => {});
      return;
    }
    const own = () => {
      try {
        element?.webkitEnterFullscreen?.();
      } catch {
        // Not loaded yet: the next tap works.
      }
    };
    if (PAGE_FULLSCREEN && screen.current?.requestFullscreen)
      void screen.current.requestFullscreen().catch(own);
    else own();
  }
  const position = useRef<number | undefined>(undefined);
  const save = async (
    target: Playback | null = active.current,
    ended = false,
    keepalive = false,
  ) => {
    const element = video.current;
    if (!target || !element || element.readyState < 1 || castOn.current) return;
    position.current = element.currentTime;
    try {
      await api(`/playback/${target.id}/progress`, {
        method: "PUT",
        keepalive,
        body: JSON.stringify({
          position: element.currentTime,
          sequence: ++sequence.current,
          ended,
        }),
      });
      setProgressError("");
    } catch (e) {
      // A stream that was handed over no longer owns the place: not an error.
      if (target === active.current)
        setProgressError(`Couldn’t save your place. ${(e as Error).message}`);
    }
  };
  const close = (target: Playback) =>
    api(`/playback/${target.id}`, { method: "DELETE", keepalive: true }).catch(() => {});
  function chooseSubtitles(next: Playback) {
    const wanted = wantedSubtitle.current;
    if (wanted === null) return setSubtitle(-1);
    if (wanted) {
      const same =
        next.subtitles.find((t) => t.index === wanted.index && t.language === wanted.language) ??
        next.subtitles.find(
          (t) => t.language === wanted.language && (t.title || "") === (wanted.title || ""),
        ) ??
        next.subtitles.find((t) => t.language === wanted.language);
      return setSubtitle(same?.index ?? -1);
    }
    const prefs = preferences.values;
    const preferred = next.subtitles.find(
      (t) =>
        prefs.subtitle_languages.includes(t.language) ||
        prefs.subtitle_languages.some((l) => t.language.startsWith(l)),
    );
    setSubtitle(
      prefs.subtitle_mode === "off"
        ? -1
        : (preferred?.index ??
            (prefs.subtitle_mode === "always" ? (next.subtitles[0]?.index ?? -1) : -1)),
    );
  }
  /** Open a stream for this choice. With one already playing, it plays on
   * while the next is made ready (the piece where it starts, prepared on the
   * computer holding the file); only then does the picture hand over, at the
   * place it has reached. A next stream that can't be made leaves the current
   * one playing and says why. */
  async function open(next: Choice, label = "", at?: number, resume?: boolean) {
    const current = ++generation.current;
    attempt.current = { next, label };
    const element = video.current;
    const previous = active.current;
    if (previous) {
      // No label: the same stream started again (after a stall or expiry).
      setSwitching(label || "again");
      switchingNow.current = true;
    } else setBusy(true);
    setError("");
    let created: Playback | null = null;
    try {
      const here =
        at ?? (element && element.readyState >= 1 && previous ? element.currentTime : position.current);
      created = await post<Playback>("/playback", {
        asset_id: asset.id,
        audio_index: next.audio,
        position: here,
        avoid: next.avoid,
        supported_video: decodes(element),
      });
      if (created.mode !== "direct") await post(`/playback/${created.id}/prepare`);
      if (current !== generation.current) {
        void close(created);
        return;
      }
      choice.current = next;
      let started: Playback = created;
      if (!previous && tvFirst.current) {
        started = { ...created, resume: false };
        intent.current = "pause";
      }
      if (previous) {
        const place =
          at ?? (element && element.readyState >= 1 ? element.currentTime : created.position);
        started = { ...created, position: place, resume: resume ?? intent.current === "play" };
        void save(previous, false, true).finally(() => close(previous));
      }
      active.current = started;
      sequence.current = 0;
      progress.current = { at: performance.now(), time: -1, started: false };
      setSession(started);
      chooseSubtitles(started);
    } catch (e) {
      if (created) void close(created);
      if (current !== generation.current) return;
      const message = (e as Error).message;
      setError(previous && label ? `Couldn’t switch to ${label}. ${message}` : message);
    } finally {
      if (current === generation.current) {
        setBusy(false);
        setSwitching("");
        setAudioWanted(undefined);
        switchingNow.current = false;
      }
    }
  }
  useEffect(() => {
    void open(choice.current);
    return () => {
      ++generation.current;
      const previous = active.current;
      active.current = null;
      if (previous) void save(previous, false, true).finally(() => close(previous));
    };
  }, []);
  /** A stream that stopped: ask the server what it knows, then start again,
   * try the next form, or say what's wrong. Never an endless spinner. */
  async function stalled(reason: "stall" | "error") {
    const current = active.current;
    if (!current || recovering.current || switchingNow.current) return;
    recovering.current = true;
    try {
      const started = progress.current.started;
      let state: SessionState | null = null;
      try {
        state = await api<SessionState>(`/playback/${current.id}/status`);
      } catch {
        state = null;
      }
      if (current !== active.current) return;
      const form = current.form ?? current.mode;
      const safer = (remember: boolean) => {
        if (form === "hls") {
          setError(
            state?.error ||
              "This video stopped and won’t start again here. Check the computer holding it is on, then try again.",
          );
          return;
        }
        const forms = [...new Set<Form>([...choice.current.avoid, form])];
        if (remember) avoid(codec, forms);
        return open({ ...choice.current, avoid: forms }, "a format this device plays");
      };
      // Ended (expired, or this device was signed out and in): start afresh.
      if (!state || !state.open) return await open(choice.current, "");
      if (state.error) {
        // A copied stream the computer can't make may still convert.
        if (current.mode === "copy") return await safer(false);
        setError(state.error);
        return;
      }
      const now = performance.now();
      if (started && reason === "stall") {
        // A stream that was playing: start it again here once; a second stop
        // within a minute tries the next form.
        if (now - reloaded.current > 60000) {
          reloaded.current = now;
          return await open(choice.current, "");
        }
        return await safer(false);
      }
      // Given to this browser and never shown: it can't play this form.
      if (state.served > 0) return await safer(true);
      if (now - reloaded.current > 60000) {
        reloaded.current = now;
        return await open(choice.current, "");
      }
      return await safer(false);
    } finally {
      recovering.current = false;
      progress.current.at = performance.now();
    }
  }
  useEffect(() => {
    if (!session) return;
    const timer = window.setInterval(() => {
      const element = video.current;
      if (!element) return;
      const now = performance.now();
      const watched = progress.current;
      if (
        document.visibilityState === "hidden" ||
        intent.current !== "play" ||
        switchingNow.current ||
        recovering.current ||
        showingError.current ||
        element.ended ||
        tvState.current !== "off"
      ) {
        watched.at = now;
        return;
      }
      if (element.currentTime !== watched.time && !element.seeking && element.readyState >= 3) {
        if (watched.time >= 0) watched.started = true;
        watched.time = element.currentTime;
        watched.at = now;
        return;
      }
      if (now - watched.at > (watched.started ? STALL_MS : FIRST_PICTURE_MS))
        void stalled("stall");
    }, 1000);
    return () => clearInterval(timer);
  }, [session?.id]);
  useEffect(() => {
    const element = video.current;
    if (!element || !session) return;
    let disposed = false,
      destroy = () => {};
    const metadata = () => {
      swapping.current = false;
      // hls.js starts at the place itself; seeking again made it fetch the
      // first piece a second time.
      if (Math.abs(element.currentTime - session.position) > 1)
        element.currentTime = session.position;
      if (session.resume !== false) play(element);
    };
    // A browser that plays the address itself gets it from the source effect
    // below, so a TV can take it over; others convert through hls.js.
    if (session.mode !== "direct" && !NATIVE_HLS) {
      element.addEventListener("loadedmetadata", metadata);
      void import("hls.js")
        .then(({ default: Hls }) => {
          if (disposed) return;
          if (!Hls.isSupported()) {
            setError(
              "This browser can’t play this stream. Try Chrome, Firefox, Edge or Safari.",
            );
            return;
          }
          const hls = new Hls({
            maxBufferLength: 24,
            maxMaxBufferLength: 48,
            startPosition: session.position,
            fragLoadingMaxRetry: 3,
          });
          destroy = () => hls.destroy();
          hls.on(Hls.Events.ERROR, (_, data) => {
            if (data.fatal && !disposed) void stalled("error");
          });
          hls.loadSource(session.url);
          hls.attachMedia(element);
        })
        .catch(() => setError("The player didn’t load. Refresh the page."));
    }
    const timer = window.setInterval(() => {
      if (!element.paused) void save();
    }, 5000);
    const hidden = () => {
      if (document.visibilityState === "hidden") void save(active.current, false, true);
      else progress.current.at = performance.now();
    };
    document.addEventListener("visibilitychange", hidden);
    return () => {
      disposed = true;
      swapping.current = true;
      destroy();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", hidden);
      element.removeEventListener("loadedmetadata", metadata);
      element.removeAttribute("src");
      element.load();
      applied.current = "";
    };
  }, [session?.id]);
  // What the video element plays. On a TV with subtitles chosen, the stream
  // that carries them: a TV shows only what the stream itself contains.
  const stream = session?.cast.stream;
  const tvSubtitles = tv === "on" && subtitle !== -1 && !!stream && NATIVE_HLS;
  const source =
    session && (session.mode === "direct" || NATIVE_HLS)
      ? tvSubtitles
        ? `${stream}?subtitle=${subtitle}`
        : session.cast.url
      : null;
  useEffect(() => {
    const element = video.current;
    if (!element || !session || !source || applied.current === source) return;
    // A switch keeps the place and whether it was playing.
    const first = !applied.current;
    const at = first ? session.position : element.currentTime;
    const resume = first ? session.resume !== false : !element.paused;
    applied.current = source;
    swapping.current = true;
    const resumed = () => {
      swapping.current = false;
      setError("");
      // A seek to where it already is makes some players fetch the first
      // piece again.
      if (Math.abs(element.currentTime - at) > 0.5) element.currentTime = at;
      if (resume) play(element);
    };
    element.addEventListener("loadedmetadata", resumed, { once: true });
    element.src = absolute(
      source === session.cast.url ? source : `${source}&start=${at.toFixed(1)}`,
    );
    return () => element.removeEventListener("loadedmetadata", resumed);
  }, [session?.id, source]);
  // AirPlay (Safari) or the browser's cast: is a TV in reach, are we on it?
  useEffect(() => {
    const element = video.current as TvVideo | null;
    if (!element) return;
    if (AIRPLAY) {
      const reach = (event: Event) =>
        setTvs(
          (event as Event & { availability?: string }).availability ===
            "available",
        );
      const wireless = () =>
        setTv(element.webkitCurrentPlaybackTargetIsWireless ? "on" : "off");
      element.addEventListener("webkitplaybacktargetavailabilitychanged", reach);
      element.addEventListener("webkitcurrentplaybacktargetiswirelesschanged", wireless);
      return () => {
        element.removeEventListener("webkitplaybacktargetavailabilitychanged", reach);
        element.removeEventListener(
          "webkitcurrentplaybacktargetiswirelesschanged",
          wireless,
        );
      };
    }
    const remote = element.remote;
    if (!remote) return;
    const update = () =>
      setTv(
        remote.state === "connected"
          ? "on"
          : remote.state === "connecting"
            ? "connecting"
            : "off",
      );
    const names = ["connecting", "connect", "disconnect"];
    names.forEach((name) => remote.addEventListener(name, update));
    return () => names.forEach((name) => remote.removeEventListener(name, update));
  }, []);
  useEffect(() => {
    const element = video.current as TvVideo | null;
    const remote = element?.remote;
    if (AIRPLAY || !remote) return;
    if (cast.ready) {
      // Google Cast plays on the TV; Chrome needn't offer the page's video too.
      element.disableRemotePlayback = true;
      setTvs(false);
      return;
    }
    // A converted stream played through hls.js can't be handed to a TV.
    let live = true,
      id: number | undefined;
    remote
      .watchAvailability((available) => live && setTvs(available))
      .then((n) => (id = n))
      .catch(() => live && setTvs(false));
    return () => {
      live = false;
      if (id !== undefined)
        void remote.cancelWatchAvailability(id).catch(() => {});
    };
  }, [source, cast.ready]);
  /** The other way to a TV in this browser, if any: Google Cast, AirPlay or
   * the browser's own cast. */
  const otherTv: { name: string; airplay: boolean } | null =
    cast.ready || secureTv
      ? { name: "Chromecast", airplay: false }
      : AIRPLAY && tvs
        ? { name: "AirPlay", airplay: true }
        : tvs
          ? { name: "Other TVs", airplay: false }
          : null;
  function otherTvs() {
    setChoosing(false);
    if (cast.ready) {
      // Chrome's list of TVs; once one connects, the video goes to it.
      void castPicker().catch(() => {});
      return;
    }
    if (secureTv) return setOfferSecure(true);
    const element = video.current as TvVideo | null;
    if (AIRPLAY) element?.webkitShowPlaybackTargetPicker?.();
    else void element?.remote?.prompt().catch(() => {});
  }
  function chooseTv() {
    if (cast.screens.length) {
      void loadScreens();
      return setChoosing((open) => !open);
    }
    otherTvs();
  }
  useEffect(() => {
    void loadScreens();
    void startCast().then((ready) => {
      if (!ready && wantsTvRef.current) {
        wantsTvRef.current = false;
        setWantsTv(false);
      }
    });
    // ?tv is spent once read; a reload plays here.
    if (wantsTv) navigate(location.pathname, { replace: true });
  }, []);
  /** The subtitle chosen here, among a TV session's own. */
  /** A subtitle chosen (an index of the session's, or -1 for none), here and
   * on the TV, and kept by language for the next episode. */
  function pickSubtitle(index: number) {
    const track = session?.subtitles.find((t) => t.index === index);
    wantedSubtitle.current = track
      ? { index: track.index, language: track.language, title: track.title }
      : null;
    setSubtitle(track ? track.index : -1);
  }
  function subtitleFor(offered: { index: number; language: string }[]) {
    if (subtitle === -1) return -1;
    const chosen = session?.subtitles.find((t) => t.index === subtitle);
    const same =
      offered.find((t) => t.index === subtitle && t.language === chosen?.language) ??
      offered.find((t) => t.language === chosen?.language);
    return same?.index ?? -1;
  }
  const tvOffer = useRef<{ index: number; language: string }[]>([]);
  // The forms the TV was last asked not to play (the converted stream plays anywhere).
  const tvAvoid = useRef<Form[]>([]);
  /** Play on the connected TV, from this screen's place (or the one given):
   * a playback session of its own, in the form every Chromecast plays. A TV
   * that refuses one form gets the converted stream. */
  async function sendToTv(
    options: { at?: number; audio?: number; avoid?: Form[]; autoplay?: boolean } = {},
  ): Promise<void> {
    if (sendingNow.current) return;
    sendingNow.current = true;
    const element = video.current;
    const at =
      options.at ??
      (element && element.readyState >= 1 ? element.currentTime : (active.current?.position ?? position.current));
    const autoplay = options.autoplay ?? (wantsTvRef.current || intent.current === "play");
    wantsTvRef.current = false;
    setWantsTv(false);
    if (element && !element.paused) {
      intent.current = "pause";
      element.pause();
    }
    await save();
    castOn.current = true;
    const device = cast.device || "your TV";
    setSending(device);
    setError("");
    const avoid = options.avoid ?? [];
    let created: (TvPlayback & { mode: string }) | null = null;
    let retry = false;
    try {
      created = await post<TvPlayback & { mode: string }>("/playback", {
        asset_id: asset.id,
        audio_index: options.audio ?? choice.current.audio ?? active.current?.audio_index ?? undefined,
        position: at,
        avoid,
        // What the TV plays as it is: every Chromecast H.264; a Sparrow TV says.
        supported_video: tvVideo(),
      });
      if (created.mode !== "direct") await post(`/playback/${created.id}/prepare`);
      // Before it plays: the subtitle chosen here is found among these.
      tvOffer.current = created.subtitles;
      await playOnTv(created, {
        asset: asset.id,
        title,
        episode: asset.episode
          ? { series: title, season: asset.season, episode: asset.episode, name: episodeCode(asset) }
          : undefined,
        subtitle: subtitleFor(created.subtitles),
        autoplay,
      });
      tvAvoid.current = avoid;
    } catch (e) {
      if (created) void api(`/playback/${created.id}`, { method: "DELETE" }).catch(() => {});
      retry = (e as Error).name === "TvRefused" && avoid.length < 3;
      if (!retry) setError(`Couldn’t play on ${device}. ${(e as Error).message}`);
    } finally {
      sendingNow.current = false;
      if (!retry) setSending("");
    }
    if (retry) return sendToTv({ ...options, at, avoid: ["direct", "copy", "h264"], autoplay });
  }
  // A TV connected (the button, or Chrome's own Cast menu): play this there,
  // once per connection, unless it already plays this.
  const sentFor = useRef(-1);
  useEffect(() => {
    if (cast.state !== "on" || !session || sentFor.current === cast.connection) return;
    sentFor.current = cast.connection;
    if (cast.media?.asset === asset.id && !cast.media.ended) {
      intent.current = "pause";
      video.current?.pause();
      // Back from the mini player (or a reload): the TV's soundtrack and
      // subtitle are this page's choice, for anything sent next or Play here.
      if (cast.media.audio != null) choice.current = { ...choice.current, audio: cast.media.audio };
      pickSubtitle(cast.media.subtitle);
      return;
    }
    void sendToTv();
  }, [cast.state, cast.connection, !!session]);
  // The TV stopped playing it partway: the converted stream, else say so.
  const retriedTv = useRef("");
  useEffect(() => {
    if (!castMedia?.failed || retriedTv.current === castMedia.session) return;
    retriedTv.current = castMedia.session;
    if (tvAvoid.current.length < 3)
      void sendToTv({ at: castMedia.time, avoid: ["direct", "copy", "h264"], autoplay: true });
    else setError(`${cast.device || "Your TV"} stopped playing this. Try again, or play it here.`);
  }, [castMedia?.failed]);
  useEffect(() => {
    if (castMedia?.ended) setEnded(true);
  }, [castMedia?.ended]);
  // A subtitle chosen here shows on the TV.
  useEffect(() => {
    if (!onCast) return;
    const target = tvOffer.current.length ? subtitleFor(tvOffer.current) : subtitle;
    if (target !== castMedia?.subtitle) subtitleOnTv(target);
  }, [subtitle, onCast]);
  // One changed on the TV itself (its own Captions button) is chosen here too,
  // so it isn't sent back.
  useEffect(() => {
    if (!onCast || !castMedia) return;
    const shown = castMedia.subtitle;
    const here = tvOffer.current.length ? subtitleFor(tvOffer.current) : subtitle;
    if (shown === here) return;
    if (shown === -1) return pickSubtitle(-1);
    const offered = tvOffer.current.find((t) => t.index === shown);
    const same =
      session?.subtitles.find(
        (t) => t.index === shown && (!offered || t.language === offered.language),
      ) ?? (offered && session?.subtitles.find((t) => t.language === offered.language));
    if (same) pickSubtitle(same.index);
  }, [castMedia?.subtitle, onCast]);
  // Back from the TV (Play here, or it went): carry on here from its place.
  const wasOnCast = useRef(false);
  const playHereNext = useRef(false);
  useEffect(() => {
    if (onCast) {
      wasOnCast.current = true;
      return;
    }
    if (!wasOnCast.current || cast.state === "on") return;
    wasOnCast.current = false;
    const resume = playHereNext.current;
    playHereNext.current = false;
    if (!ended) void open(choice.current, "this screen", tvPlace(), resume);
  }, [onCast, cast.state]);
  function playHere() {
    playHereNext.current = true;
    stopTv();
  }
  /** At the server's own address: move to the secure one, signed in, and
   * choose the TV there. */
  async function goSecure() {
    const element = video.current;
    if (element && !element.paused) {
      intent.current = "pause";
      element.pause();
    }
    await save();
    await openSecurely(`/watch/${asset.id}?tv=1`);
  }
  useEffect(() => {
    const element = video.current;
    const apply = () => showSubtitle(element, subtitle, tvSubtitles);
    apply();
    // Safari picks tracks again when one loads or appears; choose again then.
    const tracks = element ? [...element.querySelectorAll("track")] : [];
    tracks.forEach((t) => t.addEventListener("load", apply));
    element?.textTracks.addEventListener("addtrack", apply);
    // The chosen track didn't load (still being read out of the file, or the
    // computer was busy): ask again a little later, a few times.
    let timer = 0;
    const failed = (event: Event) => {
      const el = event.currentTarget as HTMLTrackElement;
      if (el.dataset.index !== String(subtitle) || subtitleTries >= 6) return;
      window.clearTimeout(timer);
      timer = window.setTimeout(
        () => setSubtitleRetry({ for: retryFor, tries: subtitleTries + 1 }),
        5000,
      );
    };
    tracks.forEach((t) => t.addEventListener("error", failed));
    return () => {
      window.clearTimeout(timer);
      tracks.forEach((t) => {
        t.removeEventListener("load", apply);
        t.removeEventListener("error", failed);
      });
      element?.textTracks.removeEventListener("addtrack", apply);
    };
  }, [subtitle, session, tvSubtitles, subtitleTries, retryFor]);
  const selected = session?.subtitles.find((t) => t.index === subtitle);
  return (
    <div
      className={`theatre ${shown ? "chrome" : ""} ${playing ? "playing" : ""}`}
      ref={screen}
      onPointerMove={(event) => event.pointerType === "mouse" && wake()}
      onKeyDown={(event) => {
        wake();
        const target = event.target as HTMLElement;
        const key = event.key.toLowerCase();
        if (key === "escape" && panel) {
          event.preventDefault();
          setPanel(false);
          return;
        }
        if (target.matches("input, select, summary")) return;
        if ((key === " " || key === "enter") && target.closest("button"))
          return;
        const actions: Record<string, () => void> = {
          " ": toggle,
          k: toggle,
          arrowleft: () => seek(now - 10),
          arrowright: () => seek(now + 30),
          m: mute,
          f: fullscreen,
          c: () => setPanel(!panel),
        };
        if (!actions[key]) return;
        event.preventDefault();
        actions[key]();
      }}
    >
      <video
        ref={video}
        x-webkit-airplay="allow"
        playsInline
        tabIndex={-1}
        onPointerUp={(event) => {
          // A tap shows or hides the controls; a click plays or pauses.
          if (event.pointerType === "mouse") {
            toggle();
            wake();
          } else if (shown && playing) setChrome(false);
          else wake();
          if (panel) setPanel(false);
        }}
        onPlay={() => {
          // Also the native player's own play (an iPhone's full screen).
          intent.current = "play";
          setPlaying(true);
          setEnded(false);
          wake();
        }}
        onTimeUpdate={(e) => setTime(e.currentTarget.currentTime)}
        onDurationChange={(e) =>
          Number.isFinite(e.currentTarget.duration) &&
          setLength(e.currentTarget.duration)
        }
        preload="metadata"
        aria-label={`Watch ${title}`}
        onPause={(e) => {
          // The viewer's pause, or the native player's: not this player's swap.
          if (!swapping.current && !e.currentTarget.ended) intent.current = "pause";
          setPlaying(false);
          void save();
        }}
        onEnded={() => {
          intent.current = "pause";
          setEnded(true);
          void save(active.current, true);
        }}
        onWaiting={() => setWaiting(true)}
        onSeeking={() => (progress.current.at = performance.now())}
        onCanPlay={() => setWaiting(false)}
        onPlaying={() => setWaiting(false)}
        onError={(e) => {
          // Clearing the address for a swap reports an error too; ignore it.
          if (session && !busy && !swapping.current && e.currentTarget.currentSrc)
            void stalled("error");
        }}
      >
        {!tvSubtitles &&
          session?.subtitles.map((t) => {
            // Only the chosen track loads (the rest stay disabled), and a
            // retry mounts it afresh so the browser asks again.
            const tries = t.index === subtitle ? subtitleTries : 0;
            return (
              <track
                key={`${session.id}-${t.index}-${t.url}-${tries}`}
                kind="subtitles"
                src={tries ? `${t.url}${t.url.includes("?") ? "&" : "?"}try=${tries}` : t.url}
                srcLang={t.language || "und"}
                label={trackLabel(t, "Subtitles")}
                data-index={t.index}
                default={t.index === subtitle}
              />
            );
          })}
      </video>
      {tvShown !== "off" && (
        <div className="screen-status on-tv" role="status">
          <Tv size={40} strokeWidth={1.75} aria-hidden="true" />
          <p>
            {castMedia?.waiting === "away"
              ? `Waiting for ${cast.device} to open Sparrow`
              : castMedia?.waiting === "starting"
                ? `Starting on ${cast.device}`
                : tvShown === "on"
                  ? `Playing on ${onCast ? cast.device : "your TV"}`
                  : `Connecting to ${sending || cast.device || "your TV"}`}
          </p>
          {onCast && !!session?.subtitles.length && (
            // On the TV, in reach: what this screen chose shows there.
            <Dropdown
              variant="bar"
              className="tv-subtitles"
              icon={<Captions size={20} strokeWidth={2.25} aria-hidden="true" />}
              label="Subtitles"
              title="Subtitles on the TV"
              value={String(subtitle)}
              options={[
                { value: "-1", label: "Off" },
                ...session.subtitles.map((t) => ({
                  value: String(t.index),
                  label: trackLabel(t, "Subtitles"),
                })),
              ]}
              onChange={(value) => pickSubtitle(Number(value))}
            />
          )}
          {onCast && (
            <button className="btn on-screen" onClick={playHere}>
              Play here instead
            </button>
          )}
        </div>
      )}
      {wantsTv && cast.ready && tvShown === "off" && (
        <div className="tv-prompt">
          <button className="btn primary" onClick={chooseTv}>
            <Cast size={20} strokeWidth={2.25} aria-hidden="true" />
            Choose your TV
          </button>
          <button
            className="link"
            onClick={() => {
              wantsTvRef.current = false;
              setWantsTv(false);
              if (video.current) play(video.current);
            }}
          >
            Play here instead
          </button>
        </div>
      )}
      {choosing && (
        <TvChoice
          screens={cast.screens}
          current={cast.via === "sparrow" && tvShown !== "off" ? cast.device : ""}
          other={otherTv}
          onScreen={(target) => {
            setChoosing(false);
            chooseScreen(target);
          }}
          onOther={otherTvs}
          onConnect={() => {
            setChoosing(false);
            navigate(`/tv?back=${encodeURIComponent(location.pathname)}`);
          }}
          onClose={() => setChoosing(false)}
        />
      )}
      {offerSecure && (
        <div className="theatre-offer" role="dialog" aria-labelledby="tv-offer-title">
          <h2 id="tv-offer-title">Play on your TV</h2>
          <p>
            Chrome sends video to a TV only from Sparrow’s secure address. You
            stay signed in, and it carries on from here.
          </p>
          <div className="offer-actions">
            <button className="btn primary" autoFocus onClick={() => void goSecure()}>
              Open the secure address
            </button>
            <button className="btn quiet" onClick={() => setOfferSecure(false)}>
              Not now
            </button>
          </div>
        </div>
      )}
      {(busy || waiting) && !switching && tvShown === "off" && (
        <div className="screen-status">
          <Loading label={busy ? "Starting" : "Buffering"} />
        </div>
      )}
      {switching && (
        <p className="switching" role="status">
          {switching === "again" ? "Starting again…" : `Switching to ${switching}…`}
        </p>
      )}
      <header className="theatre-top">
        <button className="control" aria-label="Back to title" onClick={back}>
          <ArrowLeft size={22} strokeWidth={2.5} />
        </button>
        <h1>
          {title}
          {asset.episode ? (
            <span className="num"> {episodeCode(asset)}</span>
          ) : null}
        </h1>
        {tvButton && (
          <button
            className={`tv-button${tvShown === "on" ? " on-tv" : ""}`}
            aria-label={
              tvShown === "on" ? "On your TV. Choose where to play" : undefined
            }
            aria-haspopup={secureTv || cast.screens.length ? "dialog" : undefined}
            aria-expanded={cast.screens.length ? choosing : undefined}
            onClick={chooseTv}
          >
            {AIRPLAY ? (
              <Airplay size={20} strokeWidth={2.25} aria-hidden="true" />
            ) : (
              <Cast size={20} strokeWidth={2.25} aria-hidden="true" />
            )}
            {tvShown === "on" ? "On your TV" : "Play on TV"}
          </button>
        )}
        {/* Sparrow's mark, where the TV button doesn't stand. */}
        {!tvButton && <Logotype className="theatre-mark" />}
      </header>
      {ended && upNext && (
        <div className="up-next">
          <span className="up-next-label">Up next</span>
          <button
            className="up-next-play"
            autoFocus
            onClick={() => navigate(`/watch/${upNext.id}`, { replace: true })}
          >
            <SkipForward size={20} strokeWidth={2.25} aria-hidden="true" />
            Play {episodeCode(upNext)}
          </button>
        </div>
      )}
      {(error || progressError) && (
        <div className="theatre-errors">
          <ErrorNote
            error={error}
            retry={() => void open(attempt.current.next, attempt.current.label)}
          />
          <ErrorNote error={progressError} retry={() => void save()} />
        </div>
      )}
      {panel && session && (
        <div
          className="theatre-panel"
          role="dialog"
          aria-label="Audio and subtitles"
        >
          <fieldset className="track-choices">
            <legend>Audio</legend>
            {asset.facts.audio_tracks.map((t) => (
              <label className="track-choice" key={t.index}>
                <input
                  type="radio"
                  name="audio"
                  checked={
                    (audioWanted ?? (castMedia ? castMedia.audio : session.audio_index)) === t.index
                  }
                  onChange={() => {
                    if (castMedia) {
                      // The TV plays on until the other soundtrack's stream is ready.
                      choice.current = { ...choice.current, audio: t.index };
                      setAudioWanted(t.index);
                      void sendToTv({
                        at: castMedia.time,
                        audio: t.index,
                        avoid: tvAvoid.current,
                        autoplay: !castMedia.paused,
                      }).finally(() => setAudioWanted(undefined));
                      return;
                    }
                    // The current soundtrack plays on until the new one is ready.
                    setAudioWanted(t.index);
                    void open(
                      { ...choice.current, audio: t.index },
                      trackLabel(t, "the other soundtrack"),
                    );
                  }}
                />
                <span>{trackLabel(t, "Audio track")}</span>
              </label>
            ))}
            {!asset.facts.audio_tracks.length && (
              <p className="meta">No audio track</p>
            )}
          </fieldset>
          <fieldset className="track-choices">
            <legend>Subtitles</legend>
            <label className="track-choice">
              <input
                type="radio"
                name="subtitles"
                checked={subtitle === -1}
                onChange={() => pickSubtitle(-1)}
              />
              <span>Off</span>
            </label>
            {session.subtitles.map((t) => (
              <label className="track-choice" key={t.index}>
                <input
                  type="radio"
                  name="subtitles"
                  checked={subtitle === t.index}
                  onChange={() => pickSubtitle(t.index)}
                />
                <span>{trackLabel(t, "Subtitles")}</span>
              </label>
            ))}
            {selected?.id && (
              <div className="nudge" role="group" aria-label="Subtitle timing">
                <button
                  className="control"
                  aria-label="Show subtitles earlier"
                  onClick={() => void nudge(selected, (selected.offset || 0) - 0.25)}
                >
                  <Minus size={16} strokeWidth={2.5} />
                </button>
                <span className="num">
                  {(selected.offset || 0) > 0 ? "+" : ""}
                  {(selected.offset || 0).toFixed(2)}s
                </span>
                <button
                  className="control"
                  aria-label="Show subtitles later"
                  onClick={() => void nudge(selected, (selected.offset || 0) + 0.25)}
                >
                  <Plus size={16} strokeWidth={2.5} />
                </button>
              </div>
            )}
          </fieldset>
          <p className="panel-foot meta">
            {session.mode === "hls" ? "Converted for this browser. " : ""}
            {(session.form ?? session.mode) !== "hls" && !onCast && (
              <button
                className="link"
                onClick={() => {
                  setPanel(false);
                  // The copy every browser plays, else converted live.
                  const forms: Form[] =
                    session.form === "h264" ? ["direct", "copy", "h264"] : ["direct", "copy"];
                  void open({ ...choice.current, avoid: forms }, "another format");
                }}
              >
                No picture or sound? Try another format
              </button>
            )}
          </p>
        </div>
      )}
      <div className="controls" role="group" aria-label="Playback controls">
        <button
          className="control play"
          aria-label={isPlaying ? "Pause" : "Play"}
          onClick={toggle}
        >
          {isPlaying ? (
            <Pause size={24} fill="currentColor" strokeWidth={0} />
          ) : (
            <Play size={24} fill="currentColor" strokeWidth={0} />
          )}
        </button>
        <button
          className="control jump"
          aria-label="Back 10 seconds"
          onClick={() => seek(now - 10)}
        >
          <RotateCcw size={20} strokeWidth={2.25} />
        </button>
        <button
          className="control jump"
          aria-label="Forward 30 seconds"
          onClick={() => seek(now + 30)}
        >
          <RotateCw size={20} strokeWidth={2.25} />
        </button>
        <span className="clock num" aria-hidden="true">
          {stamp(now)}
        </span>
        <input
          className="scrubber"
          type="range"
          min={0}
          max={Math.max(1, Math.floor(total))}
          step={1}
          value={Math.floor(Math.min(now, total || now))}
          aria-label="Position"
          aria-valuetext={`${stamp(now)} of ${stamp(total)}`}
          style={
            {
              "--played": `${(100 * now) / Math.max(1, total)}%`,
            } as React.CSSProperties
          }
          onChange={(e) => seek(Number(e.target.value))}
        />
        <span className="clock total num" aria-hidden="true">
          {stamp(total)}
        </span>
        <button
          className="control"
          aria-label="Audio and subtitles"
          aria-expanded={panel}
          disabled={!session}
          onClick={() => setPanel(!panel)}
        >
          <Captions size={22} strokeWidth={2.25} />
        </button>
        <button
          className="control"
          aria-label={isMuted ? "Unmute" : "Mute"}
          aria-pressed={isMuted}
          onClick={mute}
        >
          {isMuted ? (
            <VolumeX size={20} strokeWidth={2.25} />
          ) : (
            <Volume2 size={20} strokeWidth={2.25} />
          )}
        </button>
        <button
          className="control"
          aria-label={full ? "Exit full screen" : "Full screen"}
          onClick={fullscreen}
        >
          {full ? (
            <Minimize size={20} strokeWidth={2.25} />
          ) : (
            <Maximize size={20} strokeWidth={2.25} />
          )}
        </button>
      </div>
    </div>
  );
}

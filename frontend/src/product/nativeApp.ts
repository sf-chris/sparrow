/** Sparrow's iPhone app: this site in the app's web view, and what the app
 * adds to it.
 *
 * Apple's browsers can't use Google's web sender, so on an iPhone the TV
 * button only offered AirPlay. The app carries Google's iOS sender instead,
 * and here it stands in for the web one behind the same calls (the ones
 * googleCast.ts makes), so a TV is chosen, sent a film and driven exactly as
 * from Chrome. The app answers through window.__sparrowCast:
 *   ready   {castState, device, connected, media}   the first answer to start
 *   state   {castState, device}                      TVs in reach, connecting…
 *   session {sessionState, device}                   started, resumed, ended
 *   media   {media}                                  what the TV plays, ~1/s
 *   result  {id, ok, error, media}                   a load or a track change
 * and is asked with {op: "cast.start" | "cast.choose" | "cast.end" (stop) |
 * "cast.load" (id, request) | "cast.play" | "cast.pause" | "cast.seek" (to) |
 * "cast.mute" (muted) | "cast.tracks" (id, ids)} or {op: "server"}. */

type Handler = { postMessage: (message: unknown) => void };
type NativeMedia = {
  playerState: string;
  idleReason: string | null;
  currentTime: number;
  duration: number;
  paused: boolean;
  muted: boolean;
  activeTrackIds: number[];
  customData: unknown;
} | null;
type NativeEvent =
  | { type: "ready"; castState: string; device: string; connected: boolean; media: NativeMedia }
  | { type: "state"; castState: string; device: string }
  | { type: "session"; sessionState: string; device: string }
  | { type: "media"; media: NativeMedia }
  | { type: "result"; id: number; ok: boolean; error?: string; media?: NativeMedia };

declare global {
  interface Window {
    webkit?: { messageHandlers?: Record<string, Handler | undefined> };
    __sparrowCast?: (event: NativeEvent) => void;
  }
}

const app = () => window.webkit?.messageHandlers?.sparrow;
/** This page is in Sparrow's iPhone app. */
export const inApp = () => !!app();
/** Back to the app's own first screen, to open another Sparrow. */
export const changeServer = () => app()?.postMessage({ op: "server" });

type Listener = (event: any) => void;

/** Google's web sender, as far as googleCast.ts uses it, over the app's. */
export function installNativeCast(): Promise<void> {
  const send = (op: string, args: Record<string, unknown> = {}) =>
    app()!.postMessage({ op: `cast.${op}`, ...args });
  const on: Record<string, Listener[]> = {};
  const emit = (type: string, event: unknown) => (on[type] || []).forEach((f) => f(event));
  const player = {
    isConnected: false,
    isMediaLoaded: false,
    currentTime: 0,
    duration: 0,
    isPaused: true,
    isMuted: false,
    playerState: "IDLE",
  };
  let castState = "NO_DEVICES_AVAILABLE";
  let device = "";
  let connected = false;
  // One per load, as Google's: a listener hears only the media it was added to.
  type Media = {
    media: { customData: unknown } | null;
    playerState: string;
    idleReason: string | null;
    activeTrackIds: number[];
    listeners: (() => void)[];
    addUpdateListener: (f: () => void) => void;
    editTracksInfo: (request: { activeTrackIds: number[] }, ok: () => void, fail: () => void) => void;
  };
  let media: Media | null = null;
  const waiting = new Map<
    number,
    { op: string; customData?: unknown; ok: () => void; fail: (reason: string) => void }
  >();
  let asked = 0;
  const ask = (op: string, args: Record<string, unknown>, customData?: unknown) =>
    new Promise<void>((ok, fail) => {
      asked += 1;
      waiting.set(asked, { op, customData, ok, fail });
      send(op, { ...args, id: asked });
    });
  function newMedia(): Media {
    return {
      media: null,
      playerState: "IDLE",
      idleReason: null,
      activeTrackIds: [],
      listeners: [],
      addUpdateListener(f) {
        this.listeners.push(f);
      },
      editTracksInfo(request, ok, fail) {
        ask("tracks", { ids: request.activeTrackIds }).then(ok, fail);
      },
    };
  }
  function took(status: NativeMedia) {
    if (!status) {
      if (media) media.media = null;
      Object.assign(player, { isMediaLoaded: false, playerState: "IDLE" });
      emit("anyChanged", {});
      return;
    }
    media ||= newMedia();
    media.media = { customData: status.customData };
    media.playerState = status.playerState;
    media.idleReason = status.idleReason;
    media.activeTrackIds = status.activeTrackIds;
    Object.assign(player, {
      isMediaLoaded: true,
      currentTime: status.currentTime,
      duration: status.duration,
      isPaused: status.paused,
      isMuted: status.muted,
      playerState: status.playerState,
    });
    media.listeners.forEach((f) => f());
    emit("anyChanged", {});
  }
  let choosing: { ok: () => void; fail: (reason: string) => void } | null = null;
  const session = {
    getCastDevice: () => ({ friendlyName: device }),
    getMediaSession: () => (media?.media ? media : null),
    loadMedia: (request: { media: { customData?: unknown } }) =>
      ask("load", { request: JSON.parse(JSON.stringify(request)) }, request.media.customData),
  };
  const context = {
    setOptions() {},
    addEventListener(type: string, f: Listener) {
      (on[type] ||= []).push(f);
    },
    getCastState: () => castState,
    getCurrentSession: () => (connected ? session : null),
    requestSession() {
      send("choose");
      return new Promise<void>((ok, fail) => (choosing = { ok, fail }));
    },
    endCurrentSession(stop: boolean) {
      send("end", { stop });
    },
  };
  function setState(next: string, name: string) {
    castState = next;
    device = name || device;
    emit("caststatechanged", { castState: next });
    // The list closed without a TV: as Google's, the choice was cancelled.
    if (choosing && next === "NOT_CONNECTED") {
      choosing.fail("cancel");
      choosing = null;
    }
  }
  class MediaInfo {
    constructor(
      public contentId: string,
      public contentType: string,
    ) {}
  }
  class LoadRequest {
    constructor(public media: MediaInfo) {}
  }
  class Track {
    constructor(
      public trackId: number,
      public type: string,
    ) {}
  }
  class Image {
    constructor(public url: string) {}
  }
  class EditTracksInfoRequest {
    constructor(public activeTrackIds: number[]) {}
  }
  window.chrome = window.chrome || {};
  window.chrome.cast = {
    AutoJoinPolicy: { ORIGIN_SCOPED: "origin_scoped" },
    Image,
    media: {
      DEFAULT_MEDIA_RECEIVER_APP_ID: "CC1AD845",
      MediaInfo,
      LoadRequest,
      Track,
      EditTracksInfoRequest,
      MovieMediaMetadata: class {
        metadataType = 1;
      },
      TvShowMediaMetadata: class {
        metadataType = 2;
      },
      StreamType: { BUFFERED: "BUFFERED" },
      TrackType: { TEXT: "TEXT" },
      TextTrackType: { SUBTITLES: "SUBTITLES" },
      HlsSegmentFormat: { FMP4: "fmp4", TS: "ts" },
      HlsVideoSegmentFormat: { FMP4: "fmp4", MPEG2_TS: "mpeg2_ts" },
      IdleReason: { FINISHED: "FINISHED", ERROR: "ERROR" },
    },
  };
  window.cast = {
    framework: {
      CastContext: { getInstance: () => context },
      RemotePlayer: function () {
        return player;
      },
      RemotePlayerController: function () {
        return {
          addEventListener(type: string, f: Listener) {
            (on[type] ||= []).push(f);
          },
          playOrPause: () => send(player.isPaused ? "play" : "pause"),
          seek: () => send("seek", { to: player.currentTime }),
          muteOrUnmute: () => send("mute", { muted: !player.isMuted }),
        };
      },
      CastContextEventType: {
        CAST_STATE_CHANGED: "caststatechanged",
        SESSION_STATE_CHANGED: "sessionstatechanged",
      },
      RemotePlayerEventType: { ANY_CHANGE: "anyChanged" },
      CastState: {
        NO_DEVICES_AVAILABLE: "NO_DEVICES_AVAILABLE",
        NOT_CONNECTED: "NOT_CONNECTED",
        CONNECTING: "CONNECTING",
        CONNECTED: "CONNECTED",
      },
      SessionState: {
        SESSION_STARTED: "SESSION_STARTED",
        SESSION_RESUMED: "SESSION_RESUMED",
        SESSION_ENDED: "SESSION_ENDED",
      },
    },
  };
  return new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(() => reject(new Error("The app didn’t answer.")), 10000);
    window.__sparrowCast = (event) => {
      if (event.type === "ready") {
        window.clearTimeout(timer);
        castState = event.castState;
        device = event.device;
        connected = event.connected;
        player.isConnected = connected;
        took(event.media);
        resolve();
      } else if (event.type === "state") {
        setState(event.castState, event.device);
      } else if (event.type === "session") {
        device = event.device || device;
        const started = event.sessionState !== "SESSION_ENDED";
        connected = started;
        player.isConnected = started;
        if (!started) {
          media = null;
          took(null);
        }
        emit("sessionstatechanged", { sessionState: event.sessionState });
        if (started && choosing) {
          choosing.ok();
          choosing = null;
        }
      } else if (event.type === "media") {
        took(event.media);
      } else if (event.type === "result") {
        const call = waiting.get(event.id);
        waiting.delete(event.id);
        // Loaded: new media, heard from here on (what was playing goes quiet).
        if (call?.op === "load" && event.ok) {
          media = newMedia();
          media.media = { customData: call.customData };
        }
        if (event.media) took(event.media);
        if (event.ok) call?.ok();
        else call?.fail(event.error || "load_media_failed");
      }
    };
    send("start");
  });
}
